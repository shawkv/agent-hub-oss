"""gatecheck M4 回归证据来源标注单元测试（无设备/无网络/不跑门禁脚本）。

覆盖：e2e-pool / e2e / verifier 三类 PASS 来源标注、已有证据不覆盖、
FAIL 不回填。
跑法: cd engines/bugfix-agent && .venv/bin/python tests/test_gate_regression_source.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.pipeline import nodes                       # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


def _state(journey_result, ci=None):
    return {
        "run_id": "t-001",
        "ledger_path": "/tmp/test-gate-source/stages.md",
        "ticket": {"id": "1", "title": "t"},
        "root_cause": {"state": "ROOT_CAUSE_CONFIRMED"},
        "verify": {"status": "VERIFIED", "journey_result": journey_result},
        "score": {"total": 96},
        "diff_audit": {"passed": True, "files": ["a.kt"], "findings": []},
        "review": {"conclusion": "PASS"},
        "ci": ci if ci is not None else {"build_green": True, "regression_passed": False},
        "precommit": {"blockers": 0},
        "branch": {"name": "android-bugfix-1/x-20261110"},
        "bug_type": "offline",
        "lesson": {"required": False, "passed": True},
        "zero_regression": {},
        "rag_queries": [],
        "mr_audit": {},
        "verify_strategy": {"mode": "V4"},
        "entrypoints": [],
    }


def _run(node_state, captured):
    nodes.gatecheck_node(node_state)
    return captured["ci"]


def main():
    old_gate, old_ledger = nodes.tools.gate_check, nodes.tools.ledger_write
    captured = {}

    def fake_gate(gi, run_dir):
        captured.clear()
        captured.update(gi)
        return {"verdict": "GO", "output": "ok"}

    nodes.tools.gate_check = fake_gate
    nodes.tools.ledger_write = lambda path, stage, lines: None
    try:
        ci = _run(_state({
            "verdict": "PASS", "backend": "e2e-pool", "selected": 3,
            "asserts": 9, "fails": 0, "out_dir": "/tmp/ev"}), captured)
        src = ci["regression_source"]
        check("e2e-pool 来源标注", src.startswith("e2e-pool PASS"))
        check("e2e-pool 记录资产数", "3 条资产" in src)
        check("e2e-pool 记录断言数", "断言 9" in src)

        ci = _run(_state({
            "verdict": "PASS", "backend": "e2e",
            "asserts": 4, "fails": 0, "out_dir": "/tmp/ev2"}), captured)
        check("e2e 来源标注", ci["regression_source"].startswith("e2e PASS"))

        ci = _run(_state({
            "verdict": "PASS", "fails": 0, "asserts": 1, "out_dir": "/tmp/ev3"}), captured)
        check("verifier 来源标注（向后兼容）",
              ci["regression_source"].startswith("verifier PASS"))

        ci = _run(_state(
            {"verdict": "PASS", "backend": "e2e-pool", "out_dir": "/tmp/x"},
            ci={"build_green": True, "regression_passed": True,
                "regression_source": "人工：双场景回归"}), captured)
        check("已有回归证据不覆盖",
              ci["regression_source"] == "人工：双场景回归")

        ci = _run(_state(
            {"verdict": "FAIL", "backend": "e2e-pool", "out_dir": "/tmp/x"}), captured)
        check("FAIL 不回填", not ci.get("regression_passed"))
    finally:
        nodes.tools.gate_check, nodes.tools.ledger_write = old_gate, old_ledger

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())