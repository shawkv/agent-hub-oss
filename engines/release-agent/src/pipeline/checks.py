"""release-check 判定条件（注册式，方案 §8 保留清单的引擎落点）。

每个 check = 纯函数 (state) -> (bool, 说明)；注册进 CHECKS 供节点与回放共用。
V1 以退出码 + 输出标记判定（诚实标注：标记解析在首次真实发版后按实际输出校准）。
"""
import json
import os
import re


def c_lines_confirmed(state):
    """客户线 confirmed 开关（真源 standards/branch-matrix.team.json；replay 用 fixture）。"""
    lines = (state.get("release") or {}).get("lines") or []
    if state.get("mode") == "replay":
        fx = (state.get("replay") or {}).get("lines_confirmed")
        if fx is not None:
            bad = [l for l in lines if not fx.get(l, False)]
            return (not bad, f"confirmed=false: {bad}" if bad else "replay fixture 全部 confirmed")
    try:
        import json as _j
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         os.pardir, os.pardir, os.pardir, os.pardir,
                         "standards", "branch-matrix.team.json")
        data = _j.load(open(p, encoding="utf-8"))
        # ShareApp 海外用户端：projects 内 client_lines 维度（字段名以真源为准，缺失视为未确认）
        confirmed_names = set()
        for proj in (data.get("projects") or {}).values():
            cl = proj.get("client_lines") if isinstance(proj, dict) else None
            if isinstance(cl, dict):
                for name, conf in cl.items():
                    if isinstance(conf, dict) and conf.get("confirmed"):
                        confirmed_names.add(name)
        bad = [l for l in lines if l not in confirmed_names]
        return (not bad, f"confirmed=false 或未登记: {bad}" if bad else f"{lines} 均 confirmed")
    except Exception as e:
        return (False, f"分支矩阵不可读（缺失=FAIL 禁止 SKIP）: {e}")


def c_phase_rc(state, key):
    pr = (state.get("phase_results") or {}).get(key) or {}
    rc = pr.get("rc")
    return (rc == 0, f"rc={rc}" if rc != 0 else "rc=0")


def c_first_upload_not_completed(state):
    """红线：首传永远 inProgress 灰度，禁 completed。
    判定：dry-run 模式直接通过；upload 模式检查回执标记。"""
    up = state.get("upload") or {}
    if up.get("mode") == "dry-run":
        return (True, "dry-run 模式，不涉及终态")
    receipt = str(up.get("receipt") or "") + str((state.get("phase_results") or {}).get("p4") or {})
    if re.search(r"completed", receipt, re.I) and not re.search(r"inProgress|in_progress", receipt, re.I):
        return (False, "首传出现 completed 且无 inProgress 标记（不可逆终态红线）")
    return (True, "首传灰度标记正常")


def c_notes_bilingual(state):
    notes = (state.get("upload") or {}).get("notes") or {}
    ok = bool(notes.get("mn-MN", "").strip()) and bool(notes.get("en-US", "").strip())
    return (ok, "双语文案齐备" if ok else "双语 notes 缺失（mn-MN / en-US）")


def c_force_approved(state):
    if not state.get("freshness_blocked"):
        return (True, "无新鲜度阻断")
    return (bool(state.get("force_approved")), "新鲜度阻断未经闸门③批准")


def c_upload_authorized(state):
    return (bool((state.get("approvals") or {}).get("gate2")), "闸门②未签发不得上传")


def c_artifacts_unique_sha256(state):
    """R4 防串包红线：产物非空，且多客户线产物 sha256 必须互异（防止同一包被错当两个客户线上传）。"""
    arts = state.get("artifacts") or []
    lines = (state.get("release") or {}).get("lines") or []
    if not arts:
        return (False, "产物清单为空（未检测到 .aab/.apk）")
    if len(lines) > 1 and len(arts) < len(lines):
        return (False, f"产物数量({len(arts)})少于发版客户线({len(lines)})")
    seen = {}
    dups = []
    for a in arts:
        h = str(a.get("sha256") or "").strip()
        name = os.path.basename(str(a.get("path") or "?"))
        if not h:
            return (False, f"产物 {name} 缺少 sha256 校验值")
        if h in seen:
            dups.append(f"{seen[h]} == {name} ({h[:12]})")
        else:
            seen[h] = name
    if dups:
        return (False, f"检测到相同 sha256 产物（疑似多客户线串包）: {', '.join(dups)}")
    return (True, f"{len(arts)} 个产物 sha256 互异")


def c_no_debug_backdoor(state):
    """防泄露红线：发版构建输出与产物元数据不得含 Debug E2E 测试后门标记。"""
    p3_out = str(((state.get("phase_results") or {}).get("p3") or {}).get("output_tail") or "")
    arts_raw = json.dumps(state.get("artifacts") or [], ensure_ascii=False)
    blob = p3_out + "\n" + arts_raw
    for marker in ("E2eDebugMockReceiver", "com.agenthub.debug.MOCK_STATE"):
        if marker in blob:
            return (False, f"发版构建/产物检出 Debug 测试后门标记: {marker}")
    return (True, "无 Debug 测试后门残留")


CHECKS = {
    "lines_confirmed": c_lines_confirmed,
    "p0_precheck": lambda s: c_phase_rc(s, "p0"),
    "p12_version": lambda s: c_phase_rc(s, "p12"),
    "p3_build": lambda s: c_phase_rc(s, "p3"),
    "force_approved": c_force_approved,
    "first_upload_not_completed": c_first_upload_not_completed,
    "notes_bilingual": c_notes_bilingual,
    "upload_authorized": c_upload_authorized,
    "artifacts_unique_sha256": c_artifacts_unique_sha256,
    "no_debug_backdoor": c_no_debug_backdoor,
}

# 各节点需通过的条件集（方案 §4 判定清单的引擎映射）
NODE_CHECKS = {
    "precheck": ["lines_confirmed", "p0_precheck", "force_approved"],
    "version": ["p12_version"],
    "build": ["p3_build", "no_debug_backdoor"],
    "artifact": ["artifacts_unique_sha256", "no_debug_backdoor"],
    "upload": ["upload_authorized", "notes_bilingual", "first_upload_not_completed"],
}


def run_checks(state, node):
    """执行某节点的条件集，返回 (ok, [(name, ok, 说明)])。"""
    results = []
    ok_all = True
    for name in NODE_CHECKS.get(node, []):
        ok, msg = CHECKS[name](state)
        results.append((name, ok, msg))
        ok_all = ok_all and ok
    return ok_all, results
