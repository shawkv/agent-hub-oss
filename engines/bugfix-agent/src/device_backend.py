"""设备后端抽象 — 按 journey.platform/backend 选择动作原语模块。

三个后端实现同一 API 契约（与 adb_actions 一致）：
  preflight() / act_launch / act_tap_text / act_input_text / act_tap / act_swipe /
  act_back / act_wait / act_wait_text / act_wait_gone / act_allow_permissions /
  act_screenshot(st, out_dir, i) / act_assert_ocr(st, out_dir, i) /
  recover_* 自愈原语
均返回 (报告细节, fails增量, asserts增量)。新平台接入 = 新增一个模块实现该契约。

后端选择规则（android，判定全部是代码，不交给模型）：
- journey.backend 显式声明优先（"agentest" / "adb"）；
- 未声明时自动升级：ANDROID_SERIAL 为 emulator-* 且 agentest CLI 可用
  （AGENTEST_DISABLE=1 全局关闭）→ agentest；否则 adb（向后兼容）；
- 真机默认禁止 agentest（helper APK 自动安装红线）→ 强制 adb；
  用户明确授权（知晓将自动安装 2 个 helper APK）后由会话设
  AGENTEST_ALLOW_REALDEVICE=1 解锁，真机同样自动升级/可显式声明。
"""
import os

from . import adb_actions

_IOS = None
_AGENTEST = None
_LAST = "adb"


def last_backend():
    """最近一次 for_journey 选中的后端名（验证报告/证据账本用）。"""
    return _LAST


def _agentest_allowed():
    """自动升级条件：未禁用 + CLI 可用 +（模拟器 或 已授权真机）。"""
    if os.environ.get("AGENTEST_DISABLE") == "1":
        return False
    from . import agentest_client
    if not agentest_client.available():
        return False
    serial = os.environ.get("ANDROID_SERIAL", "")
    if serial.startswith("emulator-"):
        return True
    return agentest_client.allow_realdevice()      # 真机须用户明确授权


def for_journey(journey):
    """按 journey 选择后端；默认 android+adb（向后兼容现有 journey）。"""
    global _LAST, _IOS, _AGENTEST
    journey = journey or {}
    platform = journey.get("platform", "android").lower()
    if platform == "android":
        backend = str(journey.get("backend", "")).lower()
        if backend not in ("", "adb", "agentest"):
            raise ValueError(f"未知 android 后端: {backend!r}（支持 adb / agentest）")
        if backend == "agentest" or (not backend and _agentest_allowed()):
            serial = os.environ.get("ANDROID_SERIAL", "")
            from . import agentest_client
            if not serial.startswith("emulator-") and not agentest_client.allow_realdevice():
                raise ValueError(
                    "agentest 后端默认仅允许模拟器（ANDROID_SERIAL=emulator-*）；"
                    "真机会被自动安装 2 个 helper APK，须用户明确授权后由会话设 "
                    "AGENTEST_ALLOW_REALDEVICE=1，或改用 adb 后端")
            if _AGENTEST is None:
                from . import agentest_actions
                _AGENTEST = agentest_actions
            _LAST = "agentest"
            return _AGENTEST
        _LAST = "adb"
        return adb_actions
    if platform == "ios":
        if _IOS is None:
            from . import ios_actions
            _IOS = ios_actions
        _LAST = "ios"
        return _IOS
    raise ValueError(f"未知设备平台: {platform!r}（支持 android / ios）")
