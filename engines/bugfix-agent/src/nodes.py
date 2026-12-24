"""M1+M2 节点函数 — 每个节点读 State → 调动作原语 → 返回 State 增量。
节点只返回增量（report 行 / fails / asserts / idx），合并由 reducer 完成。
M2 自愈：步骤失败且重试未耗尽 → 不前进不计数 → diagnose 恢复 → 重跑本步；
        重试耗尽 → 计一次失败并前进。放行判定永远是代码（verdict 由 finalize 算）。
"""
import subprocess
import time

from . import adb_actions as A
from . import device_backend
from . import safepath

MAX_RETRIES = 2          # 每步最多自愈重试 2 次（共 3 次尝试）


def _backend(state):
    """按 journey.platform 取动作后端（android=adb / ios=simctl+maestro）。"""
    return device_backend.for_journey(state["journey"])


def _step(state):
    """当前步骤 dict；iOS 时注入 bundle_id / udid 供 maestro 交互使用。"""
    st = dict(state["journey"]["steps"][state["idx"]])
    if state["journey"].get("platform") == "ios":
        st.setdefault("bundle_id", state["journey"].get("bundle_id", ""))
        st.setdefault("udid", state["journey"].get("udid", ""))
    return st


def preflight_node(state):
    devices = _backend(state).preflight()
    if not devices:
        plat = state["journey"].get("platform", "android")
        hint = ("未检测到已启动 iOS 模拟器（xcrun simctl list devices 无 Booted，"
                "先 simctl boot <udid>）" if plat == "ios" else
                "未检测到已连接 Android 设备（adb devices 为空）")
        return {
            "report": [f"FAIL: {hint}"],
            "fails": 1,
            "verdict": "FAIL",
        }
    return {
        "report": [f"设备: {len(devices)} 台", f"包名: {state.get('pkg', '')}", ""],
        "idx": 0,
    }


def dispatcher_node(state):
    """纯中转：路由逻辑全在条件边 route() 里，节点本身不改 State。"""
    return {}


def _exec_step(state, fn, *args):
    """执行一步；失败在重试预算内→挂起诊断，耗尽→计失败前进。附每步耗时。"""
    i = state["idx"] + 1  # 报告用 1-based 步骤号
    st = _step(state)
    act = st.get("action")
    attempt = state.get("retry_count", 0)
    line = f"步骤{i} [{act}]" + (f"⟲重试{attempt}" if attempt else "")
    t0 = time.time()
    failed_detail = None
    detail, fails, asserts = "", 0, 0
    try:
        detail, fails, asserts = fn(st, *args)
        line += detail
    except subprocess.CalledProcessError as e:
        failed_detail = f"执行失败: {(e.stderr or '').strip()[:200]}"
    except subprocess.TimeoutExpired:
        failed_detail = "执行超时（设备无响应 60s，记失败不挂死）"

    if (failed_detail or fails) and attempt < MAX_RETRIES:
        # 自愈路径：不计失败不前进，交 diagnose 恢复后重跑（异常路径的 detail 尚未入行）
        if failed_detail:
            line += f" ✗ {failed_detail}"
        line += f"（{time.time() - t0:.1f}s）→ 自愈重试 {attempt + 1}/{MAX_RETRIES}"
        print(line, flush=True)
        return {"idx": state["idx"], "retry_pending": True, "retry_count": attempt + 1,
                "last_failure": {"step_idx": state["idx"], "action": act,
                                 "detail": failed_detail or detail}}

    if failed_detail:
        line += f" ✗ {failed_detail}"
        fails, asserts = 1, 0
    if (failed_detail or fails) and attempt >= MAX_RETRIES:
        line += f"（重试耗尽，计失败）"
    line += f"（{time.time() - t0:.1f}s）"
    from .pipeline.heroes import banner as _hb
    print(f"{_hb('verify')} {line}", flush=True)   # 神行太保戴宗执鞭跑步骤
    return {"idx": state["idx"] + 1, "fails": fails, "asserts": asserts,
            "report": [line], "retry_count": 0, "retry_pending": False}


def launch_node(state):
    st = _step(state)
    i = state["idx"] + 1
    attempt = state.get("retry_count", 0)
    line = f"步骤{i} [launch]" + (f"⟲重试{attempt}" if attempt else "")
    B = _backend(state)
    pkg = state.get("pkg") or st.get("bundle_id") or st.get("package")
    try:
        B.act_launch(pkg)
        return {"idx": state["idx"] + 1, "report": [line], "retry_count": 0}
    except subprocess.CalledProcessError as e:
        if attempt < MAX_RETRIES:
            reason = f"执行失败: {(e.stderr or '').strip()[:200]}"
            print(f"{line} ✗ {reason} → 自愈重试 {attempt + 1}/{MAX_RETRIES}", flush=True)
            return {"idx": state["idx"], "retry_pending": True, "retry_count": attempt + 1,
                    "last_failure": {"step_idx": state["idx"], "action": "launch",
                                     "detail": reason}}
        return {"idx": state["idx"] + 1, "fails": 1, "retry_count": 0,
                "report": [f"{line} ✗ 执行失败（重试耗尽）"]}


def interact_node(state):
    """tap_text/input_text/tap/swipe/back/wait/wait_text/wait_gone 统一入口。"""
    st = _step(state)
    B = _backend(state)
    fn = {
        "tap_text": B.act_tap_text,
        "input_text": B.act_input_text,
        "tap": B.act_tap,
        "swipe": B.act_swipe,
        "back": B.act_back,
        "wait": B.act_wait,
        "wait_text": B.act_wait_text,
        "wait_gone": B.act_wait_gone,
    }[st["action"]]
    return _exec_step(state, fn)


def permission_node(state):
    return _exec_step(state, _backend(state).act_allow_permissions)


def shot_node(state):
    out_dir = safepath.safe_outdir(state["out_dir"], "out_dir")
    i = state["idx"]
    return _exec_step(state, _backend(state).act_screenshot, out_dir, i + 1)


def assert_node(state):
    out_dir = safepath.safe_outdir(state["out_dir"], "out_dir")
    i = state["idx"]
    return _exec_step(state, _backend(state).act_assert_ocr, out_dir, i + 1)


def write_report(out_dir, text):
    """报告唯一写出口：与 screenshot 同款「净化→join→open」模式（路径穿越修复）。"""
    A.write_text(safepath.safe_outdir(out_dir, "out_dir"), "report.md", text)


def _backend_evidence(state):
    """后端可选证据钩子（agentest 实现 collect_evidence，adb/ios 无此函数即跳过）。
    证据获取失败不推翻 verdict，但失败必须留痕（没有记录=没有发生）。"""
    ev = getattr(_backend(state), "collect_evidence", None)
    if not callable(ev):
        return None
    try:
        return ev(safepath.safe_outdir(state["out_dir"], "out_dir"))
    except Exception as e:                     # 证据链失败显性留痕，不静默吞掉
        return f"获取失败（{type(e).__name__}: {e}）"


# ---------------- M2 诊断自愈 ----------------
# 恢复策略白名单：规则引擎给默认值，GLM 只能从中选（建议不直接执行）
RECOVERY_RULES = {
    "assert_ocr": ("dismiss_wait", "断言失败多为弹窗遮挡或页面未就绪：点弹窗+等待后重采"),
    "tap_text": ("dismiss", "找不到文字多为弹窗遮挡：点掉弹窗后重试"),
    "wait_text": ("wait", "等待型失败：给页面更多时间"),
    "launch": ("relaunch", "启动失败：重新拉起应用"),
    "swipe": ("back", "滑动失败：回退一步再试"),
}
RECOVERY_WHITELIST = ("dismiss", "dismiss_wait", "wait", "back", "relaunch")


def diagnose_node(state):
    """失败诊断：规则引擎定恢复动作（确定性），GLM 可选提建议但必须在白名单内。
    本节点只做恢复动作并放行重跑——**不修改 verdict/不跳步**，放行判定仍在代码。"""
    B = _backend(state)
    lf = state.get("last_failure", {})
    act = lf.get("action", "")
    recovery, why = RECOVERY_RULES.get(act, ("wait", "未知动作失败：等待后重试"))

    glm_note = ""
    try:
        from .pipeline import llm  # 延迟导入：无 openai/无 key 时规则引擎独立可用
        if llm.available():
            raw = llm.suggest_recovery(act, lf.get("detail", ""), RECOVERY_WHITELIST)
            if raw in RECOVERY_WHITELIST and raw != recovery:
                glm_note = f"（GLM 建议 {raw}，白名单通过，采纳）"
                recovery = raw
    except Exception:
        pass  # GLM 不可用/建议非法：规则引擎兜底，失败要显性但不阻塞自愈

    if recovery == "dismiss":
        n = B.recover_dismiss_popups()
        note = f"点了 {n} 个弹窗"
    elif recovery == "dismiss_wait":
        n = B.recover_dismiss_popups()
        B.recover_wait(4)
        note = f"点了 {n} 个弹窗 + 等待 4s"
    elif recovery == "back":
        B.recover_back()
        note = "back 一步"
    elif recovery == "relaunch":
        B.recover_relaunch(state.get("pkg", "") or state["journey"].get("bundle_id", ""))
        note = "重新拉起应用"
    else:
        B.recover_wait(4)
        note = "等待 4s"

    line = f"  ↻ 诊断[{act}]: {why} → 恢复={recovery}（{note}）{glm_note}"
    from .pipeline.heroes import banner as _hb
    print(f"{_hb('diagnose')} 「妙手回春」{line}", flush=True)   # 神医安道全接手
    return {"retry_pending": False, "report": [line]}


def finalize_node(state):
    journey = state["journey"]
    steps = journey.get("steps", [])
    # fails/asserts 是 add-reducer 累加值；preflight 失败时 asserts=0 → FAIL
    asserts = state.get("asserts", 0)
    fails = state.get("fails", 0)
    verdict = state.get("verdict") or ("PASS" if (fails == 0 and asserts > 0) else "FAIL")
    report = [f"# 设备验证报告 — {journey.get('name', 'unnamed')}（LangGraph M1）", ""]
    report += state.get("report", [])
    ev_line = _backend_evidence(state)
    report += ["", f"断言: {asserts} 个, 失败: {fails}", f"结论: {verdict}",
               f"验证后端: {device_backend.last_backend()}"]
    if ev_line:
        report += [f"后端证据: {ev_line}"]
    report += ["", "截图目录: " + state["out_dir"],
               "用途: 报告与截图存入证据账本，可作 gate-check 条件6 / V6 维度5 证据。"]
    text = "\n".join(report)
    write_report(state["out_dir"], text)   # 唯一写出口：净化在 write_report/write_text 内完成
    print(text)
    return {"verdict": verdict, "report": report[:1] + [f"（完整报告 {len(report)-1} 行见 report.md）"]}
