"""agentest 设备后端 — verifier 子图第三后端（Android 模拟器专用）。

动作契约与 adb_actions 完全一致（12 动作 + 4 恢复原语，
返回 (报告细节, fails增量, asserts增量)），选择逻辑在 device_backend 强制。

分工原则（只快不慢、行为守恒）：
- 坐标交互原语（tap/swipe/back/wait/input_text/screenshot）直接复用
  adb_actions——adb 已足够快且钉死 ANDROID_SERIAL；
- 树读取（tap_text/wait_text/wait_gone/allow_permissions/assert）走 agentest
  MCP（helper 内进程读树 ~80ms，对比 uiautomator dump ~1.5s）；树不可用时
  逐点回退 legacy XML 路径——最坏情况=现有 adb 行为；
- assert 双通道：a11y 树文本命中即过（快、结构化），未命中回退 Vision OCR
  （自绘内容树采不到）；截图证据两种路径都落盘（证据链不缩水）；
- collect_evidence()：logcat + meta 落 out_dir，由 finalize_node 钩子入报告。

红线：真机默认禁止（须用户明确授权后设 AGENTEST_ALLOW_REALDEVICE=1，
device_backend 强制校验，授权状态入 _META 留痕）。helper APK 自动安装
发生在首次 connect，授权开关未开时真机到不了这一步。
"""
import json
import os
import re
import subprocess
import time

from . import adb_actions as A
from . import agentest_client

_META = {}          # connect/device_info 返回的设备与框架信息（进 agentest-meta.json）

_PERM_TEXTS = {"WHILE USING THE APP", "ALLOW", "仅在使用该应用时允许", "允许", "暂不升级"}
_DISMISS_TEXTS = _PERM_TEXTS | {"以后再说", "取消"}
_PERM_XML_RE = re.compile(
    r'text="(WHILE USING THE APP|ALLOW|仅在使用该应用时允许|允许|暂不升级)"'
    r'[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"')
_DISMISS_XML_RE = re.compile(
    r'text="(WHILE USING THE APP|ALLOW|仅在使用该应用时允许|允许|暂不升级|以后再说|取消)"'
    r'[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"')


# ---------------- UI 树读取（agentest 快路径 + legacy 回退） ----------------

def _bounds(node):
    """防御性解析 bounds："[x1,y1][x2,y2]" / [4 数组] / {left,top,right,bottom}。"""
    b = node.get("bounds")
    try:
        if isinstance(b, str):
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
            return tuple(map(int, m.groups())) if m else (0, 0, 0, 0)
        if isinstance(b, (list, tuple)) and len(b) == 4:
            return tuple(int(v) for v in b)
        if isinstance(b, dict):
            return (int(b["left"]), int(b["top"]),
                    int(b["right"]), int(b["bottom"]))
    except (TypeError, ValueError, KeyError):
        return (0, 0, 0, 0)
    return (0, 0, 0, 0)


def _walk(node, out):
    if not isinstance(node, dict):
        return
    text = str(node.get("text") or "")
    desc = str(node.get("contentDesc") or node.get("content-desc") or "")
    out.append((text, desc, _bounds(node)))
    for ch in node.get("children") or []:
        _walk(ch, out)


def _tree_nodes():
    """agentest_get_ui_tree(format=full) → [(text, desc, (x1,y1,x2,y2)), ...]。

    解析失败/超时/空树 → 异常上抛，由调用方逐点回退 legacy XML 路径。
    """
    res = agentest_client.client().call_tool(
        "agentest_get_ui_tree", {"format": "full"}, timeout=30)
    text = agentest_client.content_text(res)
    i = text.find("{")
    if i < 0:
        raise ValueError("agentest UI 树非 JSON 内容")
    data = json.loads(text[i:])
    root = data
    for k in ("root", "tree", "hierarchy", "node"):
        if isinstance(data.get(k), dict):
            root = data[k]
            break
    out = []
    _walk(root, out)
    if not out:
        raise ValueError("agentest UI 树为空")
    return out


def _find_text_hit(target):
    """树精确匹配 text/content-desc（面积>0）；树不可用回退 uiautomator XML 正则。"""
    try:
        for text, desc, (x1, y1, x2, y2) in _tree_nodes():
            if target in (text, desc) and (x2 - x1) * (y2 - y1) > 0:
                return ((x1 + x2) // 2, (y1 + y2) // 2)
        return None
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError,
            ValueError, OSError):
        return _find_text_hit_legacy(target)   # 降级=现有 adb 行为，显性路径

def _find_text_hit_legacy(target):
    xml = A._ui_dump()
    if not xml:
        return None
    m = re.search(r'(?:text|content-desc)="' + re.escape(target) +
                  r'"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if (x2 - x1) * (y2 - y1) <= 0:
        return None
    return ((x1 + x2) // 2, (y1 + y2) // 2)


def _text_present(target):
    """wait_text/wait_gone 判存：树优先，legacy 回退（与原判据同语义：属性精确匹配）。"""
    try:
        return any(target in (t, d) for t, d, _ in _tree_nodes())
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError,
            ValueError, OSError):
        xml = A._ui_dump()
        return bool(xml) and re.search(
            r'(?:text|content-desc)="' + re.escape(target) + '"', xml) is not None


def _find_set_hit(texts, xml_re):
    """白名单集合命中（权限/弹窗）：树优先，legacy XML 正则回退。"""
    try:
        for text, desc, (x1, y1, x2, y2) in _tree_nodes():
            if (text in texts or desc in texts) and (x2 - x1) * (y2 - y1) > 0:
                return ((x1 + x2) // 2, (y1 + y2) // 2)
        return None
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError,
            ValueError, OSError):
        xml = A._ui_dump()
        if not xml:
            return None
        m = xml_re.search(xml)
        if not m:
            return None
        x1, y1, x2, y2 = map(int, m.groups()[1:])
        return ((x1 + x2) // 2, (y1 + y2) // 2)


def _tap_by_texts(texts, xml_re, rounds, dwell):
    """按文本白名单循环点掉弹窗（与 adb_actions 同节奏），返回处理数。"""
    allowed = 0
    for _ in range(rounds):
        hit = _find_set_hit(texts, xml_re)
        if not hit:
            break
        A.run([A.ADB, "shell", "input", "tap", str(hit[0]), str(hit[1])],
              check=False)
        allowed += 1
        time.sleep(dwell)
    return allowed


# ---------------- 动作契约（与 adb_actions 同签名同返回） ----------------

def preflight():
    """设备清单：与 adb 后端同源（adb devices），不启动 agentest 进程。"""
    return A.preflight()


def act_launch(pkg):
    """agentest_connect：拉起应用 + 等 idle + 框架探测；返回树暂不展开（证据在 meta）。"""
    args = {"packageName": pkg}
    _META["pkg"] = pkg                        # get_logs 需要 packageName 过滤 PID
    serial = os.environ.get("ANDROID_SERIAL", "")
    if serial:
        args["deviceId"] = serial              # 设备钉死：显式传 ANDROID_SERIAL
    _META["device_serial"] = serial            # 授权留痕：真机+授权可审计
    _META["realdevice_authorized"] = bool(serial)
    _META["realdevice_authorized"] &= (
        not serial.startswith("emulator-") and agentest_client.allow_realdevice())
    res = agentest_client.client().call_tool(
        "agentest_connect", args, timeout=90)  # 首次 connect 含 helper 安装 5-8s
    try:
        text = agentest_client.content_text(res)
        i = text.find("{")
        if i >= 0:
            _META.update(json.loads(text[i:]))
        else:
            _META["connect"] = "non-json"
    except (ValueError, json.JSONDecodeError):
        _META["connect"] = "unparseable"       # 元数据缺失不阻塞验证，证据留痕
    return "", 0, 0


def act_tap_text(st):
    """滚动搜索文字并点击：树快路径查找（~80ms/轮），坐标点击仍走 adb（钉死串口）。"""
    scroll = int(st.get("scroll", 0))
    target = st["text"]
    hit = None
    for k in range(scroll + 1):
        if k > 0:
            A.run([A.ADB, "shell", "input", "swipe",
                   "540", "1800", "540", "900", "600"], check=False)
            time.sleep(1.2)
        hit = _find_text_hit(target)
        if hit:
            break
    if not hit:
        return f" ✗ 未找到文字 {target!r}（可能被弹窗遮挡）", 1, 0
    A.run([A.ADB, "shell", "input", "tap", str(hit[0]), str(hit[1])], check=False)
    return f" -> tap({hit[0]},{hit[1]}) {target!r}", 0, 0


def act_allow_permissions(st):
    n = _tap_by_texts(_PERM_TEXTS, _PERM_XML_RE, int(st.get("max", 8)), 2)
    return f" ✓ 处理 {n} 个权限弹窗", 0, 0


def act_tap(st):
    return A.act_tap(st)


def act_swipe(st):
    return A.act_swipe(st)


def act_input_text(st):
    return A.act_input_text(st)


def act_back(st):
    return A.act_back(st)


def act_wait(st):
    return A.act_wait(st)


def act_screenshot(st, out_dir, i):
    return A.act_screenshot(st, out_dir, i)


def act_wait_text(st):
    """条件等待（树轮询 ~80ms/次，判据与 legacy 一致）。"""
    target = st["text"]
    budget = float(st.get("max", 15))
    interval = float(st.get("interval", 1))
    t0 = time.time()
    while time.time() - t0 < budget:
        if _text_present(target):
            return f" ✓ 等到 {target!r}（{time.time() - t0:.1f}s）", 0, 0
        time.sleep(interval)
    return f" ✗ {budget}s 内未出现 {target!r}", 1, 0


def act_wait_gone(st):
    target = st["text"]
    budget = float(st.get("max", 15))
    interval = float(st.get("interval", 1))
    t0 = time.time()
    while time.time() - t0 < budget:
        if not _text_present(target):
            return f" ✓ {target!r} 已消失（{time.time() - t0:.1f}s）", 0, 0
        time.sleep(interval)
    return f" ✗ {budget}s 内 {target!r} 仍未消失", 1, 0


def act_assert_ocr(st, out_dir, i):
    """断言双通道：截图证据必落盘；a11y 树命中即过，树未见回退 Vision OCR。"""
    p = A.screenshot(out_dir, f"{i:02d}-assert-{st.get('name', i)}")
    need = st.get("contains", [])
    try:
        joined = "\n".join(t for t, _, _ in _tree_nodes() if t)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError,
            ValueError, OSError):
        joined = None                          # 树不可用：直接 OCR（行为=legacy）
    if joined is not None:
        missing = [n for n in need if n not in joined]
        if not missing:
            return f" ✓ 包含: {need}（a11y）", 0, 1
        # 树未见 → 自绘内容可能漏采 → OCR 兜底（两份证据同屏）
    text = A.ocr_text(p)
    missing = [n for n in need if n not in text]
    if missing:
        return f" ✗ 未找到: {missing}（截图 {os.path.basename(p)}）", 1, 1
    return f" ✓ 包含: {need}（OCR 兜底）", 0, 1


# ---------------- M2 自愈恢复原语（diagnose_node 调用，白名单化） ----------------

def recover_dismiss_popups():
    return _tap_by_texts(_DISMISS_TEXTS, _DISMISS_XML_RE, 6, 1.5)


def recover_back():
    A.recover_back()


def recover_relaunch(pkg):
    A.recover_relaunch(pkg)


def recover_wait(sec=4):
    A.recover_wait(sec)


# ---------------- 证据钩子（finalize_node 可选调用） ----------------

def collect_evidence(out_dir):
    """logcat + meta 落盘，返回报告行文本；单项失败显性留痕不阻塞收尾。"""
    lines = []
    pkg = _META.get("pkg", "")
    try:
        res = agentest_client.client().call_tool(
            "agentest_get_logs",
            {"packageName": pkg} if pkg else {},  # 无包名服务端按错误返回，如实留痕
            timeout=30)
        path = A.write_text(out_dir, "agentest-logcat.txt",
                            agentest_client.content_text(res))
        lines.append(f"logcat: {os.path.basename(path)}")
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError,
            OSError) as e:
        lines.append(f"logcat: 获取失败（{e}）")
    try:
        res = agentest_client.client().call_tool(
            "agentest_device_info", {}, timeout=15)
        text = agentest_client.content_text(res)
        i = text.find("{")
        _META["device"] = json.loads(text[i:]) if i >= 0 else text[:200]
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError,
            ValueError, OSError) as e:
        _META["device"] = f"获取失败（{e}）"
    try:
        path = A.write_text(out_dir, "agentest-meta.json",
                            json.dumps(_META, ensure_ascii=False, indent=2))
        lines.append(f"meta: {os.path.basename(path)}")
    except ValueError as e:
        lines.append(f"meta: 写入失败（{e}）")
    return "，".join(lines)
