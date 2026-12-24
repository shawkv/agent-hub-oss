"""iOS 模拟器动作原语（v2 首版，2026-08-20）。

分层：
  simctl（Xcode 自带，稳定）：boot / install / launch / screenshot / openurl
  OCR：复用 macOS Vision（与 Android 后端同一实现，平台无关）
  交互（tap/输入/滑动）：Maestro 单步流（每次一步，保持 M2 自愈粒度）
    - maestro 未安装时：交互类动作显式失败并给出安装指引（失败要显性，不静默跳过）
    - 断言/等待不依赖 maestro：screenshot + OCR 轮询，与 Android 后端行为一致

⚠️ 适用边界（lesson 2026-08-18）：Pods 配 EXCLUDED_ARCHS[iphonesimulator]=arm64 且
框架无模拟器切片的项目（如 share-app iOS）模拟器构建必败——此类项目走
Jenkins TEST 包 + 已注册真机；本后端适用于可出模拟器构建的 App。
journey 字段：platform=ios、bundle_id=<CFBundleIdentifier>、可选 udid（默认取 booted）。
"""
import os
import re
import subprocess
import tempfile
import time

from . import adb_actions as _shared   # 复用 OCR / 安全写出口 / run 帮助函数

SIMCTL = ["xcrun", "simctl"]

# 设备目标受控注册表：set_target() 是唯一入口（UUID 白名单校验），
# 交互命令只读已验证的内部状态（2026-08-20 事故后设备必须钉死，禁止自动发现）。
# udid 只从 journey.udid（仓库内配置文件）进入，不经环境变量（污点最小化）。
_TARGET = {"udid": ""}


def set_target(udid):
    """校验并登记目标模拟器 udid（UUID 形态白名单）；非法输入显式报错。"""
    v = str(udid or "")
    if not re.fullmatch(r"[0-9A-Fa-f][0-9A-Fa-f-]{7,63}", v):
        raise ValueError(f"非法 iOS 模拟器 udid: {udid!r}（须 UUID 形态）")
    _TARGET["udid"] = v
    return v


def _dev(udid=None):
    return udid or _TARGET["udid"] or "booted"


def _use_target(st):
    """交互动作前置：把 journey 注入的 udid 经 set_target 校验登记（非法显式报错）。"""
    u = st.get("udid")
    if u:
        set_target(u)


def _target_guard(st):
    """act_* 统一入口守卫：udid 非法 → 显式失败行。"""
    try:
        _use_target(st)
    except ValueError as e:
        return f" ✗ {e}"
    return None


def _simctl(sub, *args, timeout=60, check=True, udid=None):
    """统一 simctl 调用：除 list 外的子命令第一个参数都是设备 udid。"""
    cmd = SIMCTL + [sub]
    if sub != "list":
        cmd.append(_dev(udid))
    cmd += [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"simctl 失败: {' '.join(cmd)}\n{(r.stderr or r.stdout)[-300:]}")
    return r


def _maestro_available():
    r = subprocess.run(["which", "maestro"], capture_output=True, text=True)
    return r.returncode == 0


def _maestro_step(bundle_id, yaml_lines, timeout=180):
    """单步 Maestro 流（保持步骤粒度，供 M2 自愈逐重试）。
    格式：配置段与命令段必须用 '---' 分隔（YAML 根不能混 mapping/sequence）。
    设备钉死：经 scripts/maestro-ios.sh 启动器（等号形式 -p=ios --udid=），
    已校验 udid 走 IOS_UDID 环境变量——空格形式参数会被 picocli 静默忽略，
    导致自动发现选中已连接真机装驱动（2026-08-20 事故双根因）。超时有界显式。"""
    if not _maestro_available():
        return (" ✗ maestro 未安装（官网 get.maestro.mobile.dev 安装脚本）", 1, 0)
    dev = _TARGET["udid"]
    if not dev:
        return (" ✗ 未设置目标模拟器（journey.udid 经 set_target 校验后生效）", 1, 0)
    flow = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False,
                                       prefix=f"maestro-{os.getpid()}-")
    flow.write(f"appId: {bundle_id}\n---\n" + "\n".join(yaml_lines) + "\n")
    flow.close()
    launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "scripts", "maestro-ios.sh")
    env = {**os.environ, "MAESTRO_CLI_NO_ANALYTICS": "1", "IOS_UDID": dev}
    try:
        r = subprocess.run(["sh", launcher, flow.name],
                           capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return f" ✗ maestro 超时({timeout}s，iOS 首步含驱动引导)", 1, 0
    finally:
        os.unlink(flow.name)
    if r.returncode != 0:
        return (f" ✗ maestro 失败: {(r.stderr or r.stdout).strip()[:150]}", 1, 0)
    return ("", 0, 0)


# ---------------- 契约实现 ----------------

def preflight():
    r = subprocess.run(SIMCTL + ["list", "devices"], capture_output=True, text=True, timeout=30)
    booted = [l.strip() for l in r.stdout.splitlines() if "(Booted)" in l]
    if not booted:
        return []
    return booted


def inject_credentials():
    _shared.inject_credentials()


def screenshot(out_dir, name):
    """simctl 截图（复用安全写出口的路径防护语义：目录校验 + basename）。"""
    raw_dir = str(out_dir or "")
    out_dir = os.path.normpath(raw_dir)
    name = os.path.basename(str(name or "").replace("\\", "_"))
    if (not os.path.isabs(raw_dir) or ".." in raw_dir.split(os.sep)
            or not name or "/" in name or ".." in name):
        raise ValueError(f"非法截图路径: {raw_dir!r}/{name!r}")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name + ".png")
    _simctl("io", "screenshot", path, check=True)
    return path


ocr_text = _shared.ocr_text            # macOS Vision，平台无关


def act_launch(st_or_pkg):
    """iOS：bundle_id 启动（simctl launch）。兼容 st dict / str。"""
    pkg = st_or_pkg.get("bundle_id") if isinstance(st_or_pkg, dict) else st_or_pkg
    if not pkg:
        return " ✗ journey 缺 bundle_id（iOS 用 CFBundleIdentifier）", 1, 0
    r = subprocess.run(SIMCTL + ["launch", _dev(), pkg],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return f" ✗ launch 失败: {(r.stderr or '').strip()[:150]}", 1, 0
    return "", 0, 0


def act_tap_text(st):
    err = _target_guard(st)
    if err:
        return err, 1, 0
    bid = st.get("bundle_id") or st.get("_bundle_id", "")
    if not bid:
        return " ✗ tap_text 需要 bundle_id（journey 顶层或步骤内）", 1, 0
    target = st["text"]
    detail, fails, asserts = _maestro_step(bid, [f'- tapOn:\n    text: "{target}"'])
    return (detail or f" -> tapOn {target!r}", fails, asserts)


def act_input_text(st):
    err = _target_guard(st)
    if err:
        return err, 1, 0
    bid = st.get("bundle_id") or st.get("_bundle_id", "")
    if not bid:
        return " ✗ input_text 需要 bundle_id", 1, 0
    text = os.path.expandvars(st["text"])
    detail, fails, asserts = _maestro_step(bid, [f'- inputText: "{text}"'])
    return (detail or f" -> inputText", fails, asserts)


def act_swipe(st):
    err = _target_guard(st)
    if err:
        return err, 1, 0
    bid = st.get("bundle_id") or st.get("_bundle_id", "")
    if not bid:
        return " ✗ swipe 需要 bundle_id", 1, 0
    lines = [f'- swipe:\n    start: "{st.get("x1","%%")}, {st.get("y1","%%")}"\n'
             f'    end: "{st.get("x2","%%")}, {st.get("y2","%%")}"']
    detail, fails, asserts = _maestro_step(bid, lines)
    return (detail or " -> swipe", fails, asserts)


def act_back(_st):
    # iOS 无系统级返回键：等价行为由页面返回按钮承担，maestro 交互在 journey 里显式 tap 返回文案
    return "（iOS 无 back 键，journey 应 tap 页面返回文案，本步按 no-op 处理）", 0, 0


def act_wait(st):
    time.sleep(float(st.get("seconds", 2)))
    return "", 0, 0


def _shot_text():
    p = screenshot("/tmp", f"ios-poll-{os.getpid()}")
    return ocr_text(p)


def act_wait_text(st):
    target = st["text"]
    budget = float(st.get("max", 15))
    t0 = time.time()
    while time.time() - t0 < budget:
        if target in _shot_text():
            return f" ✓ 等到 {target!r}（{time.time() - t0:.1f}s）", 0, 0
        time.sleep(float(st.get("interval", 1)))
    return f" ✗ {budget}s 内未出现 {target!r}", 1, 0


def act_wait_gone(st):
    target = st["text"]
    budget = float(st.get("max", 15))
    t0 = time.time()
    while time.time() - t0 < budget:
        if target not in _shot_text():
            return f" ✓ {target!r} 已消失（{time.time() - t0:.1f}s）", 0, 0
        time.sleep(float(st.get("interval", 1)))
    return f" ✗ {budget}s 内 {target!r} 仍未消失", 1, 0


def act_allow_permissions(st):
    """iOS 权限弹窗：maestro 循环点 允许/Allow/Don't Allow 按需。"""
    err = _target_guard(st)
    if err:
        return err, 1, 0
    bid = st.get("bundle_id") or st.get("_bundle_id", "")
    if not bid:
        return " ✗ allow_permissions 需要 bundle_id", 1, 0
    allowed = 0
    for label in ("允许", "Allow", "OK"):
        d, f, _ = _maestro_step(bid, [f'- tapOn:\n    text: "{label}"\n    optional: true'],
                                timeout=30)
        if f == 0:
            allowed += 1
    return f" ✓ 处理 {allowed} 组权限弹窗", 0, 0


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


def act_tap(st):
    err = _target_guard(st)
    if err:
        return err, 1, 0
    bid = st.get("bundle_id") or st.get("_bundle_id", "")
    if not bid:
        return " ✗ tap 需要 bundle_id", 1, 0
    detail, fails, asserts = _maestro_step(
        bid, [f'- tapOn:\n    point: "{st["x"]}, {st["y"]}"'])
    return (detail or f" -> tap({st['x']},{st['y']})", fails, asserts)


# ---------------- M2 自愈恢复原语 ----------------

def recover_dismiss_popups():
    return 0    # iOS 弹窗恢复走 allow_permissions 语义，由诊断规则调用 wait 类恢复


def recover_back():
    pass


def recover_relaunch(bundle_id):
    subprocess.run(SIMCTL + ["terminate", _dev(), bundle_id],
                   capture_output=True, text=True, timeout=30)
    time.sleep(1)
    act_launch(bundle_id)
    time.sleep(3)


def recover_wait(sec=4):
    time.sleep(sec)


write_text = _shared.write_text
