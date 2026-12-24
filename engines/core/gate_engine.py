"""Python 确定性门禁引擎（engines/core/gate_engine.py）。

定位：把 `pipeline/gate-check.sh` 中的确定性判定逻辑逐步收口到可单元测试的 Python 单真源，
并新增 Phase 2A 的成对复现（Before-FAIL / After-PASS）校验能力。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from .verify_contract import evaluate_pair_verification

HIGH_RISK_REGEXES: tuple[str, ...] = (
    r"res[^/]*/layout/",
    r"/(component|common|base|constant|widget|helper|models|util)/",
    r"/(service|repository|net|aop)/",
    r"/view/fragment/(map|homeV2)/",
    r"/fence/",
    r"(permission|bluetooth|/ble/|camera)",
    r"/flutter/",
    r"(ChannelName|FlutterPageRoute|inspection_router)",
    r"(settings\.gradle|build\.gradle|gradle\.properties)",
)


def evaluate_gate(data: dict[str, Any], *, require_pair_verification: bool = False) -> dict[str, Any]:
    """对 gate-input JSON 执行核心确定性门禁判定，返回 {verdict, fails, checks}。"""
    results: list[dict[str, str]] = []

    def add(idx: int, name: str, status: str, detail: str) -> None:
        results.append({"id": str(idx), "name": name, "status": status, "detail": detail})

    # 1. 根因确认
    rc = str(data.get("root_cause") or "")
    add(1, "根因确认", "PASS" if rc == "ROOT_CAUSE_CONFIRMED" else "FAIL", rc or "缺失")

    # 2. 验证状态
    vs = str(data.get("verify_status") or "")
    add(2, "验证状态", "PASS" if vs == "VERIFIED" else "FAIL", vs or "缺失")

    # 3. 五维评分 >= 95
    score = data.get("score")
    score_ok = isinstance(score, (int, float)) and not isinstance(score, bool) and score >= 95
    add(3, "评分≥95", "PASS" if score_ok else "FAIL", f"{score if score is not None else '缺失'}/100")

    # 4. Diff 审计
    da = data.get("diff_audit") or {}
    if da.get("passed") is True:
        add(4, "Diff审计", "PASS", "通过")
    else:
        findings = da.get("findings") or []
        add(4, "Diff审计", "FAIL", str(findings[0] if findings else "未通过/缺失"))

    # 5. 审查结论
    rev = str((data.get("review") or {}).get("conclusion") or "")
    add(5, "审查结论", "PASS" if rev in ("PASS", "PASS(疑虑)") else "FAIL", rev or "缺失")

    # 6. CI + 回归
    ci = data.get("ci") or {}
    ci_ok = ci.get("build_green") is True and ci.get("regression_passed") is True
    add(6, "CI+回归", "PASS" if ci_ok else "FAIL",
        f"build_green={ci.get('build_green', False)} regression_passed={ci.get('regression_passed', False)}")

    # 7. 文件数 <= 3
    files = data.get("files_changed")
    n_files = len(files) if isinstance(files, list) else 0
    add(7, "文件数≤3", "PASS" if 1 <= n_files <= 3 else "FAIL", f"{n_files} 个")

    # 8. 高风险白名单
    if data.get("enforce_high_risk") is False:
        add(8, "高风险白名单", "SKIP", "enforce_high_risk=false")
    elif not isinstance(files, list):
        add(8, "高风险白名单", "SKIP", "files_changed 缺失")
    else:
        hits = [
            f for f in files
            if any(re.search(pat, str(f)) for pat in HIGH_RISK_REGEXES)
        ]
        add(8, "高风险白名单", "PASS" if not hits else "FAIL", "0 命中" if not hits else f"命中: {' '.join(hits)}")

    # 9. pre-commit
    blk = (data.get("precommit") or {}).get("blockers")
    add(9, "pre-commit", "PASS" if blk == 0 else "FAIL", f"{blk if blk is not None else '缺失'} 个 BLOCKER")

    # 10. 入口覆盖矩阵（条件 19 同源 Python 化）
    ep = data.get("entrypoints")
    if isinstance(ep, str):
        ep_list: list[Any] = [x for x in ep.split("|") if x != ""]
    elif isinstance(ep, list):
        ep_list = ep
    else:
        ep_list = []

    if not isinstance(ep, (str, list)):
        add(19, "入口覆盖", "FAIL", f"entrypoints 类型非法({type(ep).__name__})")
    elif not ep_list:
        add(19, "入口覆盖", "FAIL", "entrypoints 为空")
    else:
        bad: list[str] = []
        covered = 0
        for item in ep_list:
            if isinstance(item, dict):
                nm = str(item.get("name") or "")
                if not nm:
                    bad.append("?<缺name>")
                    continue
                if item.get("covered") is True:
                    covered += 1
                elif len(str(item.get("note") or "")) < 4:
                    bad.append(nm)
            else:
                s = str(item)
                if re.search(r":covered(\||$)", s):
                    covered += 1
                elif not re.search(r":not_covered\([^)]{4,}\)", s):
                    bad.append(s)
        add(19, "入口覆盖", "PASS" if not bad else "FAIL",
            f"{covered}/{len(ep_list)} 已覆盖" if not bad else f"未覆盖/申报不合规: {', '.join(bad)}")

    # 20. 成对复现门禁（Phase 2A 新增：Before-FAIL / After-PASS）
    pv = data.get("pair_verification")
    if pv is not None or require_pair_verification:
        if not isinstance(pv, dict):
            add(20, "成对复现", "FAIL", "缺少 pair_verification 成对复现证据")
        else:
            ev = evaluate_pair_verification(pv)
            add(20, "成对复现", "PASS" if ev["passed"] else "FAIL",
                "Before-FAIL / After-PASS 闭环" if ev["passed"] else ", ".join(ev["reasons"]))

    fails = sum(1 for r in results if r["status"] == "FAIL")
    return {
        "verdict": "GO" if fails == 0 else "NO-GO",
        "fails": fails,
        "checks": results,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="agent-hub 确定性门禁引擎")
    ap.add_argument("input_json", help="gate-input.json 路径")
    ap.add_argument("--require-pair", action="store_true", help="强制要求成对复现证据")
    args = ap.parse_args(argv)

    p = Path(args.input_json)
    if not p.is_file():
        print(f"输入文件不存在: {p}", file=sys.stderr)
        return 2
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        print(f"输入不是合法 JSON: {exc}", file=sys.stderr)
        return 2

    res = evaluate_gate(data, require_pair_verification=args.require_pair)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["verdict"] == "GO" else 1


if __name__ == "__main__":
    raise SystemExit(main())
