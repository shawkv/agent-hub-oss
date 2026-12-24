#!/usr/bin/env python3
# device-verify.py — Android 真机场景自动化验证器 v0.1
# 用法: device-verify.py <journey.json>
# 能力: 按旅程定义驱动真机（launch/tap/input/back/wait），逐步截图，
#       用 OCR 断言关键文案，输出 screenshots/ + report.md + 退出码(0=全部断言通过)。
# 依赖: adb + macOS Vision OCR(swift) + python3。iOS 自动化待 v2（需 XCUITest/simctl）。
# 设计定位: 流水线"等价模拟优先验证"的真机补充——旅程报告可写入证据账本，
#           作为 gate-check 条件6(回归)与 V6 维度5(真实环境验证)的证据源。
import json, os, re, subprocess, sys, time, datetime

ADB = "adb"
HERE = os.path.dirname(os.path.abspath(__file__))
OCR_SWIFT = os.path.join(HERE, "ocr.swift")
OCR_BIN = "/tmp/onehub-ocr-bin"          # 预编译缓存：swift 直跑 ~2.8s/次 → 二进制 ~1.4s/次
SERIAL = os.environ.get("ANDROID_SERIAL", "")   # 双设备时按标准变量选设备

def _adb_cmd(cmd):
    if SERIAL and cmd and cmd[0] == ADB:
        return [ADB, "-s", SERIAL] + cmd[1:]
    return cmd

def run(cmd, timeout=60, **kw):
    # 一切 adb/外部调用必须有界：设备瞬断时挂死比失败更难排查（失败要显式）
    return subprocess.run(_adb_cmd(cmd), capture_output=True, text=True, timeout=timeout, **kw)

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

def ui_dump():
    # 单 roundtrip 优先（省一次 pull 往返）；拿不到 hierarchy 再回退 dump+pull 两步
    r = run([ADB, "exec-out", "uiautomator", "dump", "/dev/tty"], check=False, timeout=30)
    out = r.stdout or ""
    i = out.find("<hierarchy")
    if i >= 0:
        return out[i:]
    run([ADB, "shell", "uiautomator", "dump", "/sdcard/ui.xml"], check=False)
    run([ADB, "pull", "/sdcard/ui.xml", "/tmp/onehub-ui.xml"], check=False)
    try:
        return open("/tmp/onehub-ui.xml", encoding="utf-8", errors="ignore").read()
    except OSError:
        return ""

def preflight():
    r = run([ADB, "devices"])
    lines = [l for l in r.stdout.strip().splitlines()[1:] if l.strip() and "device" in l]
    if not lines:
        print("FAIL: 未检测到已连接 Android 设备（adb devices 为空）。请连接设备并开启 USB 调试。")
        sys.exit(2)
    return lines

def screenshot(out_dir, name):
    path = os.path.join(out_dir, f"{name}.png")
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

def main():
    if len(sys.argv) != 2:
        print("用法: device-verify.py <journey.json>"); sys.exit(2)
    # 凭据注入：~/.xa_api/config.json（0600）→ 环境变量，旅程里用 ${XA_PHONE}/${XA_PASSWORD} 引用，禁止硬编码进仓库
    cfg_path = os.path.expanduser("~/.xa_api/config.json")
    if os.path.isfile(cfg_path):
        try:
            cfg = json.load(open(cfg_path))
            for k, v in cfg.items():
                os.environ.setdefault("XA_" + str(k).upper(), str(v))
        except Exception:
            pass
    journey = json.load(open(sys.argv[1]))
    name = journey.get("name", "unnamed")
    pkg = journey.get("package", "")
    steps = journey.get("steps", [])
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = journey.get("output_dir") or os.path.join(HERE, "runs", f"{ts}-{name}")
    os.makedirs(out_dir, exist_ok=True)

    devices = preflight()
    report = [f"# 设备验证报告 — {name}", f"时间: {ts}", f"设备: {len(devices)} 台", f"包名: {pkg}", ""]
    fails, asserts, shots = 0, 0, 0

    for i, st in enumerate(steps, 1):
        act = st.get("action")
        line = f"步骤{i} [{act}]"
        t0 = time.time()
        try:
            if act == "launch":
                # 优先 am start 精确入口（避免 monkey 的 stderr 噪音误判）
                r = run([ADB, "shell", "cmd", "package", "resolve-activity", "--brief", pkg])
                entry = (r.stdout.strip().splitlines() or [""])[-1].strip()
                if entry:
                    run([ADB, "shell", "am", "start", "-n", entry], check=True)
                else:
                    run([ADB, "shell", "monkey", "-p", pkg, "-c",
                         "android.intent.category.LAUNCHER", "1"], check=False)
            elif act == "tap_text":
                # 按文字定位并点击（uiautomator dump + text/content-desc 匹配），可先滚动
                scroll = int(st.get("scroll", 0))
                target = st["text"]
                hit = None
                for k in range(scroll + 1):
                    if k > 0:
                        # 慢速拖拽（600ms）避免 fling 惯性冲过头
                        run([ADB, "shell", "input", "swipe", "540", "1800", "540", "900", "600"],
                            check=False)
                        time.sleep(1.2)
                    xml = ui_dump()
                    if not xml:
                        continue
                    for m in re.finditer(
                            r'(?:text|content-desc)="' + re.escape(target) +
                            r'"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
                        x1, y1, x2, y2 = map(int, m.groups())
                        if (x2 - x1) * (y2 - y1) > 0:   # 跳过 (0,0) 的隐藏副本节点
                            hit = ((x1 + x2) // 2, (y1 + y2) // 2)
                            break
                    if hit:
                        break
                if not hit:
                    fails += 1
                    line += f" ✗ 未找到文字 {target!r}（可能被弹窗遮挡）"
                else:
                    run([ADB, "shell", "input", "tap", str(hit[0]), str(hit[1])], check=False)
                    line += f" -> tap({hit[0]},{hit[1]}) {target!r}"
            elif act == "allow_permissions":
                # 循环点掉阻断型弹窗（权限：WHILE USING THE APP / ALLOW；更新：暂不升级）
                rounds = int(st.get("max", 8))
                allowed = 0
                for _ in range(rounds):
                    xml = ui_dump()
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
                line += f" ✓ 处理 {allowed} 个权限弹窗"
            elif act == "tap":
                run([ADB, "shell", "input", "tap", str(st["x"]), str(st["y"])], check=True)
            elif act == "swipe":
                run([ADB, "shell", "input", "swipe", str(st["x1"]), str(st["y1"]),
                     str(st["x2"]), str(st["y2"]), str(st.get("ms", 300))], check=True)
            elif act == "input_text":
                # 中文需走 ADBKeyboard；ASCII 直接 input text。${VAR} 占位符从环境变量展开
                run([ADB, "shell", "input", "text", os.path.expandvars(st["text"])], check=True)
            elif act == "back":
                run([ADB, "shell", "input", "keyevent", "4"], check=True)
            elif act == "wait":
                time.sleep(float(st.get("seconds", 2)))
            elif act == "wait_text":
                # 条件等待：轮询 UI 直到文字出现（替代盲等固定秒数，就绪即走）
                target, budget = st["text"], float(st.get("max", 15))
                t0 = time.time()
                while time.time() - t0 < budget:
                    xml = ui_dump()
                    if xml and re.search(r'(?:text|content-desc)="' + re.escape(target) + '"', xml):
                        line += f" ✓ 等到 {target!r}（{time.time()-t0:.1f}s）"
                        break
                    time.sleep(float(st.get("interval", 1)))
                else:
                    fails += 1
                    line += f" ✗ {budget}s 内未出现 {target!r}"
            elif act == "wait_gone":
                # 条件等待：轮询 UI 直到文字消失（加载中/弹窗关闭即走）
                target, budget = st["text"], float(st.get("max", 15))
                t0 = time.time()
                while time.time() - t0 < budget:
                    xml = ui_dump()
                    if xml and not re.search(r'(?:text|content-desc)="' + re.escape(target) + '"', xml):
                        line += f" ✓ {target!r} 已消失（{time.time()-t0:.1f}s）"
                        break
                    time.sleep(float(st.get("interval", 1)))
                else:
                    fails += 1
                    line += f" ✗ {budget}s 内 {target!r} 仍未消失"
            elif act == "screenshot":
                p = screenshot(out_dir, f"{i:02d}-{st.get('name', i)}"); shots += 1
                line += f" -> {os.path.basename(p)}"
            elif act == "assert_ocr":
                asserts += 1
                p = screenshot(out_dir, f"{i:02d}-assert-{st.get('name', i)}"); shots += 1
                text = ocr_text(p)
                need = st.get("contains", [])
                missing = [n for n in need if n not in text]
                if missing:
                    fails += 1
                    line += f" ✗ 未找到: {missing}（截图 {os.path.basename(p)}）"
                else:
                    line += f" ✓ 包含: {need}"
            else:
                line += f"（未知动作，跳过）"
            report.append(line + f"（{time.time()-t0:.1f}s）")
        except subprocess.CalledProcessError as e:
            fails += 1
            report.append(line + f" ✗ 执行失败: {e.stderr.strip()[:200]}（{time.time()-t0:.1f}s）")

    verdict = "PASS" if (fails == 0 and asserts > 0) else "FAIL"
    report += ["", f"断言: {asserts} 个, 失败: {fails}", f"结论: {verdict}",
               "", "截图目录: " + out_dir,
               "用途: 报告与截图存入证据账本，可作 gate-check 条件6 / V6 维度5 证据。"]
    open(os.path.join(out_dir, "report.md"), "w").write("\n".join(report))
    print("\n".join(report))
    sys.exit(0 if verdict == "PASS" else 1)

if __name__ == "__main__":
    main()
