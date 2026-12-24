"""release-agent 图节点（V1 = R0-R7，UB/Eco 周版本）。

模式照抄 story-agent：节点返回 State 增量；replay 用 fixture 事实替换脚本副作用，
确定性判定（checks 注册表）永远真实执行；闸门 interrupt 不可跳过。
"""
import json
import os

from langgraph.types import interrupt

from . import tools
from . import checks

PHASE_RESULT_KEYS = {"0": "p0", "12": "p12", "3": "p3", "4": "p4"}


def _ledger(state, stage, lines):
    tools.ledger_write(state["ledger_path"], stage, lines)
    return {"ledger_entries": [f"[{stage}] {l}" for l in lines]}


def _abort(state, stage, msg):
    return {"outcome": "ABORTED", "stage": stage, "errors": [msg],
            **_ledger(state, stage, [f"- ❌ {msg}"])}


def _run_phase(state, key, p_from, p_to, extra=()):
    """执行脚本阶段（live）或取 fixture 事实（replay）。"""
    if state.get("mode") == "replay":
        return (state["replay"].get("phase_results") or {}).get(key) or {"rc": 0, "output_tail": ""}
    return tools.run_release_phase(p_from, p_to, extra)


def intake_node(state):
    """R0 发版分诊 + 闸门① 发版权限总闸。"""
    stage = "R0 发版分诊"
    if state.get("mode") == "replay":
        release = dict(state["replay"].get("release", {}))
    else:
        release = {"app": state.get("app", "shareapp-intl"),
                   "lines": state.get("lines") or [],
                   "type": state.get("type", "weekly")}
    lines = [f"- 发版单: app={release.get('app')} lines={release.get('lines')} type={release.get('type')}"]
    release_note = release.get("note", "")
    ans = interrupt({
        "gate": 1, "code": "gate1_release_authority",
        "question": f"发版权限总闸：{release.get('app')} 客户线 {release.get('lines')} "
                    f"类型 {release.get('type')}。批准后进入前置校验与版本顺延（含 MR 合入主线）。"
                    + (f" 备注：{release_note}" if release_note else ""),
        "expect": {"approved": True, "lines": ["ub", "eco"], "note": "发版范围说明"}})
    if not ans.get("approved"):
        return _abort(state, "闸门①", f"用户未授权本次发版: {ans.get('note', '')}")
    if ans.get("lines"):
        release["lines"] = ans["lines"]
    lines.append(f"- 闸门① 已签发: {ans.get('note', '')}")
    return {"release": release, "approvals": {**state.get("approvals", {}), "gate1": True},
            "stage": "R0", **_ledger(state, stage, lines)}


def precheck_node(state):
    """R1 前置校验 ← 脚本 P0（双仓 fetch + MR 新鲜度）；新鲜度阻断 → 闸门③。"""
    stage = "R1 前置校验"
    res = _run_phase(state, "p0", 0, 0)
    pr = dict(state.get("phase_results") or {}, p0=res)
    blocked = res.get("rc") != 0 and "freshness" in str(res.get("output_tail", "")).lower() \
        or (res.get("rc") != 0 and "新鲜" in str(res.get("output_tail", "")))
    if res.get("rc") != 0 and not blocked:
        return _abort(state, stage, f"P0 前置校验失败 rc={res.get('rc')}: {res.get('output_tail', '')[-300:]}")
    lines = [f"- P0 rc={res.get('rc')}"]
    out = {"phase_results": pr, "stage": "R1"}
    if blocked:
        lines.append("- ⚠️ MR 新鲜度阻断 → 闸门③ 紧急放行杆")
        ans = interrupt({"gate": 3, "code": "gate3_force_freshness",
                         "question": "MR 新鲜度阻断（两主线最近业务 merge 超 7 天）。等价 --force 跳过，"
                                     "属高危紧急放行，理由将入账本。",
                         "expect": {"approved": False, "reason": "为何本周必须发"}})
        if not ans.get("approved"):
            return _abort(state, "闸门③", f"新鲜度阻断未放行: {ans.get('reason', '')}")
        lines.append(f"- 闸门③ 紧急放行: {ans.get('reason', '')}")
        out.update({"freshness_blocked": True, "force_approved": True})
    out.update(_ledger(state, stage, lines))
    return out


def version_node(state):
    """R2 版本管理 ← 脚本 P1-P2（查线上占用 → 顺延 → MR 合入）。"""
    stage = "R2 版本管理"
    res = _run_phase(state, "p12", 1, 2)
    pr = dict(state.get("phase_results") or {}, p12=res)
    if res.get("rc") != 0:
        return _abort(state, stage, f"版本顺延失败 rc={res.get('rc')}: {res.get('output_tail', '')[-300:]}")
    lines = ["- 线上 versionCode 占用已查，顺延 + MR 已合入（细节见脚本输出留存）",
             f"- 输出留存: {(state.get('ledger_path'))}"]
    out = {"phase_results": pr, "stage": "R2"}
    rd = os.path.dirname(state["ledger_path"])
    with open(os.path.join(rd, "p12-output.log"), "w", encoding="utf-8") as f:
        f.write(res.get("output_tail", ""))
    lines[-1] = f"- 输出留存: {os.path.join(rd, 'p12-output.log')}"
    out.update(_ledger(state, stage, lines))
    return out


def build_node(state):
    """R3 构建验证 ← 脚本 P3（构建 + 四维校验 + 图标基线还原）。"""
    stage = "R3 构建验证"
    res = _run_phase(state, "p3", 3, 3)
    pr = dict(state.get("phase_results") or {}, p3=res)
    if res.get("rc") != 0:
        return _abort(state, stage, f"构建/四维校验失败 rc={res.get('rc')}: {res.get('output_tail', '')[-300:]}")
    rd = os.path.dirname(state["ledger_path"])
    log = os.path.join(rd, "p3-build.log")
    with open(log, "w", encoding="utf-8") as f:
        f.write(res.get("output_tail", ""))
    lines = ["- 构建 + 四维校验通过（签名/16K 对齐/图标像素/launcher 互异——脚本内机械校验）",
             f"- 构建日志: {log}"]
    return {"phase_results": pr, "stage": "R3", **_ledger(state, stage, lines)}


def artifact_node(state):
    """R4 产物闸门：产物清点 + sha256 防串。"""
    stage = "R4 产物闸门"
    rd = os.path.dirname(state["ledger_path"])
    arts = []
    if state.get("mode") == "replay":
        arts = list((state["replay"] or {}).get("artifacts", []))
    else:
        # V1：产物目录由脚本落盘（archive 结构），按 run 目录邻近产物盘点；首单后校准路径
        for name in sorted(os.listdir(rd)) if os.path.isdir(rd) else []:
            p = os.path.join(rd, name)
            if name.endswith((".aab", ".apk")) and os.path.isfile(p):
                arts.append({"path": p, "sha256": tools.sha256_file(p),
                             "size": os.path.getsize(p)})
    ok, results = checks.run_checks({**state, "artifacts": arts}, "build")
    if not ok:
        return _abort(state, stage, f"构建判定未过: {results}")
    ok_art, art_results = checks.run_checks({**state, "artifacts": arts}, "artifact")
    if not ok_art:
        return _abort(state, stage, f"产物闸门防串/防泄露校验未过: {art_results}")
    lines = [f"- 产物 {len(arts)} 个（sha256 已登记）"] + \
            [f"  - {os.path.basename(a['path'])} {a.get('sha256', '')[:12]}…" for a in arts]
    prd = os.path.join(rd, "artifacts.json")
    with open(prd, "w", encoding="utf-8") as f:
        json.dump(arts, f, ensure_ascii=False, indent=2)
    lines.append(f"- 产物清单: {prd}")
    return {"artifacts": arts, "stage": "R4", **_ledger(state, stage, lines)}


def gate2_node(state):
    """闸门② 上传放行：production 语义 / 灰度比例 / 双语 notes / dry-run 语义确认。"""
    ans = interrupt({
        "gate": 2, "code": "gate2_upload_authority",
        "question": "上传放行闸（唯一对外不可逆操作挂起点）：请提供蒙英双语 notes，"
                    "并确认上传模式。mode=upload 为真实上传（Play 首传 inProgress@0.9 灰度）；"
                    "mode=dry-run 仅演练不触网终态。",
        "expect": {"approved": True, "mode": "upload", "note": "",
                   "notes": {"mn-MN": "蒙文文案", "en-US": "英文文案"}}})
    if not ans.get("approved"):
        return _abort(state, "闸门②", f"用户未放行上传: {ans.get('note', '')}")
    notes = ans.get("notes") or {}
    lines = [f"- 闸门② 已签发 mode={ans.get('mode', 'upload')}，双语文案已审定"]
    return {"upload": {"mode": ans.get("mode", "upload"), "notes": notes,
                       "note": ans.get("note", "")},
            "approvals": {**state.get("approvals", {}), "gate2": True},
            **_ledger(state, "闸门② 上传放行", lines)}


def upload_node(state):
    """R5 上传 ← 脚本 P4（Play 直传，首传灰度）；守卫在 checks。"""
    stage = "R5 上传"
    up = state.get("upload") or {}
    ok, results = checks.run_checks(state, "upload")
    if not ok:
        bad = [f"{n}:{m}" for n, o, m in results if not o]
        return _abort(state, stage, f"上传守卫拦截: {bad}")
    if up.get("mode") == "dry-run":
        res = _run_phase(state, "p4", 4, 4, ("--dry-run-upload",))
    else:
        rd = os.path.dirname(state["ledger_path"])
        notes_path = os.path.join(rd, "notes.json")
        with open(notes_path, "w", encoding="utf-8") as f:
            json.dump(up.get("notes") or {}, f, ensure_ascii=False)
        extra = ["--notes-json", notes_path]
        if state.get("force_approved"):
            extra.append("--force")
        res = _run_phase(state, "p4", 4, 4, tuple(extra))
    pr = dict(state.get("phase_results") or {}, p4=res)
    if res.get("rc") != 0:
        return _abort(state, stage, f"上传失败 rc={res.get('rc')}: {res.get('output_tail', '')[-300:]}")
    lines = [f"- P4 上传完成 mode={up.get('mode')} rc=0",
             "- 首传灰度守卫已过（inProgress 标记核验）"]
    return {"phase_results": pr, "stage": "R5", **_ledger(state, stage, lines)}


def verify_node(state):
    """R6 上传复核：tracks 终态与灰度标记核验（判定来自 checks 注册表）。"""
    stage = "R6 上传复核"
    ok, results = checks.run_checks(state, "upload")
    lines = [f"- {'✓' if o else '✗'} {n}: {m}" for n, o, m in results]
    if not ok:
        return _abort(state, stage, f"上传复核未过: {lines}")
    lines.insert(0, "- 终态与灰度标记核验通过")
    return {"stage": "R6", **_ledger(state, stage, lines)}


def report_node(state):
    """R7 报告登记：账本完整 + 度量。"""
    outcome = state.get("outcome") or "DONE"
    lines = [f"- 最终状态: {outcome}", f"- 阶段: {state.get('stage', '')}"]
    report = [f"release-agent {outcome} — {(state.get('release') or {}).get('app', '')} "
              f"{(state.get('release') or {}).get('lines', [])}"]
    report += [f"  账本: {state['ledger_path']}"]
    return {"outcome": outcome, "report": report, "stage": "R7",
            **_ledger(state, "最终结论", lines)}
