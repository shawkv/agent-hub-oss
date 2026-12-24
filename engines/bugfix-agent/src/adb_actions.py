"""adb 动作原语 — 从 pipeline-scripts/device-verify.py 提取为可复用函数。
与脚本版差异：不再 sys.exit / 不写报告文件，改为返回 (报告行, fails增量, asserts增量)，
行为逻辑保持一致（M1 验收标准=与脚本版同结果）。
"""
import json, os, re, subprocess, time

from . import safepath

ADB = "adb"
# 双设备时裸 adb 会报 "more than one device"；遵循 Android 标准的 ANDROID_SERIAL 选设备
SERIAL = os.environ.get("ANDROID_SERIAL", "")
HERE = os.path.dirname(os.path.abspath(__file__))
OCR_SWIFT = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir,
                                          "pipeline-scripts", "ocr.swift"))
OCR_BIN = "/tmp/bugfix-agent-ocr-bin"   # 预编译缓存：swift 直跑 2.8s/次 → 二进制 1.4s/次


def _ensure_ocr_bin():
    """ocr.swift 预编译一次（源更新自动重编）；失败返回 None 回退 swift 直跑。"""
    try:
        if not os.path.exists(OCR_BIN) or os.path.getmtime(OCR_SWIFT) > os.path.getmtime(OCR_BIN):
            r = subprocess.run(["swiftc", "-O", OCR_SWIFT, "-o", OCR_BIN],
                               capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                return None
        return OCR_BIN
    except Exception:
        return None


def _adb_cmd(cmd):
    """给 adb 命令注入 -s $ANDROID_SERIAL（设置了才注入）。"""
    if SERIAL and cmd and cmd[0] == ADB:
        return [ADB, "-s", SERIAL] + cmd[1:]
    return cmd


def run(cmd, timeout=60, **kw):
    # 一切 adb/外部调用必须有界：设备瞬断时挂死比失败更难排查（失败要显式）
    return subprocess.run(_adb_cmd(cmd), capture_output=True, text=True, timeout=timeout, **kw)


def inject_credentials():
    """凭据注入：~/.xa_api/config.json（0600）→ XA_* 环境变量，与脚本版一致。"""
    cfg_path = os.path.expanduser("~/.xa_api/config.json")
    if os.path.isfile(cfg_path):
        try:
            cfg = json.load(open(cfg_path))
            for k, v in cfg.items():
                os.environ.setdefault("XA_" + str(k).upper(), str(v))
        except Exception:
            pass


def preflight():
    r = run([ADB, "devices"])
    return [l for l in r.stdout.strip().splitlines()[1:] if l.strip() and "device" in l]


def screenshot(out_dir, name):
    # 内联防护：先验原始串（normpath 会消解 '..' 造成漏拦），目录须绝对且无 '..' 段，
    # 文件名 basename 化禁分隔符（路径穿越高危修复）
    raw_dir = str(out_dir or "")
    out_dir = os.path.normpath(raw_dir)
    name = os.path.basename(str(name or "").replace("\\", "_"))
    if (not os.path.isabs(raw_dir) or ".." in raw_dir.split(os.sep)
            or not name or "/" in name or ".." in name):
        raise ValueError(f"非法截图路径: {raw_dir!r}/{name!r}")
    path = os.path.join(out_dir, name + ".png")
    with open(path, "wb") as f:
        subprocess.run(_adb_cmd([ADB, "exec-out", "screencap", "-p"]), stdout=f,
                       check=True, timeout=30)
    return path


def ocr_text(png):
    b = _ensure_ocr_bin()
    r = run([b, png] if b else ["swift", OCR_SWIFT, png])
    if r.returncode != 0:
        return ""
    return "\n".join(line.split("] ", 1)[-1] for line in r.stdout.splitlines())


def _ui_dump():
    # 单 roundtrip 优先（省一次 pull 往返）；拿不到 hierarchy 再回退 dump+pull 两步。
    # 临时文件带 pid 隔离，避免跨进程抢占/替换（临时路径中危修复）
    tmp = f"/tmp/onehub-ui-{os.getpid()}.xml"
    r = run([ADB, "exec-out", "uiautomator", "dump", "/dev/tty"], check=False, timeout=30)
    out = r.stdout or ""
    i = out.find("<hierarchy")
    if i >= 0:
        return out[i:]
    run([ADB, "shell", "uiautomator", "dump", "/sdcard/ui.xml"], check=False)
    run([ADB, "pull", "/sdcard/ui.xml", tmp], check=False)
    try:
        return open(tmp, encoding="utf-8", errors="ignore").read()
    except OSError:
        return ""


def act_launch(pkg):
    r = run([ADB, "shell", "cmd", "package", "resolve-activity", "--brief", pkg])
    entry = (r.stdout.strip().splitlines() or [""])[-1].strip()
    if entry:
        run([ADB, "shell", "am", "start", "-n", entry], check=True)
    else:
        run([ADB, "shell", "monkey", "-p", pkg, "-c",
             "android.intent.category.LAUNCHER", "1"], check=False)
    return "", 0, 0


def act_tap_text(st):
    scroll = int(st.get("scroll", 0))
    target = st["text"]
    hit = None
    for k in range(scroll + 1):
        if k > 0:
            run([ADB, "shell", "input", "swipe", "540", "1800", "540", "900", "600"],
                check=False)
            time.sleep(1.2)
        xml = _ui_dump()
        if not xml:
            continue
        for m in re.finditer(
                r'(?:text|content-desc)="' + re.escape(target) +
                r'"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
            x1, y1, x2, y2 = map(int, m.groups())
            if (x2 - x1) * (y2 - y1) > 0:
                hit = ((x1 + x2) // 2, (y1 + y2) // 2)
                break
        if hit:
            break
    if not hit:
        return f" ✗ 未找到文字 {target!r}（可能被弹窗遮挡）", 1, 0
    run([ADB, "shell", "input", "tap", str(hit[0]), str(hit[1])], check=False)
    return f" -> tap({hit[0]},{hit[1]}) {target!r}", 0, 0


def act_allow_permissions(st):
    # 循环点掉阻断型弹窗（权限：WHILE USING THE APP / ALLOW；更新：暂不升级）
    rounds = int(st.get("max", 8))
    allowed = 0
    for _ in range(rounds):
        xml = _ui_dump()
        if not xml:
            break
        m = re.search(
            r'text="(WHILE USING THE APP|ALLOW|仅在使用该应用时允许|允许|暂不升级)"'
            r'[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',
            xml)
        if not m:
            break
        x1, y1, x2, y2 = map(int, m.groups()[1:])
        run([ADB, "shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2)],
            check=False)
        allowed += 1
        time.sleep(2)
    return f" ✓ 处理 {allowed} 个权限弹窗", 0, 0


def act_tap(st):
    run([ADB, "shell", "input", "tap", str(st["x"]), str(st["y"])], check=True)
    return "", 0, 0


def act_swipe(st):
    run([ADB, "shell", "input", "swipe", str(st["x1"]), str(st["y1"]),
         str(st["x2"]), str(st["y2"]), str(st.get("ms", 300))], check=True)
    return "", 0, 0


def act_input_text(st):
    run([ADB, "shell", "input", "text", os.path.expandvars(st["text"])], check=True)
    return "", 0, 0


def act_back(_st):
    run([ADB, "shell", "input", "keyevent", "4"], check=True)
    return "", 0, 0


def act_wait(st):
    time.sleep(float(st.get("seconds", 2)))
    return "", 0, 0


def act_wait_text(st):
    """条件等待：轮询 UI 直到文字出现（替代盲等固定秒数，就绪即走）。"""
    target = st["text"]
    budget = float(st.get("max", 15))
    interval = float(st.get("interval", 1))
    t0 = time.time()
    while time.time() - t0 < budget:
        xml = _ui_dump()
        if xml and re.search(r'(?:text|content-desc)="' + re.escape(target) + '"', xml):
            return f" ✓ 等到 {target!r}（{time.time() - t0:.1f}s）", 0, 0
        time.sleep(interval)
    return f" ✗ {budget}s 内未出现 {target!r}", 1, 0


def act_wait_gone(st):
    """条件等待：轮询 UI 直到文字消失（加载中/弹窗关闭即走）。"""
    target = st["text"]
    budget = float(st.get("max", 15))
    interval = float(st.get("interval", 1))
    t0 = time.time()
    while time.time() - t0 < budget:
        xml = _ui_dump()
        if xml and not re.search(r'(?:text|content-desc)="' + re.escape(target) + '"', xml):
            return f" ✓ {target!r} 已消失（{time.time() - t0:.1f}s）", 0, 0
        time.sleep(interval)
    return f" ✗ {budget}s 内 {target!r} 仍未消失", 1, 0


# ---------------- M2 自愈恢复原语（diagnose_node 调用，白名单化） ----------------

def recover_dismiss_popups():
    """点掉权限/更新类阻断弹窗（与 allow_permissions 同规则），返回处理数。"""
    rounds, allowed = 6, 0
    for _ in range(rounds):
        xml = _ui_dump()
        if not xml:
            break
        m = re.search(
            r'text="(WHILE USING THE APP|ALLOW|仅在使用该应用时允许|允许|暂不升级|以后再说|取消)"'
            r'[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
        if not m:
            break
        x1, y1, x2, y2 = map(int, m.groups()[1:])
        run([ADB, "shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2)],
            check=False)
        allowed += 1
        time.sleep(1.5)
    return allowed


def recover_back():
    run([ADB, "shell", "input", "keyevent", "4"], check=False)
    time.sleep(1.5)


def recover_relaunch(pkg):
    act_launch(pkg)
    time.sleep(3)


def recover_wait(sec=4):
    time.sleep(sec)


def write_text(out_dir, filename, text):
    """验证产物统一写出口（内联防护：先验原始串再 normpath，防 '..' 被归一化消解）。"""
    raw_dir = str(out_dir or "")
    out_dir = os.path.normpath(raw_dir)
    filename = os.path.basename(str(filename or ""))
    if (not os.path.isabs(raw_dir) or ".." in raw_dir.split(os.sep)
            or not filename or "/" in filename or ".." in filename):
        raise ValueError(f"非法写入路径: {raw_dir!r}/{filename!r}")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, filename)
    with open(path, "w") as f:
        f.write(text)
    return path


def act_screenshot(st, out_dir, i):
    p = screenshot(out_dir, f"{i:02d}-{st.get('name', i)}")
    return f" -> {os.path.basename(p)}", 0, 0


def act_assert_ocr(st, out_dir, i):
    p = screenshot(out_dir, f"{i:02d}-assert-{st.get('name', i)}")
    text = ocr_text(p)
    need = st.get("contains", [])
    missing = [n for n in need if n not in text]
    if missing:
        return f" ✗ 未找到: {missing}（截图 {os.path.basename(p)}）", 1, 1
    return f" ✓ 包含: {need}", 0, 1
