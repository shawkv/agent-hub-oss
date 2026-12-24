"""Phase 1：自动 Mock 分流器与仓库外 mitmproxy 规则生成器。

核心原则：
1. 自动识别「可快速 Mock 且效果与真实 1:1 一致」的高成本造数据用例，走 T1（仓库外网络层拦截）；
2. 主流程与服务端字段存在性至少保留 1 次 T0 真实请求核验（防后端根本没下发字段）；
3. 严禁修改业务仓库 UI 壳；所有生成的 mock_rules.json 仅落于仓库外运行目录。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .hunters import _HUMAN_ONLY_KEYWORDS, _NON_APP_KEYWORDS, _resolve_case_columns

_T1_PATTERNS: tuple[tuple[str, str], ...] = (
    ("56位", "ultra_long_56"),
    ("超长", "ultra_long"),
    ("32位", "long_32"),
    ("20位", "iccid_20"),
    ("1至6位", "short_1_6"),
    ("1位", "short_1"),
    ("前导", "leading_zero"),
    ("000", "leading_zero"),
    ("空值", "empty_or_null"),
    ("为空", "empty_or_null"),
    ("纯空格", "whitespace_only"),
    ("未重新登录", "no_relogin_update"),
    ("重复返回", "repeat_response"),
    ("超时", "timeout_fault"),
    ("500", "http_500_fault"),
    ("小数", "float_to_int"),
)

_T2_KEYWORDS = ("权限拒绝", "永久拒绝", "实验开关", "灰度开关", "本地缓存", "离线态")

# 不用 \b（中文字符与 ASCII 数字间 \b 不成立），改用负向前/后瞻
_LONG_NUM_RE = re.compile(r"(?<![0-9])(000[0-9]+|[0-9]{12,64}|123321)(?![0-9])")


def classify_case(row_dict: dict[str, Any]) -> dict[str, Any]:
    """对单条用例做自动 Mock 分流，返回 tier / reason / suggested_mutation。"""
    cid = str(row_dict.get("case_id") or "").strip()
    text = " ".join(
        str(row_dict.get(k) or "")
        for k in ("title", "precondition", "steps", "expected")
    )

    if any(k in text for k in _NON_APP_KEYWORDS):
        return {
            "case_id": cid,
            "tier": "NON_APP_CHAIN",
            "reason": "涉及中控上报/DB去重/覆盖优先级，属后端或硬件链路",
            "can_fast_mock": False,
            "watermark": "后端/硬件待联调，禁拿客户端 Mock 冒充全链路通过",
        }

    if any(k in text for k in _HUMAN_ONLY_KEYWORDS):
        return {
            "case_id": cid,
            "tier": "HUMAN_ONLY",
            "reason": "涉及物理硬件/实体操作，需人工真机完成",
            "can_fast_mock": False,
            "watermark": "人工真机必测",
        }

    if any(k in text for k in _T2_KEYWORDS):
        return {
            "case_id": cid,
            "tier": "T2_STATE_MOCK",
            "reason": "依赖端内权限/本地开关状态，需受控外部注入（提交前须清理）",
            "can_fast_mock": True,
            "watermark": "REAL_UI_STATE_MOCK",
        }

    matched_reasons = [tag for kw, tag in _T1_PATTERNS if kw in text]
    if re.search(r"(?<![0-9])6位", text):
        matched_reasons.append("short_6")
    if matched_reasons:
        sample = _LONG_NUM_RE.findall(str(row_dict.get("precondition") or ""))
        unsupported_tags = [t for t in ("timeout_fault", "http_500_fault", "repeat_response") if t in matched_reasons]
        patch_value: Any = sample[0] if sample else None
        is_explicit_null = "empty_or_null" in matched_reasons and not patch_value
        if "whitespace_only" in matched_reasons:
            patch_value = "   "
        needs_sample = (not unsupported_tags) and (not is_explicit_null) and (patch_value is None)
        return {
            "case_id": cid,
            "tier": "T1_NETWORK_MOCK",
            "reason": f"高成本造数据但 UI 渲染 1:1 等价：{', '.join(dict.fromkeys(matched_reasons))}",
            "can_fast_mock": not bool(unsupported_tags),
            "supported_by_mitm_addon": not bool(unsupported_tags),
            "needs_sample_value": needs_sample,
            "suggested_value": patch_value,
            "watermark": "REAL_UI_DATA_MOCK",
        }

    return {
        "case_id": cid,
        "tier": "T0_REAL_ENV",
        "reason": "常规主流程，优先使用真实环境真数据验证",
        "can_fast_mock": False,
        "watermark": "REAL_ENV",
    }


def triage_xlsx(
    xlsx_path: Path,
    *,
    endpoint: str = "",
    target_field: str = "",
    method: str = "POST",
    out_rules_path: Path | None = None,
) -> dict[str, Any]:
    """读取用例 Excel（流式 read_only），输出分流报告，并可选生成仓库外 mitmproxy 规则文件。"""
    import openpyxl

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True, read_only=True)
    try:
        ws = wb["测试用例"] if "测试用例" in wb.sheetnames else wb.active
        row_iter = ws.iter_rows(values_only=True)
        first_row = next(row_iter, None)
        header = [str(h or "") for h in first_row] if first_row else []
        cols, used_fallback = _resolve_case_columns(header)

        results: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        mock_rules: list[dict[str, Any]] = []
        skipped_rules: list[str] = []

        for row in row_iter:
            cid_idx = cols["case_id"]
            if not row or len(row) <= cid_idx or not row[cid_idx]:
                continue
            item = {
                "case_id": row[cid_idx],
                "module": row[cols["module"]] if len(row) > cols["module"] else "",
                "title": row[cols["title"]] if len(row) > cols["title"] else "",
                "precondition": row[cols["precondition"]] if len(row) > cols["precondition"] else "",
                "steps": row[cols["steps"]] if len(row) > cols["steps"] else "",
                "expected": row[cols["expected"]] if len(row) > cols["expected"] else "",
            }
            decision = classify_case(item)
            results.append(decision)
            t = decision["tier"]
            counts[t] = counts.get(t, 0) + 1

            if decision["tier"] == "T1_NETWORK_MOCK" and endpoint and target_field:
                if not decision.get("supported_by_mitm_addon", True) or decision.get("needs_sample_value"):
                    # 严禁把超时/500/无样本超长用例静默生成成 null patch 规则
                    skipped_rules.append(decision["case_id"])
                    continue
                mock_rules.append(
                    {
                        "id": f"rule-{decision['case_id']}",
                        "enabled": False,  # 默认按需激活，避免多用例互相覆盖
                        "endpoint": endpoint,
                        "method": method.upper(),
                        "max_hits": 200,
                        "patch": {target_field: decision.get("suggested_value")},
                        "watermark": decision["watermark"],
                    }
                )
        sheet_title = ws.title
    finally:
        wb.close()

    if out_rules_path and mock_rules:
        out_rules_path.parent.mkdir(parents=True, exist_ok=True)
        out_rules_path.write_text(
            json.dumps(
                {
                    "note": "仅限仓库外 mitmproxy 使用，严禁提交到任何业务仓库",
                    "rules": mock_rules,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    return {
        "sheet": sheet_title,
        "header_fallback": used_fallback,
        "total": len(results),
        "counts": counts,
        "fast_mock_count": sum(1 for r in results if r["can_fast_mock"]),
        "skipped_rule_ids": skipped_rules,
        "rules_file": str(out_rules_path) if (out_rules_path and mock_rules) else "",
        "decisions": results,
    }
