"""Phase 3：QA -> bugfix-agent 闭环路由守卫（纯确定性状态机，永不让模型决策放行）。

强制纪律（对齐 bugfix-gate V6.4 & 全局红线）：
1. B 类、改动 >3 文件、或触及公共组件/XML/缓存/异步并发 -> 必须挂起 HUMAN_GATE_REQUIRED；
2. 同一缺陷修复轮次上限 MAX_FIX_ROUNDS = 3 -> 达到上限立即预算止损；
3. 断言哈希 FrozenAssertionDigest 变化 -> 立即拦截（防顺着错误代码改弱断言）；
4. 关闭必须通过 engines/core/verify_contract.evaluate_pair_verification（Before-FAIL / After-PASS）；
5. 提交前必须通过 check_git_diff_clean_of_mock（业务仓 Mock 残留必拒）。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .evidence import evaluate_pair_verification, sha256_file

MAX_FIX_ROUNDS = 3


@dataclass(frozen=True)
class FixLoopInput:
    bug_id: str
    round_num: int
    bug_class: str                   # "A" | "B"
    files_changed: int
    touches_shared_component: bool
    frozen_assertion_digest: str
    current_assertion_digest: str
    pair_record: dict[str, Any] | None = None
    mock_diff_clean: bool = True
    verify_evidence_files: bool = False


def decide_fix_loop_action(inp: FixLoopInput) -> dict[str, Any]:
    """返回唯一确定性动作：VERIFIED | AUTO_FIX_A | HUMAN_GATE_REQUIRED | BLOCK_MISSING_ASSERTION_DIGEST | BLOCK_ASSERTION_DRIFT | BLOCK_MOCK_RESIDUE | BLOCK_INVALID_PAIR_EVIDENCE | STOP_BUDGET_EXHAUSTED。"""
    # 0. 非法轮次保护
    if inp.round_num < 0:
        return {
            "action": "HUMAN_GATE_REQUIRED",
            "reason": f"非法修复轮次 round_num={inp.round_num}",
            "allow_next": False,
        }

    # 1. 三权分立：空指纹禁止放行，且严禁修改冻结断言
    frozen = (inp.frozen_assertion_digest or "").strip()
    current = (inp.current_assertion_digest or "").strip()
    if not frozen or not current:
        return {
            "action": "BLOCK_MISSING_ASSERTION_DIGEST",
            "reason": "冻结断言指纹为空，禁止在无断言基线情况下自动放行",
            "allow_next": False,
        }
    if frozen != current:
        return {
            "action": "BLOCK_ASSERTION_DRIFT",
            "reason": "断言指纹发生漂移，疑似顺着错误代码改弱断言",
            "allow_next": False,
        }

    # 2. Mock 残留零容忍：业务仓提交/收口前必须干净
    if not inp.mock_diff_clean:
        return {
            "action": "BLOCK_MOCK_RESIDUE",
            "reason": "业务仓库 git diff / untracked 检测到 Mock 代码或标记残留，必须全量撤回",
            "allow_next": False,
        }

    # 3. 已具成对证据时严格核验（复用 engines/core/verify_contract.py）
    pair_reasons: list[str] = []
    if inp.pair_record is not None:
        pv = evaluate_pair_verification(inp.pair_record)
        pair_reasons = list(pv.get("reasons") or [])
        before_path = str(inp.pair_record.get("before_evidence_path") or "").strip()
        after_path = str(inp.pair_record.get("after_evidence_path") or "").strip()
        before_verdict = str(inp.pair_record.get("before_verdict") or "").upper()
        if before_verdict != "EXEMPT" and before_path and after_path and before_path == after_path:
            pair_reasons.append("before_and_after_evidence_path_identical")
        if inp.verify_evidence_files:
            bp = Path(before_path) if before_path else None
            ap = Path(after_path) if after_path else None
            if before_verdict != "EXEMPT" and (not bp or not bp.is_file()):
                pair_reasons.append("before_evidence_file_missing")
            if not ap or not ap.is_file():
                pair_reasons.append("after_evidence_file_missing")
            if (
                before_verdict != "EXEMPT"
                and bp
                and ap
                and bp.is_file()
                and ap.is_file()
                and sha256_file(bp) == sha256_file(ap)
            ):
                pair_reasons.append("before_and_after_evidence_sha256_identical")
        if not pair_reasons and pv["passed"]:
            return {
                "action": "VERIFIED",
                "reason": "Before-FAIL / After-PASS 同指纹成对验证通过且无 Mock 残留",
                "allow_next": True,
                "score_cap": None,
            }
        # 若调用方试图以不合格成对证据直接收口（after_verdict=PASS），必须显式拦截并透传原因
        if str(inp.pair_record.get("after_verdict") or "").upper() == "PASS":
            return {
                "action": "BLOCK_INVALID_PAIR_EVIDENCE",
                "reason": "成对验证证据未达标，禁止收口：" + ", ".join(pair_reasons or ["unknown"]),
                "pair_reasons": pair_reasons,
                "score_cap": pv.get("score_cap", 94),
                "allow_next": False,
            }

    # 4. 预算看门狗：最多 3 轮
    if inp.round_num >= MAX_FIX_ROUNDS:
        return {
            "action": "STOP_BUDGET_EXHAUSTED",
            "reason": f"已达最大修复轮次 {MAX_FIX_ROUNDS}，停止自动重试并输出检查点",
            "pair_reasons": pair_reasons,
            "allow_next": False,
        }

    # 5. B 类 / 超 3 文件 / 公共组件 -> 强制挂起人工闸门②
    reasons: list[str] = []
    if inp.bug_class.upper() != "A":
        reasons.append(f"bug_class={inp.bug_class}")
    if inp.files_changed > 3:
        reasons.append(f"files_changed={inp.files_changed}>3")
    if inp.touches_shared_component:
        reasons.append("touches_shared_component")
    if reasons:
        return {
            "action": "HUMAN_GATE_REQUIRED",
            "reason": "触发人工闸门②：" + ", ".join(reasons),
            "pair_reasons": pair_reasons,
            "allow_next": False,
        }

    # 6. A 类最小修复允许继续调 bugfix-agent 子图
    out: dict[str, Any] = {
        "action": "AUTO_FIX_A",
        "reason": "A 类单点明确缺陷且在轮次预算内，允许按 bugfix-gate 最小修复后成对回归",
        "next_round": inp.round_num + 1,
        "allow_next": True,
    }
    if pair_reasons:
        out["pair_reasons"] = pair_reasons
    return out


def serialize_decision(inp: FixLoopInput) -> dict[str, Any]:
    return {"input": asdict(inp), "decision": decide_fix_loop_action(inp)}
