"""影子模式评估与自动熔断器（engines/core/shadow_eval.py，Phase 4 信任升级基座）。

纪律：
- 闸门放开靠数据，不靠感觉（docs/architecture.md §4.3）：
  - TL1 → TL2：近 20 单影子一致率 >= 95% 且 0 严重误判；
  - TL2 → TL3：近 30 单影子一致率 >= 98% 且 0 线上回归逃逸；
  - 熔断器：任一自动放行单发生回归逃逸（regression_escaped=True），立即强制降回 TL1。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Sequence


def append_shadow_record(
    ledger_path: Path,
    *,
    run_id: str,
    op: str,
    ai_decision: str,
    human_decision: str,
    severe_misjudge: bool = False,
    regression_escaped: bool = False,
) -> dict[str, Any]:
    """追加一条影子对照记录到 shadow_ledger.jsonl。"""
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "run_id": run_id,
        "op": op,
        "ai_decision": ai_decision,
        "human_decision": human_decision,
        "matched": ai_decision == human_decision,
        "severe_misjudge": bool(severe_misjudge),
        "regression_escaped": bool(regression_escaped),
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def load_shadow_records(ledger_path: Path) -> list[dict[str, Any]]:
    if not ledger_path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            if isinstance(d, dict):
                rows.append(d)
        except ValueError:
            continue
    return rows


def evaluate_trust_transition(
    records: Sequence[dict[str, Any]],
    *,
    current_tl: str = "TL1",
) -> dict[str, Any]:
    """基于影子样本计算推荐信任等级与熔断状态（纯确定性判定）。"""
    rows = list(records)
    if any(r.get("regression_escaped") for r in rows[-30:]):
        return {
            "recommended_tl": "TL1",
            "circuit_broken": True,
            "reason": "近 30 单存在回归逃逸，触发熔断强制降回 TL1",
            "samples": len(rows),
        }

    if current_tl == "TL1" and len(rows) >= 20:
        win = rows[-20:]
        rate = sum(1 for r in win if r.get("matched")) / 20.0
        severe = sum(1 for r in win if r.get("severe_misjudge"))
        if rate >= 0.95 and severe == 0:
            return {
                "recommended_tl": "TL2",
                "circuit_broken": False,
                "reason": f"近 20 单一致率 {rate:.0%} >= 95% 且 0 严重误判，满足晋级 TL2",
                "samples": len(rows),
            }

    if current_tl == "TL2" and len(rows) >= 30:
        win = rows[-30:]
        rate = sum(1 for r in win if r.get("matched")) / 30.0
        severe = sum(1 for r in win if r.get("severe_misjudge"))
        if rate >= 0.98 and severe == 0:
            return {
                "recommended_tl": "TL3",
                "circuit_broken": False,
                "reason": f"近 30 单一致率 {rate:.0%} >= 98% 且 0 逃逸，满足晋级 TL3",
                "samples": len(rows),
            }

    return {
        "recommended_tl": current_tl,
        "circuit_broken": False,
        "reason": f"保持 {current_tl}（当前样本 {len(rows)} 条）",
        "samples": len(rows),
    }
