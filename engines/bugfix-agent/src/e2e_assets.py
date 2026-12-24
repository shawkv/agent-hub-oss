"""e2e 回归资产池 — 旅程资产的登记、选择与批量回放。

定位：把"每单验证过的 e2e 旅程"沉淀为可回放的回归资产；按行为守恒矩阵的
落点文件选择相关资产批量回放，为 gate 条件 6（回归）与条件 12（零回归三查）
提供跨单机器证据。

纪律（对齐「路由与放行永不交给模型」）：
- 资产选择与判定全部是代码（fnmatch + report 口径），不交给模型；
- 资产目录默认 `agent-hub/pipeline/e2e-assets`，资产不进业务仓库；
- 回放失败只记录证据与账本统计，不自动改资产状态（失活判定留人审）。

约定（环境变量）：
- E2E_ASSETS_DIR   资产池根目录（默认 agent-hub/pipeline/e2e-assets）
- E2E_PROJECT_DIR  实际执行目录（默认 <资产池>/runner，见 e2e_actions）
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import time
from pathlib import Path

from . import e2e_actions

_DEFAULT_ASSETS_ROOT = (Path(__file__).resolve().parents[3]
                        / "pipeline" / "e2e-assets")


def assets_root() -> Path:
    raw = os.environ.get("E2E_ASSETS_DIR", "").strip()
    return Path(raw).expanduser() if raw else _DEFAULT_ASSETS_ROOT


def ledger_path() -> Path:
    return assets_root() / "ledger.json"


def load_ledger(path=None) -> dict:
    p = Path(path) if path else ledger_path()
    if not p.is_file():
        return {"version": 1, "assets": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {"version": 1, "assets": []}
    if not isinstance(data, dict):
        return {"version": 1, "assets": []}
    data.setdefault("assets", [])
    return data


def save_ledger(data: dict, path=None) -> None:
    p = Path(path) if path else ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, p)


def _asset_platforms(asset: dict) -> set[str]:
    """解析资产支持的平台集合；未显式标注平台的旧资产默认归属 android（100% 向后兼容）。"""
    plats: set[str] = set()
    raw = asset.get("platform")
    if isinstance(raw, str) and raw.strip():
        plats.add(raw.strip().lower())
    elif isinstance(raw, list):
        for item in raw:
            if str(item).strip():
                plats.add(str(item).strip().lower())
    for tag in asset.get("tags") or []:
        t = str(tag).strip().lower()
        if t.startswith("platform:"):
            p = t.split(":", 1)[1].strip()
            if p:
                plats.add(p)
    return plats or {"android"}


def select(files=None, ledger=None, ids=None, tags=None, platform=None) -> list:
    """选择 active 资产。

    files     按落点文件选（touchpoints 同时匹配完整路径与文件名）
    ids       按资产 id 精确选，用于「按用例/资产自查」这类天然按 ID 组织的场景
    tags      按资产 tag 选（如 clause:TC-005 / story:1267226）
    platform  可选平台过滤（android / ios / flutter），与上述选择器做交集
    三类选择器可组合；结果按账本顺序输出，同一资产只出现一次。
    """
    led = ledger if ledger is not None else load_ledger()
    wanted = {str(i).strip() for i in (ids or []) if str(i).strip()}
    wanted_tags = {str(t).strip() for t in (tags or []) if str(t).strip()}
    target_platform = str(platform or "").strip().lower()
    chosen, seen = [], set()

    def take(asset):
        if asset.get("id") not in seen:
            chosen.append(asset)
            seen.add(asset.get("id"))

    for asset in led.get("assets") or []:
        if not isinstance(asset, dict) or asset.get("status", "active") != "active":
            continue
        if target_platform and target_platform not in _asset_platforms(asset):
            continue
        if wanted and str(asset.get("id")) in wanted:
            take(asset)
            continue
        if wanted_tags:
            asset_tags = {str(t).strip() for t in (asset.get("tags") or []) if str(t).strip()}
            if asset_tags & wanted_tags:
                take(asset)
                continue
        patterns = [p for p in (asset.get("touchpoints") or []) if p]
        for f in files or []:
            name = Path(str(f)).name
            if any(fnmatch.fnmatch(str(f), p) or fnmatch.fnmatch(name, p)
                   for p in patterns):
                take(asset)
                break
    return chosen


def replay(files=None, out_dir=None, ledger=None, dry_run=False, ids=None,
           tags=None, platform=None) -> dict:
    """回放与落点文件 / 资产 id / tag 相关的资产，返回聚合结果并更新账本统计。

    verdict: PASS（全部通过）/ FAIL（任一失败或执行异常）/ EMPTY（无匹配资产）
    EMPTY 不视为通过——零回归需要资产证据，无资产就是无证据。
    """
    led = ledger if ledger is not None else load_ledger()
    chosen = select(files, led, ids, tags=tags, platform=platform)
    if dry_run:
        return {"verdict": "DRY", "selected": len(chosen),
                "assets": [a.get("id") for a in chosen], "out_dir": None}
    if not chosen:
        return {"verdict": "EMPTY", "selected": 0, "assets": [],
                "asserts": 0, "fails": 0, "out_dir": None}

    ev_root = Path(out_dir) / "e2e-pool"
    ev_root.mkdir(parents=True, exist_ok=True)
    results = []
    for asset in chosen:
        aid = str(asset.get("id") or asset.get("script") or "asset")
        try:
            jr = e2e_actions.run_journey(
                {"backend": "e2e", "script": asset.get("script"),
                 "config": asset.get("config")},
                ev_root / aid)
        except (ValueError, RuntimeError, OSError,
                subprocess.TimeoutExpired) as exc:
            jr = {"verdict": "FAIL", "asserts": 0, "fails": 1,
                  "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                  "out_dir": str(ev_root / aid)}
        results.append({"id": aid,
                        **{k: jr.get(k) for k in
                           ("verdict", "asserts", "fails", "out_dir", "error")
                           if k in jr}})
        asset["runs"] = int(asset.get("runs") or 0) + 1
        if jr.get("verdict") == "PASS":
            asset["passes"] = int(asset.get("passes") or 0) + 1
        else:
            asset["failures"] = int(asset.get("failures") or 0) + 1
        asset["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
        asset["last_verdict"] = jr.get("verdict")

    led["updated_at"] = time.strftime("%Y-%m-%d")
    save_ledger(led)
    verdict = "PASS" if all(r.get("verdict") == "PASS" for r in results) else "FAIL"
    return {
        "verdict": verdict,
        "selected": len(results),
        "assets": results,
        "asserts": sum(int(r.get("asserts") or 0) for r in results),
        "fails": sum(int(r.get("fails") or 0) for r in results),
        "out_dir": str(ev_root),
    }


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="e2e 回归资产池批量回放")
    ap.add_argument("--files", action="append", default=[],
                    help="落点文件（可重复；也支持逗号分隔）")
    ap.add_argument("--ids", action="append", default=[],
                    help="资产 id（可重复；也支持逗号分隔）")
    ap.add_argument("--tags", action="append", default=[],
                    help="按 tag 选资产（如 clause:TC-005,story:1267226）")
    ap.add_argument("--platform", default=None,
                    help="可选平台过滤（android / ios / flutter）")
    ap.add_argument("--out", default=None, help="证据目录（默认 /tmp/e2e-pool-<ts>）")
    ap.add_argument("--dry-run", action="store_true", help="只选资产不执行")
    args = ap.parse_args(argv)
    files = [f.strip() for item in args.files for f in item.split(",") if f.strip()]
    ids = [i.strip() for item in args.ids for i in item.split(",") if i.strip()]
    tags = [t.strip() for item in args.tags for t in item.split(",") if t.strip()]
    if not files and not ids and not tags:
        ap.error("至少要给 --files / --ids / --tags 之一")
    out = args.out or time.strftime("/tmp/e2e-pool-%Y%m%d-%H%M%S")
    res = replay(files, out, dry_run=args.dry_run, ids=ids, tags=tags, platform=args.platform)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("verdict") in ("PASS", "DRY") else 1


if __name__ == "__main__":
    raise SystemExit(main())