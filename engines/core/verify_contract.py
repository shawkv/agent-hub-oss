"""统一验证契约与防假绿判定（engines/core/verify_contract.py）。

核心铁律（对应用户优化目标 2：绝不出现跑出来通过实际测试不通过）：
1. 报告新鲜度校验：report.json 必须在本次进程启动之后被写入/更新，禁止误读上次遗留的旧 PASS 报告；
2. 零断言禁绿：tests_passed == 0 或 asserts == 0（在 require_assertions=True 时）禁止判 PASS，防止空跑假绿；
3. 退出码强否决：进程退出码非 0 一律判 FAIL，哪怕 report.json 内容看起来是 passed。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXEMPT_MIN_LEN = 10


@dataclass(frozen=True)
class PairVerificationRecord:
    """成对复现证据契约（Before-FAIL / After-PASS，防「没复现故障就改代码 / 没测到故障点」假绿）。"""

    bug_id: str
    before_evidence_path: str
    before_verdict: str          # "FAIL" | "EXEMPT"
    after_evidence_path: str
    after_verdict: str           # "PASS"
    same_case_digest: str        # 修复前后同一用例/断言指纹（非空）
    real_env_probe_passed: bool = True
    before_exempt_reason: str = ""


def evaluate_pair_verification(record: PairVerificationRecord | dict[str, Any]) -> dict[str, Any]:
    """判定成对复现证据是否达标。

    不达标时给出 score_cap=94（低于 ≥95 提测门槛，阻断自动提测流转）。
    """
    if isinstance(record, dict):
        rec = PairVerificationRecord(
            bug_id=str(record.get("bug_id") or ""),
            before_evidence_path=str(record.get("before_evidence_path") or ""),
            before_verdict=str(record.get("before_verdict") or "").upper(),
            after_evidence_path=str(record.get("after_evidence_path") or ""),
            after_verdict=str(record.get("after_verdict") or "").upper(),
            same_case_digest=str(record.get("same_case_digest") or "").strip(),
            real_env_probe_passed=bool(record.get("real_env_probe_passed", False)),
            before_exempt_reason=str(record.get("before_exempt_reason") or "").strip(),
        )
    else:
        rec = record

    reasons: list[str] = []
    if not rec.bug_id.strip():
        reasons.append("missing_bug_id")

    if rec.before_verdict == "EXEMPT":
        if len(rec.before_exempt_reason) < EXEMPT_MIN_LEN:
            reasons.append("before_exempt_reason_too_short")
    elif rec.before_verdict != "FAIL":
        reasons.append(f"before_verdict_must_be_FAIL_got_{rec.before_verdict or 'EMPTY'}")
    elif not rec.before_evidence_path.strip():
        reasons.append("missing_before_evidence_path")

    if rec.after_verdict != "PASS":
        reasons.append(f"after_verdict_must_be_PASS_got_{rec.after_verdict or 'EMPTY'}")
    if not rec.after_evidence_path.strip():
        reasons.append("missing_after_evidence_path")
    if not rec.same_case_digest:
        reasons.append("missing_same_case_digest")
    if not rec.real_env_probe_passed:
        reasons.append("real_env_probe_not_passed")

    passed = len(reasons) == 0
    return {
        "passed": passed,
        "score_cap": None if passed else 94,
        "reasons": reasons,
    }


def is_report_fresh(
    report_path: Path,
    started_ts: float,
    prev_mtime_ns: int | None = None,
    skew_s: float = 1.0,
) -> bool:
    """判定报告文件是否为本次执行新生成/更新，防旧报告残影制造假绿。"""
    if not report_path.is_file():
        return False
    stat = report_path.stat()
    if prev_mtime_ns is not None and stat.st_mtime_ns == prev_mtime_ns:
        return False
    return stat.st_mtime >= (started_ts - skew_s)


def enforce_verdict(
    summary: dict[str, Any],
    returncode: int,
    *,
    report_fresh: bool,
    require_assertions: bool = True,
) -> dict[str, Any]:
    """对 e2e summary 执行确定性防假绿复核，返回补齐 guard_reason 后的结果。"""
    out = dict(summary)
    reasons: list[str] = []

    if returncode != 0:
        reasons.append(f"exit_code={returncode}")
    if not report_fresh:
        reasons.append("stale_or_missing_report")
    if out.get("verdict") != "PASS":
        reasons.append(f"report_verdict={out.get('verdict')}")
    if int(out.get("fails") or 0) > 0:
        reasons.append(f"fails={out.get('fails')}")
    if require_assertions:
        if int(out.get("tests_passed") or 0) <= 0:
            reasons.append("zero_tests_passed")
        if int(out.get("asserts") or 0) <= 0:
            reasons.append("zero_assertions")

    if reasons:
        out["verdict"] = "FAIL"
        out["guard_reasons"] = reasons
    else:
        out["verdict"] = "PASS"
        out["guard_reasons"] = []
    return out
