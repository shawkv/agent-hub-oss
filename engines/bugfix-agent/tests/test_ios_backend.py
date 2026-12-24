"""iOS 设备后端单元测试（无模拟器依赖）——契约完整性与显式失败语义。

跑法: cd 05_Workflows/bugfix-agent && .venv/bin/python tests/test_ios_backend.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.device_backend import for_journey          # noqa: E402
from src import adb_actions, ios_actions            # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


def main():
    check("platform=ios → ios_actions", for_journey({"platform": "ios"}) is ios_actions)
    check("无 platform 默认 android（向后兼容）", for_journey({}) is adb_actions)
    check("platform=android → adb_actions", for_journey({"platform": "android"}) is adb_actions)
    try:
        for_journey({"platform": "harmony"})
        check("未知平台显式拒绝", False)
    except ValueError:
        check("未知平台显式拒绝", True)

    need = [n for n in dir(adb_actions)
            if n.startswith(("act_", "recover_", "preflight"))]
    missing = [n for n in need if not hasattr(ios_actions, n)]
    check(f"契约完整（{len(need)} 个动作/恢复原语全实现）", not missing)
    if missing:
        print("    缺口:", missing)

    d, f, a = ios_actions.act_tap_text({"text": "登录"})
    check("tap_text 无 bundle_id/无 maestro → 显式失败", f == 1)
    d, f, a = ios_actions.act_launch({})
    check("launch 无 bundle_id → 显式失败", f == 1 and "bundle_id" in d)

    try:
        ios_actions.screenshot("../evil", "x")
        check("screenshot 路径穿越拦截", False)
    except ValueError:
        check("screenshot 路径穿越拦截", True)

    # 设备钉死（2026-08-20 事故后）：set_target 白名单 + act 入口拦截
    try:
        ios_actions.set_target("evil; rm -rf")
        check("set_target 恶意 udid 拦截", False)
    except ValueError:
        check("set_target 恶意 udid 拦截", True)
    ios_actions._TARGET["udid"] = ""
    d, f, a = ios_actions.act_tap_text(
        {"text": "x", "bundle_id": "com.apple.mobilesafari", "udid": "evil; rm"})
    check("act 入口恶意 udid 显式失败", f == 1 and "非法" in d)
    d, f, a = ios_actions.act_tap_text({"text": "x", "bundle_id": "com.apple.mobilesafari"})
    check("未设置目标模拟器时显式失败（宁停不猜）", f == 1)

    print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
