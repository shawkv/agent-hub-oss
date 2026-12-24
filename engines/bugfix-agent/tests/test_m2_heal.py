"""M2 自愈循环确定性测试（无设备）——LEARNING.md M2 验收的图机制部分：
人为造断言失败 → diagnose → retry → PASS，无人工干预。

跑法: cd 05_Workflows/bugfix-agent && .venv/bin/python tests/test_m2_heal.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import adb_actions as A          # noqa: E402
from src import nodes                     # noqa: E402
from src.graph import build_graph         # noqa: E402
from src.pipeline import llm              # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


def run_case(patch_map, steps):
    saved = {k: getattr(A, k) for k in patch_map}
    for k, v in patch_map.items():
        setattr(A, k, v)
    # 确定性：本测试校验规则引擎与自愈环，GLM 建议会改写恢复动作（白名单内
    # 均合法），导致 dismiss/等待计数随 LLM 输出漂移——单测内禁用 GLM 建议。
    saved_llm = llm.available
    llm.available = lambda: False
    try:
        app = build_graph()
        return app.invoke({
            "journey": {"name": "m2-heal-test", "package": "pkg", "steps": steps},
            "idx": 0, "out_dir": "/tmp/m2-heal-test", "pkg": "pkg",
        }, {"recursion_limit": 120})
    finally:
        for k, v in saved.items():
            setattr(A, k, v)
        llm.available = saved_llm


def main():
    os.makedirs("/tmp/m2-heal-test", exist_ok=True)
    base = {"preflight": lambda: ["fake-device"],
            "act_launch": lambda pkg: ("", 0, 0),
            "recover_dismiss_popups": lambda: 0,
            "recover_wait": lambda sec=4: None,
            "recover_back": lambda: None,
            "recover_relaunch": lambda pkg: None}

    # 案例1：断言第1次失败（模拟弹窗遮挡/页面未就绪）→ 诊断 → 重试 PASS
    calls = {"n": 0}
    def flaky_assert(st, out_dir, i):
        calls["n"] += 1
        if calls["n"] == 1:
            return " ✗ 未找到: ['X']", 1, 1
        return " ✓ 包含: ['X']", 0, 1
    r = run_case({**base, "act_assert_ocr": flaky_assert},
                 [{"action": "launch"},
                  {"action": "assert_ocr", "contains": ["X"], "name": "t1"}])
    text = "\n".join(r.get("report", []))
    print("案例1 报告:\n" + text + "\n")
    check("自愈成功：verdict == PASS", r["verdict"] == "PASS")
    check("失败未计入（弹窗被自愈解决）", r.get("fails", 0) == 0)
    check("断言只计一次", r.get("asserts", 0) == 1)
    check("报告含重试标记 ⟲重试1", "⟲重试1" in text)
    check("报告含诊断行 ↻ 诊断", "↻ 诊断" in text)

    # 案例2：断言永远失败 → 3 次尝试后计一次失败，journey FAIL
    calls2 = {"n": 0}
    def always_fail(st, out_dir, i):
        calls2["n"] += 1
        return " ✗ 未找到: ['X']", 1, 1
    r2 = run_case({**base, "act_assert_ocr": always_fail},
                  [{"action": "assert_ocr", "contains": ["X"], "name": "t1"}])
    text2 = "\n".join(r2.get("report", []))
    print("案例2 报告:\n" + text2 + "\n")
    check("重试耗尽：共尝试 3 次（1+2）", calls2["n"] == 3)
    check("最终只计 1 次失败", r2.get("fails", 0) == 1)
    check("verdict == FAIL", r2["verdict"] == "FAIL")
    check("报告含「重试耗尽」", "重试耗尽" in text2)

    # 案例3：tap_text 失败一次（弹窗遮挡）→ dismiss 自愈 → PASS
    calls3 = {"n": 0}
    def flaky_tap(st):
        calls3["n"] += 1
        if calls3["n"] == 1:
            return " ✗ 未找到文字 '登录'", 1, 0
        return " -> tap(1,1) '登录'", 0, 0
    dismissed = {"n": 0}
    def dismiss():
        dismissed["n"] += 1
        return 1
    r3 = run_case({**base, "act_tap_text": flaky_tap, "recover_dismiss_popups": dismiss,
                   "act_assert_ocr": lambda st, out_dir, i: (" ✓ 包含: ['Y']", 0, 1)},
                  [{"action": "launch"},
                   {"action": "tap_text", "text": "登录"},
                   {"action": "assert_ocr", "contains": ["Y"], "name": "t2"}])
    check("tap 自愈后整体 verdict == PASS", r3.get("verdict") == "PASS")
    print("案例3（tap 自愈）: 尝试 %d 次, 弹窗点了 %d 个, verdict=%s"
          % (calls3["n"], dismissed["n"], r3.get("verdict")))
    check("tap_text 两次尝试后成功", calls3["n"] == 2)
    check("诊断确实执行了弹窗恢复", dismissed["n"] >= 1)

    print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
