"""agentest 后端单元测试（无模拟器/无 agentest 服务依赖）。

覆盖：后端选择矩阵（判定是代码）/ 动作契约完整性 / 树解析与降级路径 /
断言双通道（a11y 命中免 OCR，未中 OCR 兜底）/ 证据钩子落盘。
跑法: cd 05_Workflows/bugfix-agent && .venv/bin/python tests/test_agentest_backend.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import adb_actions as A                     # noqa: E402
from src import agentest_actions as AG               # noqa: E402
from src import device_backend as DB                 # noqa: E402
from src import ios_actions, agentest_client         # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


class _EnvCtx:
    """临时环境变量上下文（退出恢复原值）。"""

    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        self.saved = {k: os.environ.get(k) for k in self.kw}
        for k, v in self.kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class FakeClient:
    """假 MCP 客户端：call_tool 返回预置 content，记录最近调用。"""

    def __init__(self, payloads=None, error=None):
        self.payloads = payloads or {}
        self.error = error
        self.calls = []

    def call_tool(self, name, args=None, timeout=60):
        self.calls.append((name, args))
        if self.error:
            import subprocess
            raise subprocess.CalledProcessError(1, f"agentest:{name}",
                                                stderr=self.error)
        return [{"type": "text", "text": json.dumps(self.payloads.get(name, {}))}]


def _patch(obj, name, fn):
    """替换模块函数并返回还原函数（纯脚本测试，进程退出前手动还原）。"""
    old = getattr(obj, name)
    setattr(obj, name, fn)
    return lambda: setattr(obj, name, old)


def main():
    # ---------- 1. 后端选择矩阵（向后兼容不破坏） ----------
    with _EnvCtx(ANDROID_SERIAL=None, AGENTEST_CMD=None, AGENTEST_DISABLE=None):
        check("无 platform 默认 android+adb（向后兼容）", DB.for_journey({}) is A)
        check("platform=android → adb", DB.for_journey({"platform": "android"}) is A)
        check("显式 backend=adb → adb（模拟器也不抢）",
              DB.for_journey({"platform": "android", "backend": "adb"}) is A)
        try:
            DB.for_journey({"backend": "maestro"})
            check("未知 backend 显式拒绝", False)
        except ValueError:
            check("未知 backend 显式拒绝", True)
        try:
            DB.for_journey({"platform": "harmony"})
            check("未知平台显式拒绝", False)
        except ValueError:
            check("未知平台显式拒绝", True)

    with _EnvCtx(ANDROID_SERIAL="198.51.100.8:5555", AGENTEST_CMD="/usr/bin/true",
                 AGENTEST_DISABLE=None, AGENTEST_ALLOW_REALDEVICE=None):
        check("真机+无授权 自动升级仍回 adb（默认红线）", DB.for_journey({}) is A)
        try:
            DB.for_journey({"backend": "agentest"})
            check("真机声明 agentest → 显式拒绝（helper APK 红线）", False)
        except ValueError:
            check("真机声明 agentest → 显式拒绝（helper APK 红线）", True)

    with _EnvCtx(ANDROID_SERIAL="198.51.100.8:5555", AGENTEST_CMD="/usr/bin/true",
                 AGENTEST_DISABLE=None, AGENTEST_ALLOW_REALDEVICE="1"):
        check("真机+授权 自动升级 agentest", DB.for_journey({}) is AG)
        check("真机+授权 显式 agentest 放行",
              DB.for_journey({"backend": "agentest"}) is AG)

    with _EnvCtx(ANDROID_SERIAL="198.51.100.8:5555", AGENTEST_CMD="/usr/bin/true",
                 AGENTEST_DISABLE=None, AGENTEST_ALLOW_REALDEVICE="0"):
        try:
            DB.for_journey({"backend": "agentest"})
            check("真机授权位非 1 → 仍拒绝（只认字面 1）", False)
        except ValueError:
            check("真机授权位非 1 → 仍拒绝（只认字面 1）", True)

    with _EnvCtx(ANDROID_SERIAL="emulator-5554", AGENTEST_CMD="/usr/bin/true",
                 AGENTEST_DISABLE=None):
        check("模拟器声明 agentest → agentest 后端",
              DB.for_journey({"backend": "agentest"}) is AG)
        check("模拟器+CLI 可用 → 自动升级 agentest", DB.for_journey({}) is AG)
        check("last_backend 记账", DB.last_backend() == "agentest")

    restore_cmd = _patch(agentest_client, "resolved_cmd", lambda: None)
    with _EnvCtx(ANDROID_SERIAL="emulator-5554", AGENTEST_CMD=None,
                 AGENTEST_DISABLE=None):
        check("CLI 不可用自动升级回退 adb", DB.for_journey({}) is A)
    restore_cmd()

    with _EnvCtx(ANDROID_SERIAL="emulator-5554", AGENTEST_CMD="/usr/bin/true",
                 AGENTEST_DISABLE="1"):
        check("AGENTEST_DISABLE=1 全局关闭自动升级", DB.for_journey({}) is A)

    check("platform=ios → ios_actions（现状不变）",
          DB.for_journey({"platform": "ios"}) is ios_actions)

    # ---------- 2. 动作契约完整性 ----------
    need = [n for n in dir(A) if n.startswith(("act_", "recover_", "preflight"))]
    missing = [n for n in need if not hasattr(AG, n)]
    check(f"契约完整（{len(need)} 个动作/恢复原语全实现）", not missing)
    if missing:
        print("    缺口:", missing)

    # ---------- 3. 树解析 ----------
    sample = {"root": {"children": [
        {"text": "", "bounds": "[0,0][1080,2400]"},
        {"text": "登录", "bounds": "[400,1390][440,1420]"},
        {"content-desc": "返回", "bounds": [10, 20, 60, 70]},
        {"text": "零面积", "bounds": "[5,5][5,5]"},
    ]}}
    fake = FakeClient({"agentest_get_ui_tree": sample})
    restore = _patch(agentest_client, "client", lambda: fake)
    nodes = AG._tree_nodes()
    check("树解析：root 键下降，根节点+4 子节点全收集", len(nodes) == 5)
    check("树解析：文本节点坐标中心", AG._find_text_hit("登录") == (420, 1405))
    check("树解析：content-desc 等价命中", AG._find_text_hit("返回") == (35, 45))
    check("树解析：零面积不命中", AG._find_text_hit("零面积") is None)
    check("树解析：未找到返回 None", AG._find_text_hit("不存在") is None)
    check("bounds 兼容字符串/数组/字典",
          AG._bounds({"bounds": "[1,2][3,4]"}) == (1, 2, 3, 4)
          and AG._bounds({"bounds": [1, 2, 3, 4]}) == (1, 2, 3, 4)
          and AG._bounds({"bounds": {"left": 1, "top": 2, "right": 3,
                                     "bottom": 4}}) == (1, 2, 3, 4)
          and AG._bounds({"bounds": "junk"}) == (0, 0, 0, 0))
    restore()

    # ---------- 4. 树不可用 → legacy XML 回退 ----------
    xml = ('<node text="登录" bounds="[400,1390][440,1420]"/>'
           '<node text="取消" bounds="[100,100][200,140]"/>')
    restore_tree = _patch(AG, "_tree_nodes",
                          lambda: (_ for _ in ()).throw(ValueError("tree down")))
    restore_dump = _patch(A, "_ui_dump", lambda: xml)
    check("降级：XML 正则命中 tap 坐标", AG._find_text_hit("登录") == (420, 1405))
    check("降级：wait_text 判存", AG._text_present("登录") is True)
    hit = AG._find_set_hit({"取消"}, AG._DISMISS_XML_RE)
    check("降级：白名单弹窗命中", hit == (150, 120))
    restore_dump()
    restore_dump2 = _patch(A, "_ui_dump", lambda: "")
    check("降级：XML 空树判不存在", AG._text_present("登录") is False)
    restore_dump2()
    restore_tree()

    # ---------- 5. tap_text 滚动搜索 + 坐标点击走 adb ----------
    adb_calls = []
    restore_run = _patch(A, "run",
                         lambda cmd, timeout=60, **kw: adb_calls.append(cmd)
                         or type("R", (), {"returncode": 0})())
    seq = {"n": 0}

    def _flaky_tree():
        seq["n"] += 1
        if seq["n"] == 1:
            return [("", "", (0, 0, 0, 0))]
        return [("购物车", "", (100, 200, 140, 230))]

    restore_t = _patch(AG, "_tree_nodes", _flaky_tree)
    d, f, _a = AG.act_tap_text({"text": "购物车", "scroll": 2})
    swipes = [c for c in adb_calls if "swipe" in c]
    taps = [c for c in adb_calls if "tap" in c]
    check("tap_text：第 2 轮命中不失败", f == 0 and "(120,215)" in d)
    check("tap_text：滚动 1 次后命中", len(swipes) == 1)
    check("tap_text：坐标点击经 adb（钉死 ANDROID_SERIAL）", len(taps) == 1)
    restore_t()
    restore_run()

    # ---------- 6. 断言双通道 ----------
    tmp = tempfile.mkdtemp(prefix="agentest-test-")
    png = os.path.join(tmp, "shot.png")
    open(png, "wb").write(b"\x89PNG")
    restore_shot = _patch(A, "screenshot", lambda out_dir, name: png)
    restore_tree2 = _patch(AG, "_tree_nodes",
                           lambda: [("首页", "", (0, 0, 1, 1)),
                                    ("常用功能", "", (0, 0, 1, 1))])
    ocr_called = []

    def _no_ocr(p):
        ocr_called.append(p)
        raise AssertionError("a11y 命中不应触发 OCR")

    restore_ocr = _patch(A, "ocr_text", _no_ocr)
    d, f, a = AG.act_assert_ocr({"contains": ["常用功能"]}, tmp, 1)
    check("断言：a11y 命中即过且不跑 OCR", f == 0 and a == 1 and "a11y" in d
          and not ocr_called)
    restore_ocr()
    restore_tree3 = _patch(AG, "_tree_nodes",
                           lambda: [("首页", "", (0, 0, 1, 1))])
    restore_ocr2 = _patch(A, "ocr_text", lambda p: "常用功能 由自绘渲染")
    d, f, a = AG.act_assert_ocr({"contains": ["常用功能"]}, tmp, 1)
    check("断言：树未见 → OCR 兜底通过", f == 0 and a == 1 and "OCR" in d)
    restore_ocr2()
    restore_ocr3 = _patch(A, "ocr_text", lambda p: "完全无关内容")
    d, f, a = AG.act_assert_ocr({"contains": ["常用功能"]}, tmp, 1)
    check("断言：双通道都未命中 → 失败计 1", f == 1 and a == 1)
    restore_ocr3()
    restore_tree3()
    restore_tree2()
    restore_shot()

    # ---------- 7. launch + 证据钩子 ----------
    with _EnvCtx(ANDROID_SERIAL="emulator-5554", AGENTEST_ALLOW_REALDEVICE=None):
        fake2 = FakeClient({"agentest_connect": {"framework": "native",
                                                 "backend": "helper+grpc"}})
        restore_cli = _patch(agentest_client, "client", lambda: fake2)
        d, f, _a = AG.act_launch("com.example.app")
        check("launch：connect 成功且显式传 deviceId",
              f == 0 and fake2.calls[0][1].get("packageName") == "com.example.app"
              and fake2.calls[0][1].get("deviceId") == "emulator-5554")
        check("launch：connect 元数据入 _META",
              AG._META.get("framework") == "native")
        check("launch：模拟器授权留痕=False",
              AG._META.get("realdevice_authorized") is False)

    with _EnvCtx(ANDROID_SERIAL="198.51.100.8:5555", AGENTEST_ALLOW_REALDEVICE="1"):
        fake4 = FakeClient({"agentest_connect": {"framework": "native"}})
        restore_cli4 = _patch(agentest_client, "client", lambda: fake4)
        AG.act_launch("com.example.app")
        check("launch：真机+授权留痕=True",
              AG._META.get("realdevice_authorized") is True)
        restore_cli4()
        out = AG.collect_evidence(tmp)
        check("证据：logcat+meta 落盘并返回报告行",
              os.path.isfile(os.path.join(tmp, "agentest-logcat.txt"))
              and os.path.isfile(os.path.join(tmp, "agentest-meta.json"))
              and "agentest-logcat.txt" in out)
        meta = json.load(open(os.path.join(tmp, "agentest-meta.json")))
        check("证据：meta 含框架信息", meta.get("framework") == "native")
        fake3 = FakeClient(error="boom")
        restore_cli3 = _patch(agentest_client, "client", lambda: fake3)
        try:
            AG.act_launch("com.example.app")
            check("launch：connect 失败显性上抛（交 M2 自愈）", False)
        except subprocess.CalledProcessError:
            check("launch：connect 失败显性上抛（交 M2 自愈）", True)
        out = AG.collect_evidence(tmp)
        check("证据：失败显性留痕不阻塞收尾", "获取失败" in out)
        restore_cli3()
        restore_cli()

    print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
