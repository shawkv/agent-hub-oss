"""Phase 2：事务级钉钉在线表格回填守卫与安全执行计划生成器。

核心防呆（沉淀自 TAPD 1294154 M4 双图并排事故）：
1. 读前快照：记录目标行已有内容；
2. 列白名单保护：默认仅允许写「自测截图」「备注」列，严禁静默覆盖「研发负责人」「执行结果」；
3. 清旧图再贴新图：每格操作强制附带 clear_before_paste=True；
4. 证据绑定校验：图片文件必须存在，且若提供 evidence_manifest.json 则核对 SHA256 一致；
5. 来源水印强制：每条备注必须显式注明 REAL_ENV / Mock / 非实机参考图 / 后端未验证 等口径。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .evidence import sha256_file

ALLOWED_DEFAULT_COLS = frozenset({"M", "N"})  # M=自测截图, N=备注（可按表头显式覆盖）
PROTECTED_DEFAULT_COLS = frozenset({"K", "L"})  # K=研发负责人, L=冒烟执行结果
ALLOWED_WATERMARKS = (
    "真实",
    "REAL_ENV",
    "Mock",
    "MOCK",
    "非实机",
    "未验证",
    "参考图",
)


@dataclass(frozen=True)
class CellWriteOp:
    cell: str
    kind: str               # "image" | "text"
    value: str              # 图片路径或文本内容
    clear_before_paste: bool = True
    watermark: str = ""


def _col_of(cell: str) -> str:
    return "".join(ch for ch in cell if ch.isalpha()).upper()


def validate_writeback_ops(
    ops: list[CellWriteOp],
    *,
    allowed_cols: frozenset[str] = ALLOWED_DEFAULT_COLS,
    protected_cols: frozenset[str] = PROTECTED_DEFAULT_COLS,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """校验钉钉回填操作计划，阻断覆盖保护列、未清旧图、缺水印、陌生图或 SHA 漂移。"""
    errors: list[str] = []
    manifest_hashes: dict[str, str] = {}
    basename_counts: dict[str, int] = {}
    manifest_basename_hashes: dict[str, str] = {}
    manifest_dir: Path | None = None
    manifest_mock_tier = ""
    if manifest_path:
        if not manifest_path.is_file():
            errors.append(f"manifest 不存在: {manifest_path}")
        else:
            manifest_dir = manifest_path.resolve().parent
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_mock_tier = str(raw.get("mock_tier") or "")
            for item in raw.get("files", []):
                rel = str(item["name"]).replace("\\", "/")
                manifest_hashes[rel] = item["sha256"]
                base = Path(rel).name
                basename_counts[base] = basename_counts.get(base, 0) + 1
                manifest_basename_hashes[base] = item["sha256"]

    sha_cache: dict[Path, str] = {}
    seen_image_cells: set[str] = set()
    for op in ops:
        cell_key = op.cell.upper()
        col = _col_of(cell_key)
        if col in protected_cols:
            errors.append(f"{cell_key}: 禁止写入受保护列 {col}（研发负责人/执行结果）")
        if col not in allowed_cols:
            errors.append(f"{cell_key}: 列 {col} 不在白名单 {sorted(allowed_cols)} 内")
        if op.kind == "image":
            if cell_key in seen_image_cells:
                errors.append(f"{cell_key}: 同一单元格重复粘贴多张图片（防双图并排）")
            seen_image_cells.add(cell_key)
            if not op.clear_before_paste:
                errors.append(f"{cell_key}: 贴图前必须设置 clear_before_paste=True")
            p = Path(op.value)
            if not p.is_file():
                errors.append(f"{cell_key}: 图片不存在 {op.value}")
            elif manifest_hashes:
                rp = p.resolve()
                digest = sha_cache.get(rp)
                if digest is None:
                    digest = sha256_file(rp)
                    sha_cache[rp] = digest
                expected_sha: str | None = None
                if manifest_dir is not None:
                    try:
                        rel_key = rp.relative_to(manifest_dir).as_posix()
                        if rel_key in manifest_hashes:
                            expected_sha = manifest_hashes[rel_key]
                    except ValueError:
                        pass
                if expected_sha is None and basename_counts.get(p.name) == 1:
                    expected_sha = manifest_basename_hashes[p.name]
                if expected_sha is None:
                    errors.append(f"{cell_key}: 图片未在 evidence_manifest.json 中登记（禁贴未校验陌生图）: {p.name}")
                elif expected_sha != digest:
                    errors.append(f"{cell_key}: 图片 SHA256 与 evidence_manifest.json 不一致")
        elif op.kind == "text":
            if not any(tok in op.value for tok in ALLOWED_WATERMARKS):
                errors.append(f"{cell_key}: 备注缺少证据来源标注（真实/Mock/非实机/未验证）")
            elif "MOCK" in manifest_mock_tier.upper() and (
                "mock" not in op.value.lower() and "模拟" not in op.value
            ):
                errors.append(
                    f"{cell_key}: evidence_manifest.json 标记为 {manifest_mock_tier}，备注必须显式注明 Mock，禁止冒充真实环境"
                )
        else:
            errors.append(f"{cell_key}: 不支持的操作类型 {op.kind}")

    return {
        "ok": len(errors) == 0,
        "op_count": len(ops),
        "errors": errors,
    }


def build_sheet_plan(
    ops: list[dict[str, Any]],
    *,
    doc_node_id: str,
    sheet_name: str = "冒烟用例",
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """生成经过门禁校验的事务回填计划（供 Chrome 驱动按步执行并 canvas[1] 回读）。"""
    typed = [
        CellWriteOp(
            cell=str(o["cell"]).upper(),
            kind=str(o["kind"]),
            value=str(o["value"]),
            clear_before_paste=bool(o.get("clear_before_paste", True)),
            watermark=str(o.get("watermark") or ""),
        )
        for o in ops
    ]
    check = validate_writeback_ops(typed, manifest_path=manifest_path)
    return {
        "doc_node_id": doc_node_id,
        "sheet_name": sheet_name,
        "post_verify": {
            "require_saved_badge": True,
            "reload_and_read_canvas_index": 1,
        },
        "validation": check,
        "ops": [asdict(op) for op in typed],
    }
