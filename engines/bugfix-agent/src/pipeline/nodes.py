"""P0-P9 节点 + 3 个人工闸门 interrupt。

铁律映射（ai-automation-pipeline.md / bugfix-pipeline skill）：
  闸门① B类方向确认   → gate1_node interrupt
  闸门② 写操作一键授权 → gate2_node interrupt（execute_node 只在其 approved 后可达）
  闸门③ TAPD 回填确认 → gate3_node interrupt
replay 模式下，带副作用/网络的工具调用用既录事实替换；判定逻辑始终真实执行。
账本：每节点结束即落 stages.md（没有记录=没有发生；ledger_write 同 stage 幂等）。
"""
import json
import os
import subprocess

from langgraph.types import interrupt

from .. import device_backend as verifier_device
from .. import graph as verifier_graph
from . import heroes as HS
from . import llm, tools

VERIFY_STATUS_CAP = {          # V6 封顶的代码子集（完整表以 canonical V6 Skill 为准）
    "UNVERIFIED": 84,
    "PARTIALLY_VERIFIED": 94,
    "INTERMITTENTLY_VERIFIED": 94,
    "REJECTED": 84,
}


def _replay(state):
    return state.get("mode") == "replay"


def _fx(state):
    return state.get("replay", {})


_STAGE_HERO = {
    "P0": ("supervisor", "升帐点卯：读单识途，锁定山寨（项目与仓库）"),
    "P1": ("supervisor", "立旗定规：分流线上/迭代，勘验分支名号"),
    "P2": ("investigate", "摇羽扇推演根因四态，证据不闭环不动兵"),
    "P3": ("investigate", "运筹帷幄，定 A/B 之级"),
    "闸门①": ("supervisor", "聚义堂前，恭候头领示下（B 类方向确认）"),
    "P4": ("fix_tiger", None),      # 五虎将点将上阵
    "P5": ("verify", "绑上神行甲马，驱设备跑旅程、截图取证"),
    "P6 五维评分": ("score", "拨响铁算盘：五维算分，封顶不贷"),
    "P9 lesson 沉淀": ("lesson", "入云观道：勘验锦囊（lesson）是否落规则"),
    "NO-GO 处置": ("gate", "铁面回禀：关防未过，候补证重勘"),
    "闸门②": ("supervisor", "忠义堂上请令：写操作一键授权（杨志候命押送）"),
    "P8": ("execute", "押送生辰纲：commit→push→MR→合test→Jenkins，一路护到山寨"),
    "闸门③": ("submit", "研墨执笔：提测文书已成，候回填确认"),
    "P9 提测回填": ("submit", "圣手文书回填 TAPD"),
    "最终结论": ("supervisor", "聚义终局，宣判收兵"),
}


def _ledger(state, stage, lines):
    """落账 + 好汉开台（梁山聚义人设：执行过程看得见谁在干嘛）。"""
    head = stage.split("（")[0].strip()
    key = None
    for prefix in _STAGE_HERO:
        if head.startswith(prefix):
            key = _STAGE_HERO[prefix]
            break
    extra = {}
    if key:
        role, doing = key
        if role == "fix_tiger":
            tiger = (state.get("hero") or {}).get("fix")
            if not tiger:
                tiger = HS.first_tiger()
                extra["hero"] = {**(state.get("hero") or {}), "fix": tiger}
                HS.set_tiger(tiger)
                lines = [HS.announce(
                    "fix",
                    f"点将上阵！{tiger['name']}正在披挂——使「{tiger['skill']}」，{tiger['style']}",
                    tiger=tiger)] + list(lines)
            else:
                lines = [f"{HS.banner('fix', tiger)} 续战（本单已点将）"] + list(lines)
        else:
            lines = [HS.announce(role, doing)] + list(lines)
    tools.ledger_write(state["ledger_path"], stage, lines)
    return {"stage": stage, **extra}


# ---------------- P0 读单与项目识别 ----------------

def intake_node(state):
    if _replay(state):
        fx = _fx(state)
        upd = _ledger(state, "P0 读单与项目识别（replay）", [
            f"- 工单: TAPD {fx['ticket']['id']}（短ID {fx['ticket']['short_id']}）{fx['ticket']['title']}",
            f"- 项目: {fx['project']['name']} @ {fx['project']['repo_path']}（既录事实，识别歧义已由当时人工解决）",
        ])
        return {"ticket": fx["ticket"], "project": fx["project"], **upd}

    # live：拉单（tapd-api.sh），项目识别优先级=用户指定>平台字段+标题>停下问，禁止猜
    raw = tools.tapd_bug(state["ticket"]["id"], state.get("ws", "10000000"))
    ans = interrupt({
        "gate": 0, "code": "intake_confirm",
        "question": "TAPD 单已拉取，请确认项目归属与工单要点",
        "raw": raw[-2000:],
        "expect": {"ticket": {"id": "...", "short_id": "...", "title": "...", "platform": "..."},
                   "project": {"name": "app-repo-cn|app-repo-overseas|share-app|...",
                               "repo_path": "/path/to/repo"}},
    })
    # 人工补充材料（工作台「补充信息通道」注入；无则空字符串，向后兼容）
    material = (ans.get("material") or "").strip()
    return {"ticket": ans["ticket"], "project": ans["project"],
            "investigate_material": material,
            **_ledger(state, "P0 读单与项目识别", [
                f"- 工单: TAPD {ans['ticket']['id']} {ans['ticket']['title']}",
                f"- 项目: {ans['project']['name']} @ {ans['project']['repo_path']}",
                *([f"- 人工补充材料（{len(material)} 字）"] if material else [])])}


# ---------------- P1 分流与建分支 ----------------

def triage_node(state):
    if _replay(state):
        fx = _fx(state)
        br = fx["branch"]
        ok, why = tools.branch_is_compliant(br["name"], fx["bug_type"])
        upd = _ledger(state, "P1 分流与建分支（replay）", [
            f"- bug_type: {fx['bug_type']}",
            f"- 分支: {br['name']} → 合规校验 {'PASS' if ok else 'FAIL: ' + why}",
        ])
        return {"bug_type": fx["bug_type"],
                "branch": {"name": br["name"], "compliant": ok, "created": True}, **upd}

    # live：无法确认是否上线禁止猜
    ans = interrupt({
        "gate": 0, "code": "bug_type_confirm",
        "question": "请确认 bug 分类（发现版本=线上版本→online；当前迭代→iteration；无法确认时必须人工确认）",
        "expect": {"bug_type": "online|iteration"},
    })
    bt = ans["bug_type"]
    branch = {"name": "", "compliant": True, "created": False}
    if bt == "online":
        ans2 = interrupt({
            "gate": 0, "code": "branch_create",
            "question": "线上单需独立 bugfix 分支。请提供 android_branch_workflow.sh start 的执行结果分支名",
            "expect": {"branch": "android-bugfix-<短ID>/<英文描述>-<yyyyMMdd>"},
        })
        name = ans2["branch"]
        ok, why = tools.branch_is_compliant(name, bt)
        if not ok:
            return {"bug_type": bt,
                    "branch": {"name": name, "compliant": False, "created": True},
                    "outcome": "ABORTED",
                    "errors": [f"分支前缀不合规（{why}），push 前必须改名——2026-08-19 返工教训"],
                    **_ledger(state, "P1 分流与建分支", [f"- 分支 {name} 不合规: {why}，已阻断"])}
        branch = {"name": name, "compliant": True, "created": True}
    return {"bug_type": bt, "branch": branch,
            **_ledger(state, "P1 分流与建分支", [f"- bug_type: {bt}", f"- 分支: {branch['name'] or '(迭代单，原地修复)'}"])}


# ---------------- P2 排查与根因 ----------------

def investigate_node(state):
    if _replay(state):
        rc = _fx(state)["root_cause"]
        return {"root_cause": rc,
                **_ledger(state, "P2 排查与根因（replay）", [
                    f"- 根因状态: {rc['state']}", f"- {rc['summary']}"])}

    data = None
    llm_err = ""
    if llm.available():
        material = state["ticket"].get("title", "") + "\n" + state.get("investigate_material", "")
        try:
            data = llm.diagnose(material)      # 分析用模型：只产出四态候选与证据
        except Exception as e:                 # 429/余额不足/网络：降级 interrupt 而非 exit 1（1081705 run1 教训）
            llm_err = f"{type(e).__name__}: {str(e)[:150]}"
    state_extra = state.get("investigate_material") or ""
    if data is not None:
        rc = {"state": data["root_cause_state"], "summary": data["summary"],
              "evidence_note": data["evidence_note"], "missing": data.get("missing", "")}
    else:
        ans = interrupt({
            "gate": 0, "code": "root_cause_input",
            "question": ("GLM 不可用（" + (f"调用失败 {llm_err}" if llm_err else "GLM_API_KEY 未配置")
                         + "）：请提供根因结论（四态之一 + 证据）"),
            "expect": {"root_cause": {"state": "ROOT_CAUSE_CONFIRMED|PARTIALLY_CONFIRMED|SUSPECTED|UNKNOWN",
                                       "summary": "...", "evidence_note": "..."}}})
        rc = ans["root_cause"]
        if (ans.get("material") or "").strip():
            # 人工给的原始材料并入调查材料，后续节点/复盘可见
            state_extra = (state.get("investigate_material") or "") + "\n" + ans["material"].strip()
        else:
            state_extra = state.get("investigate_material") or ""
    if rc.get("state") not in ("ROOT_CAUSE_CONFIRMED", "PARTIALLY_CONFIRMED", "SUSPECTED", "UNKNOWN"):
        return {"errors": [f"根因状态非法: {rc.get('state')}"], "outcome": "ABORTED"}
    return {"root_cause": rc,
            "investigate_material": state_extra,     # 人工补充材料透传给后续节点/复盘
            **_ledger(state, "P2 排查与根因", [f"- 根因状态: {rc['state']}", f"- {rc['summary']}",
                                                f"- 证据: {rc.get('evidence_note', '')}"])}


# ---------------- P3 定级 → 闸门① ----------------

def classify_node(state):
    if _replay(state):
        fx = _fx(state)
        return {"ab_class": fx["ab_class"], "gate1_reason": fx.get("gate1_reason", ""),
                **_ledger(state, "P3 定级（replay）", [f"- {fx['ab_class']} 类: {fx.get('gate1_reason', '')}"])}
    ans = interrupt({
        "gate": 0, "code": "ab_class",
        "question": "请按 V6 3.5 定级（根因确认+方向唯一+无产品歧义→A；否则 B）",
        "expect": {"ab_class": "A|B", "gate1_reason": "B 类需确认的方向说明"}})
    return {"ab_class": ans["ab_class"], "gate1_reason": ans.get("gate1_reason", ""),
            **_ledger(state, "P3 定级", [f"- {ans['ab_class']} 类: {ans.get('gate1_reason', '')}"])}


def gate1_node(state):
    """闸门①：B 类修复方向确认（A 类不经过本节点）。"""
    ans = interrupt({
        "gate": 1, "code": "gate1_direction",
        "question": f"B 类修复方向待确认：{state.get('gate1_reason', '')}",
        "expect": {"approved": True, "note": "方向说明/边界确认结论"}})
    if not ans.get("approved"):
        return {"outcome": "ABORTED",
                **_ledger(state, "闸门①", ["- 用户否决方向，运行终止"])}
    return {"approvals": {**state.get("approvals", {}), "gate1": True},
            **_ledger(state, "闸门①", [f"- 方向已确认: {ans.get('note', '')}"])}


# ---------------- P4 修复与 Diff 审计 ----------------

def fixaudit_node(state):
    ov = state.get("rework_overrides", {})
    if "project" in ov:                          # 1081705 run2 教训：repo_path 烧死时补证注入修复，免整轮重建
        prj = ov["project"]
        return {"project": prj,
                **_ledger(state, "P4 修复与Diff审计（项目路径补证注入）",
                          [f"- 项目: {prj.get('name', '')} @ {prj.get('repo_path', '')}"])}
    if "diff_audit" in ov:                       # M3：NO-GO 补证材料直接入 State，跳过重新问答
        da = ov["diff_audit"]
        return {"diff_audit": da,
                **_ledger(state, "P4 修复与Diff审计（NO-GO补证注入）", [
                    f"- 文件: {', '.join(da.get('files', []))}", f"- {da.get('summary', '')}"])}
    if _replay(state):
        da = _fx(state)["diff_audit"]
        return {"diff_audit": da,
                **_ledger(state, "P4 修复与Diff审计（replay）", [
                    f"- 文件: {', '.join(da['files'])}", f"- {da['summary']}"])}
    ans = interrupt({
        "gate": 0, "code": "diff_audit",
        "question": "请提供实际 Diff 审计块（计划改动 vs 实际改动、无关改动清理、行为守恒复查）",
        "expect": {"diff_audit": {"passed": True, "files": ["..."], "summary": "..."}}})
    return {"diff_audit": ans["diff_audit"],
            **_ledger(state, "P4 修复与Diff审计",
                      [f"- 文件: {', '.join(ans['diff_audit'].get('files', []))}",
                       f"- {ans['diff_audit'].get('summary', '')}"])}


# ---------------- P5 验证（verifier 子图） ----------------

_V_MODES = ("V1", "V2", "V3", "V4")


def _vtriage_node(state):
    """V6.2 §6.0 验证策略分诊：Plan 落定后、执行验证前确定唯一主策略。
    V1 代码级定案（§6.7 四条件）→ 免设备复验；V2 Mock 等价（含 §6.8 数据契约核验）；
    V3 用户真机接力（无法等价模拟场景，早问早确认）；V4 模拟器/设备旅程。"""
    vs = state.get("verify_strategy") or {}
    if vs.get("mode") in _V_MODES:
        return state                      # resume 携带 / NO-GO 补证注入，不重复问
    ans = interrupt({
        "gate": 0, "code": "verify_strategy",
        "question": "V6.2 验证策略分诊：选主验证策略。"
                    "V1=代码级定案(根因闭环+修复可穷举+守恒矩阵收敛+编译通过,免模拟器)；"
                    "V2=Mock等价(xa-api-replay/Mock/单测,须附数据契约核验)；"
                    "V3=用户真机接力(蓝牙/开车/挪车等真人场景,修复后交用户验证)；"
                    "V4=模拟器旅程(Maestro/adb)",
        "expect": {"verify_strategy": {
            "mode": "V1|V2|V3|V4",
            "reason": "选型理由",
            "contract": {"fields": ["依赖的接口字段"], "evidence": "复放响应/模型解析代码路径"},
            "relay_steps": ["仅 V3 必填: 真人最小步骤"]}}})
    v = (ans.get("verify_strategy") or {})
    mode = v.get("mode", "V4")
    if mode not in _V_MODES:
        mode = "V4"
    return {"verify_strategy": {**v, "mode": mode}}


def _apply_v_mode(state):
    """按分诊模式产出 verify 结果分支：
    返回 None 表示落回默认路径（journey / 人工申报）。"""
    vs = state.get("verify_strategy") or {}
    mode = vs.get("mode")
    if mode == "V1":
        st = {"status": "VERIFIED", "exempt": True,
              "exempt_basis": "§6.7 四条件豁免（代码推演+单测+编译）"}
        return {"verify": {**state.get("verify", {}), **st},
                **_ledger(state, "P5 验证（V1 代码级定案）",
                          [f"- {vs.get('reason', '')}", "- 免除模拟器复验，标注豁免依据"])}
    if mode == "V3":
        steps = vs.get("relay_steps") or []
        summary = f"用户真机接力：{' → '.join(steps) if steps else vs.get('reason', '')}"
        return {"verify": {**state.get("verify", {}), "manual": True, "relay": True,
                           "status": "UNVERIFIED", "summary": summary,
                           "wait_user": "STATUS: WAITING USER VERIFY——反馈通过则升 VERIFIED（来源=用户真机）；未通过回 P2 重排根因"},
                **_ledger(state, "P5 验证（V3 用户接力挂起）",
                          [f"- 最小步骤: {steps}", "- 已交付修复，等待用户真机反馈"])}
    return None                            # V2/V4 走 journey 或人工申报


def _auto_e2e_journey(state):
    """e2e 优先：没有显式 journey 时，按本次改动文件在资产池里选资产。

    选不到（无匹配资产 / 资产池不可用 / E2E_DISABLE=1）返回 None，调用方回落到
    原有的 adb journey 或人工申报通道——「优先 e2e」不能让没建资产的单子卡死。
    """
    if os.environ.get("E2E_DISABLE") == "1":
        return None
    files = [str(f) for f in ((state.get("diff_audit") or {}).get("files") or [])]
    if not files:
        return None
    from .. import e2e_assets
    try:
        chosen = e2e_assets.select(files=files)
    except Exception:                      # noqa: BLE001 - 资产池异常不阻断主流程
        return None
    if not chosen:
        return None
    return {"backend": "e2e-pool", "files": files,
            "assets": [a.get("id") for a in chosen], "auto": True}


def verify_node(state):
    # --- V6.2 分诊前置（replay 直通既录事实，不分诊） ---
    if not _replay(state):
        ov = state.get("rework_overrides", {})
        if "verify" in ov and (ov["verify"] or {}).get("status"):
            # NO-GO 补证或 V3 用户接力反馈（真机结果）直接定案，跳过分诊重放
            vv = ov["verify"]
            return {"verify": {**state.get("verify", {}), **vv},
                    **_ledger(state, "P5 验证（NO-GO补证注入）",
                              [f"- 验证状态: {vv.get('status')}",
                               f"- {vv.get('summary', '')}"])}
        if not (state.get("verify_strategy") or {}).get("mode"):
            upd = _vtriage_node(state)      # 首轮在此 interrupt；resume 时此处拿到答案
            return verify_node({**state, **(upd or {})})   # 同一执行内按新策略立即续跑
        tri = _apply_v_mode(state)
        if tri is not None:                 # V1 定案 / V3 接力挂起
            return tri                      # V2/V4 落回 journey / 人工申报默认路径
    v = state.get("verify", {})
    if _replay(state):
        fx = _fx(state)["verify"]
        return {"verify": {**v, **fx},
                **_ledger(state, "P5 验证（replay）", [
                    f"- 验证状态: {fx['status']}", f"- {fx['summary']}"])}
    journey = v.get("journey")
    if not journey:
        auto = _auto_e2e_journey(state)      # 自测验证 e2e 优先：按改动文件自动选资产
        if auto:
            v = {**v, "journey": auto}
            journey = auto
    if not journey:
        # v0.1.1：无 journey ≠ 未验证——人工真机验证是 V6 最强证据，提供申报通道。
        # 如实申报即按申报状态计（虚报会在 10% 抽样审计暴露）；无法验证才 UNVERIFIED 接受封顶。
        ans = interrupt({
            "gate": 0, "code": "verify_evidence",
            "question": "无 journey 可跑。人工验证请如实申报（真机/租户/账号/双场景回归等"
                        "证据写进 summary，截图等物证路径列 evidence_paths）；"
                        "未验证则填 UNVERIFIED（评分将封顶）",
            "expect": {"verify": {"status": "VERIFIED|PARTIALLY_VERIFIED|UNVERIFIED",
                                  "summary": "验证方式与证据",
                                  "evidence_paths": ["路径1", "路径2"]}}})
        vv = ans.get("verify") or {}
        status = vv.get("status", "UNVERIFIED")
        if status not in ("VERIFIED", "PARTIALLY_VERIFIED", "INTERMITTENTLY_VERIFIED",
                          "UNVERIFIED", "REJECTED"):
            status = "UNVERIFIED"
        return {"verify": {**v, **vv, "status": status, "manual": True},
                **_ledger(state, "P5 验证（人工申报）", [
                    f"- 验证状态: {status}（manual）",
                    f"- {vv.get('summary', '')}",
                    f"- 物证: {vv.get('evidence_paths', [])}"])}
    if isinstance(journey, dict) and str(journey.get("backend", "")).lower() == "e2e":
        # e2e 是"整条旅程"执行器（一份 .e2e.ts = 一条 journey），不进 verifier 步进子图。
        # 判定仍由代码完成：PASS/FAIL 来自 report.json 与退出码，不交给模型。
        from .. import e2e_actions
        try:
            jr = e2e_actions.run_journey(
                journey, v.get("out_dir", "/tmp/bugfix-agent-verify"))
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            err = f"{type(exc).__name__}: {str(exc)[:300]}"
            return {"verify": {**v, "status": "UNVERIFIED",
                               "journey_result": {
                                   "verdict": "FAIL", "asserts": 0, "fails": 1,
                                   "backend": "e2e",
                                   "out_dir": v.get("out_dir", ""),
                                   "error": err}},
                    **_ledger(state, "P5 验证（e2e 后端异常）", [
                        f"- 错误: {err}",
                        "- 验证状态: UNVERIFIED（显性失败，不静默跳过）"])}
        status = "VERIFIED" if jr.get("verdict") == "PASS" else "UNVERIFIED"
        return {"verify": {**v, "status": status, "journey_result": jr},
                **_ledger(state, "P5 验证（e2e 后端）", [
                    f"- journey 结论: {jr.get('verdict')}"
                    f"（断言 {jr.get('asserts', 0)} / 失败 {jr.get('fails', 0)}）",
                    f"- 验证后端: e2e（{jr.get('script', '')}）",
                    f"- 耗时: {jr.get('duration_s', '?')}s",
                    f"- 证据: {jr.get('out_dir', '')}",
                    f"- 验证状态: {status}"])}
    if isinstance(journey, dict) and str(journey.get("backend", "")).lower() == "e2e-pool":
        # 零回归批量回放：按行为守恒矩阵的落点文件选择资产池内相关旅程。
        # 无匹配资产 = EMPTY（无证据），不当作通过。
        from .. import e2e_assets
        out_dir = v.get("out_dir", "/tmp/bugfix-agent-verify")
        files = [str(f) for f in (journey.get("files") or [])]
        try:
            res = e2e_assets.replay(files, out_dir)
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            err = f"{type(exc).__name__}: {str(exc)[:300]}"
            return {"verify": {**v, "status": "UNVERIFIED",
                               "journey_result": {
                                   "verdict": "FAIL", "asserts": 0, "fails": 1,
                                   "backend": "e2e-pool", "out_dir": str(out_dir),
                                   "error": err}},
                    **_ledger(state, "P5 验证（e2e 资产池异常）", [
                        f"- 错误: {err}",
                        "- 验证状态: UNVERIFIED（显性失败，不静默跳过）"])}
        status = "VERIFIED" if res.get("verdict") == "PASS" else "UNVERIFIED"
        return {"verify": {**v, "status": status, "journey_result": {
                    **res, "backend": "e2e-pool", "out_dir": res.get("out_dir") or str(out_dir)}},
                **_ledger(state, "P5 验证（e2e 资产池回放）", [
                    "- 来源: 无显式 journey，按改动文件自动选资产（e2e 优先）"
                    if journey.get("auto") else "- 来源: journey 显式指定",
                    f"- 池结论: {res.get('verdict')}（{res.get('selected', 0)} 条资产，"
                    f"断言 {res.get('asserts', 0)} / 失败 {res.get('fails', 0)}）",
                    f"- 落点文件: {len(files)} 个",
                    f"- 证据: {res.get('out_dir') or ''}",
                    f"- 验证状态: {status}"])}
    app = verifier_graph.build_graph()
    result = app.invoke({"journey": journey if isinstance(journey, dict) else
                         __import__("json").load(open(journey)),
                         "idx": 0, "out_dir": v.get("out_dir", "/tmp/bugfix-agent-verify"),
                         "pkg": journey.get("package", "") if isinstance(journey, dict) else ""})
    verdict = result.get("verdict", "FAIL")
    status = "VERIFIED" if verdict == "PASS" else "UNVERIFIED"
    return {"verify": {**v, "status": status,
                       "journey_result": {"verdict": verdict,
                                          "fails": result.get("fails", 0),
                                          "asserts": result.get("asserts", 0),
                                          "out_dir": v.get("out_dir")}},
            **_ledger(state, "P5 验证（verifier 子图）", [
                f"- journey 结论: {verdict}（断言 {result.get('asserts', 0)} / 失败 {result.get('fails', 0)}）",
                f"- 验证后端: {verifier_device.last_backend()}",
                f"- 验证状态: {status}"])}


# ---------------- P6 评分 + 确定性门禁 ----------------

def score_node(state):
    ov = state.get("rework_overrides", {})
    if "score" in ov:                            # M3：NO-GO 补证注入的评分
        sc = ov["score"]
    elif _replay(state):
        sc = _fx(state)["score"]
    else:
        ans = interrupt({
            "gate": 0, "code": "score",
            "question": "请提供 V6 五维评分（未验证项不得留空）",
            "expect": {"score": {"total": 0, "breakdown": "逐维证据"}}})
        sc = ans["score"]
    total = int(sc["total"])
    rc_state = state["root_cause"].get("state", "UNKNOWN")
    vs = state["verify"].get("status", "UNVERIFIED")
    cap = VERIFY_STATUS_CAP.get(vs, 100)
    if rc_state != "ROOT_CAUSE_CONFIRMED":
        cap = min(cap, 69)
    capped = min(total, cap)
    flag = "" if capped == total else f"（触发封顶 {cap}，原始 {total}，禁止抬分）"
    return {"score": {**sc, "total": capped, "cap_applied": flag},
            **_ledger(state, "P6 五维评分", [f"- 总分 {capped}/100{flag}", f"- {sc.get('breakdown', '')}"])}


def gatecheck_node(state):
    """确定性判定：gate-check.sh v0.3 真实执行（replay 也不替换）。
    M4：验证后端（verifier/e2e/e2e-pool）journey PASS 的实证自动回填条件6回归证据（带来源，不虚填）。"""
    jr = state.get("verify", {}).get("journey_result") or {}
    ci = dict(state.get("ci", {"build_green": False, "regression_passed": False}))
    if jr.get("verdict") == "PASS" and not ci.get("regression_passed"):
        ci["regression_passed"] = True
        backend = str(jr.get("backend") or "verifier")
        if backend == "e2e-pool":
            ci["regression_source"] = (
                f"{backend} PASS（{jr.get('selected', 0)} 条资产 / "
                f"断言 {jr.get('asserts', 0)} / 失败 {jr.get('fails', 0)}；"
                f"{jr.get('out_dir', '')}）")
        else:
            ci["regression_source"] = f"{backend} PASS（{jr.get('out_dir', '')}）"
    gi = {
        "run_id": state["run_id"],
        "ticket": {"id": state["ticket"]["id"], "title": state["ticket"].get("title", "")},
        "root_cause": state["root_cause"].get("state", ""),
        "verify_status": state["verify"].get("status", ""),
        "score": state["score"]["total"],
        "diff_audit": {"passed": bool(state["diff_audit"].get("passed")),
                       "findings": state["diff_audit"].get("findings", [])},
        "review": state.get("review", {"conclusion": "PASS", "note": ""}),
        "ci": ci,
        "files_changed": state["diff_audit"].get("files", []),
        "precommit": state.get("precommit", {"blockers": 0}),
        "enforce_high_risk": state.get("enforce_high_risk", True),
        "trust_level": "TL0",
        "branch": {"name": state["branch"].get("name", ""),
                   "bug_type": state.get("bug_type", "")},
        "lesson": {"required": state["lesson"].get("required", False),
                   "passed": state["lesson"].get("passed", False),
                   "path": state["lesson"].get("path", "")},
        # v0.6.1 门禁新增键（1085183 实测：AI-KB 图为 v0.1 期组装，缺这些键会结构性 FAIL）
        "zero_regression": state.get("zero_regression", {}),
        "rag": {"queries": state.get("rag_queries", [])},
        "mr_audit": state.get("mr_audit", {}),
        "verify_strategy": (lambda vs: vs.get("mode") if isinstance(vs, dict) else vs)(
            state.get("verify_strategy")),
        # 条件18 V1 豁免契约：exempt_basis/exempt_approved 须为 gate-input 顶层标量
        # （strategy_contract.validate_input 只从顶层标量收集 values；1085406 实测：
        #   verify_strategy dict 压成 mode 字符串后子字段丢失 → 条件18 永久 FAIL）
        "exempt_basis": (lambda vs: vs.get("exempt_basis", "") if isinstance(vs, dict) else "")(
            state.get("verify_strategy")),
        "exempt_approved": (lambda vs: vs.get("exempt_approved", "") if isinstance(vs, dict) else "")(
            state.get("verify_strategy")),
        # 条件18 V3 契约：user_verify 为 gate-input 顶层标量（strategy_contract.py values 取顶层）
        "user_verify": (state.get("verify_strategy") or {}).get("user_verify", "")
        if isinstance(state.get("verify_strategy"), dict) else "",
        "entrypoints": state.get("entrypoints", []),
    }
    run_dir = os.path.dirname(state["ledger_path"])
    res = tools.gate_check(gi, run_dir)
    nogo = state.get("gate", {}).get("nogo_count", 0) + (0 if res["verdict"] == "GO" else 1)
    tools.ledger_write(state["ledger_path"], "P6 gate-check v0.3", res["output"].strip().splitlines())
    return {"gate": {"verdict": res["verdict"], "nogo_count": nogo, "output": res["output"]}}


# M3：NO-GO 补证材料可随 resume 注入的字段（白名单，其余键忽略）
OVERRIDABLE = ("diff_audit", "ci", "precommit", "review", "verify", "score", "lesson",
               "verify_strategy",          # V6.2：验证策略与 V3 接力反馈可随 resume 注入
               "project",                  # 1081705 run2：repo_path 烧死可补证修复，免重建
               "root_cause",               # 1082501：GLM 分析无代码访问必 UNKNOWN，人工确证根因经补证入 State（路由与放行仍不交给模型，仅随 NO-GO 补证留痕）
               "zero_regression", "rag_queries", "mr_audit",
               "entrypoints")              # 1085406：条件19 入口覆盖矩阵随 NO-GO 补证注入（list 类型，nogotry 收集已兼容）
               # 1085183：v0.6.1 门禁条件12/14/16 所需三查/检索/MR审计，允许随 NO-GO 补证注入真实值


def nogotry_node(state):
    """NO-GO 处置：补证重跑 or 终止；重跑可携带补证材料直接入 State（M3），
    只重跑受影响节点与判定，不再全链重新问答。连续 2 次转人工已在 gatecheck 计数。"""
    ans = interrupt({
        "gate": 0, "code": "nogo_disposition",
        "question": f"gate-check NO-GO（第 {state['gate']['nogo_count']} 次）。补证后重跑或终止；"
                    "补证材料（可选）随 answer 一并注入：diff_audit/ci/precommit/review/verify/score/lesson",
        "gate_output": state["gate"]["output"][-1500:],
        "expect": {"action": "retry|abort",
                   "score": "可选：补证后的五维评分", "ci": "可选：构建/回归证据", "...": "其余见 OVERRIDABLE"}})
    if ans.get("action") == "retry":
        ov = {}
        for k in OVERRIDABLE:
            if k in ans and isinstance(ans[k], (dict, list)):
                ov[k] = ans[k]
        if isinstance(ans.get("enforce_high_risk"), bool):
            # 高风险正则命中的人工放行杆（如数据模型单字段类型修复命中 models/）：
            # 仅此处可置 false，且必须随补证理由一起进入账本
            ov["enforce_high_risk"] = ans["enforce_high_risk"]
        merged = ", ".join(ov) or "无（按原证据重跑）"
        lines = [f"- 选择补证重跑；注入字段: {merged}"]
        if ov.get("enforce_high_risk") is False:
            lines.append(f"- enforce_high_risk=false（人工放行，理由: {ans.get('high_risk_reason', '未注明')}）")
        # 战败换将：沿武力阶梯（TIER4→鲁智深→林冲→武松）换更强者续战
        prev = (state.get("hero") or {}).get("fix")
        extra = {}
        if prev:
            nxt = HS.next_tiger(prev["name"])
            if nxt:
                swap = (f"{HS.banner('fix', prev)} 战败！擂鼓——"
                        f"换 {HS.banner('fix', nxt)} 出战，使「{nxt['skill']}」，{nxt['style']}")
                print(swap, flush=True)
                lines.append(swap)
                extra["hero"] = {**(state.get("hero") or {}), "fix": nxt}
                HS.set_tiger(nxt)
            else:
                last = (f"{HS.banner('fix', prev)} 亦战败——{HS.banner('supervisor')} "
                        f"升帐点兵，转人工定夺")
                print(last, flush=True)
                lines.append(last)
        return {**ov, **extra, "rework_overrides": ov,
                **_ledger(state, "NO-GO 处置", lines)}
    return {"outcome": "BLOCKED",
            **_ledger(state, "NO-GO 处置", ["- 选择终止，运行 BLOCKED"])}


# ---------------- P8 闸门② + 写操作执行 ----------------

def gate2_node(state):
    """闸门②：commit+push+MR+合test+Jenkins 一键授权（唯一写操作挂起点）。"""
    ans = interrupt({
        "gate": 2, "code": "gate2_writeops",
        "question": "写操作一键授权（批准不扩大 Git 写操作权限；未批准不得执行任何写操作）",
        "expect": {"approved": True, "ops": ["commit", "push", "mr", "merge_test", "jenkins"]}})
    if not ans.get("approved"):
        return {"outcome": "BLOCKED",
                **_ledger(state, "闸门②", ["- 未授权，运行 BLOCKED（可 resume 继续授权）"])}
    return {"approvals": {**state.get("approvals", {}), "gate2": True, "ops": ans.get("ops", [])},
            **_ledger(state, "闸门②", [f"- 已授权: {', '.join(ans.get('ops', []))}"])}


def execute_node(state):
    """写操作只在 gate2 approved 路由下可达。live 执行需逐条按授权 ops 运行。"""
    if _replay(state):
        ex = _fx(state).get("executed", {"commands": [], "results": ["既录事实：已交付"]})
        return {"executed": ex,
                **_ledger(state, "P8 写操作执行（replay）", ex.get("results", []))}
    cmds = tools.write_ops_commands(state)
    approved = state.get("approvals", {}).get("ops", [])
    results = []
    executed = []
    for c in cmds:                       # v0.1：commit/push 已实现；MR/合test/Jenkins 由桥接脚本续接
        if "add" in c:
            key = "commit"               # git add 是 commit 的前置步骤，随 commit 授权一并放行
        elif "commit" in c:
            key = "commit"
        elif "push" in c:
            key = "push"
        else:
            key = None
        if key and key in approved:
            out = tools.sh(c, timeout=300)
            executed.append(c)
            results.append(f"{' '.join(c[:4])}… → ok")
    return {"executed": {"commands": [ " ".join(c) for c in cmds], "results": results,
                         "ran": [" ".join(c) for c in executed]},
            **_ledger(state, "P8 写操作执行", results or ["- 无已授权可执行命令（MR/Jenkins 走桥接脚本人工续接）"])}


# ---------------- P9 lesson 闭环 → 闸门③ ----------------

def lesson_node(state):
    les = dict(state.get("lesson", {}))
    # 补证重跑通道（OVERRIDABLE 含 lesson）：NO-GO retry 后 lesson_node 不再 interrupt，
    # 但文件可能已在首次运行后补写落盘——此处强制重校验，防止首轮 passed=False 被 checkpoint 固化。
    ov = state.get("rework_overrides", {})
    if ov.get("lesson"):
        les.update(ov["lesson"])
    if not les and not _replay(state):
        ans = interrupt({
            "gate": 0, "code": "lesson_input",
            "question": "本次运行是否有返工/意外（rework≥1）？是则必须提供 lesson 文件路径",
            "expect": {"lesson": {"required": True, "path": "private/lessons/xxx.md"}}})
        les = ans["lesson"]
    if _replay(state) and not les:
        les = _fx(state)["lesson"]
    if not les.get("required"):
        return {"lesson": les,
                **_ledger(state, "P9 lesson 沉淀", ["- 无返工/意外，lesson 不强制"])}
    chk = tools.lesson_check(les.get("path", ""))
    passed = chk["passed"]
    return {"lesson": {**les, "passed": passed, "check": chk["reason"]},
            **_ledger(state, "P9 lesson 沉淀", [
                f"- required=true → 校验: {chk['reason']}",
                f"- path: {les.get('path', '')}",
                "- 未通过：V6§9 未落规则不视为会话结束 → BLOCKED" if not passed else "- 通过"])}


def gate3_node(state):
    """闸门③：TAPD 回填确认。自动生成提测表拟填字段，人工确认/覆盖后才允许写。"""
    fields = {}
    gen_err = ""
    try:
        fields = tools.build_submission_fields(state)
    except Exception as e:
        gen_err = f"提测字段自动生成失败: {e}"
    lines = ["- 自动生成提测字段: " + (json.dumps(fields, ensure_ascii=False) if fields else "无")]
    if gen_err:
        lines.append("- " + gen_err)
    # 流转表单必填缺失必须显性暴露（1086504 流程瑕疵返工：引入时间/关联需求漏填）
    missing = [f for f in tools.ONLINE_REQUIRED_FIELDS if not str(fields.get(f) or "").strip()] \
        if state.get("bug_type") == "online" else []
    if missing:
        lines.append("- ⚠ 流转必填缺失（须在 fields 逐项覆盖后再确认）: " + ",".join(missing))
    story_rel = fields.get("story_relation")
    if isinstance(story_rel, dict):
        lines.append(f"- 关联需求: {story_rel.get('name', '')} {story_rel.get('url', '')}")
    elif story_rel == tools.NO_RELATED_STORY:
        lines.append("- 关联需求: 无关联需求（确认后关联占位需求 1042760；"
                     "如实际有引入需求，把 story_relation 改为该需求 ID）")
    cand = fields.get("story_candidate")
    if isinstance(cand, dict):
        lines.append(f"- 关联候选（仅供参考，须人工核实是引入需求再改 story_relation）: "
                     f"{cand.get('name', '')} {cand.get('url', '')}")
    ans = interrupt({
        "gate": 3, "code": "gate3_tapd_backfill",
        "question": "提测信息已生成，确认回填 TAPD（fields 可逐项覆盖；"
                    "target_status=流转目标，story_relation=关联需求（需求 ID/链接/「无关联需求」），"
                    "写操作 dry_run 生成、确认后才真调）"
                    + (f"；⚠ 必填缺失: {','.join(missing)}" if missing else ""),
        "expect": {"confirmed": True, "fields": fields or {},
                   "comment": "回填评论文本"}})
    if not ans.get("confirmed"):
        return {"outcome": "BLOCKED",
                **_ledger(state, "闸门③", ["- 未确认回填，BLOCKED（可 resume）"])}
    merged = dict(fields)
    merged.update(ans.get("fields") or {})
    ws = state.get("ws", "10000000")
    return {"gate3_comment": ans.get("comment", ""),
            "submission": {"fields": merged, "ws": ws, "confirmed": True},
            **_ledger(state, "闸门③", lines + ["- 已确认回填（含字段覆盖: "
                                        + ",".join((ans.get("fields") or {}).keys()) + "）"])}


def submit_node(state):
    if _replay(state):
        return {**_ledger(state, "P9 提测回填（replay）", ["- 既录事实：已按当时授权回填/交付"])}
    lines = []
    comment = state.get("gate3_comment", "")
    submission = state.get("submission") or {}
    fields = dict(submission.get("fields") or {})
    ws = submission.get("ws")
    ticket_id = state["ticket"]["id"]
    target_status = fields.get("target_status")
    story_rel = fields.get("story_relation", "")
    if fields and ws:
        update = tools.tapd_bug_update(ws, ticket_id, fields, dry_run=False)
        lines.append("- bug-update 结果: " + str(update.get("output", ""))[-300:])
        if story_rel and story_rel != tools.NO_RELATED_STORY:
            sid = tools.extract_story_id(story_rel)
            if not sid:
                raise RuntimeError(f"story_relation 无法解析出需求 ID: {story_rel!r}（可覆盖为需求 ID 或「无关联需求」后 resume）")
            link = tools.link_bug_story(ws, ticket_id, sid, dry_run=False)
            lines.append("- 关联需求→story " + sid + ": "
                         + ("幂等跳过（已关联）" if link.get("skipped")
                            else str(link.get("output", ""))[-200:]))
        elif story_rel == tools.NO_RELATED_STORY:
            # 无关联需求 = 关联工作区占位需求 1042760（表单红框即满足），评论不再重复声明
            link = tools.link_bug_story(ws, ticket_id, tools.NO_RELATED_STORY_ID, dry_run=False)
            lines.append("- 关联需求: 无关联需求 → 占位需求 1042760 "
                         + ("幂等跳过（已关联）" if link.get("skipped")
                            else str(link.get("output", ""))[-150:]))
        if target_status:
            out = tools.sh([f"{tools.BRIDGE}/tapd-api.sh", "status", ticket_id,
                            target_status, "--ws", str(ws), "--yes"], timeout=60)
            lines.append(f"- 状态流转→{target_status}: " + out[-200:])
    else:
        lines.append("- 无 submission 字段/ws，跳过字段回填（仅评论）")
    if comment:
        # tapd-api.sh 约定: comment <bug|story> <id> <文本...>（文本为位置参数，无 --text 选项）
        cmd = [f"{tools.BRIDGE}/tapd-api.sh", "comment", "bug", ticket_id,
               comment, "--ws", str(ws or ""), "--yes"]
        out = tools.sh(cmd, timeout=60)
        lines.append("- 评论回填: " + out[-200:])
    return {**_ledger(state, "P9 提测回填", lines)}


# ---------------- 收尾 ----------------

def finalize_node(state):
    g = state.get("gate", {})
    les = state.get("lesson", {})
    outcome = state.get("outcome")
    if not outcome:
        if les.get("required") and not les.get("passed"):
            outcome = "BLOCKED"
        elif g.get("verdict") not in ("GO", None):
            outcome = "BLOCKED"
        else:
            outcome = "DONE"
    lines = [
        f"# bugfix-agent 运行结论 — {state['run_id']}",
        f"- 工单: TAPD {state['ticket'].get('id')} {state['ticket'].get('title', '')}",
        f"- 项目/分支: {state['project'].get('name')} / {state['branch'].get('name') or '-'}",
        f"- 根因: {state.get('root_cause', {}).get('state', '-')} | 验证: {state.get('verify', {}).get('status', '-')}",
        f"- 评分: {state.get('score', {}).get('total', '-')}/100{state.get('score', {}).get('cap_applied', '')}",
        f"- gate-check: {g.get('verdict', '-')}（NO-GO 计数 {g.get('nogo_count', 0)}）",
        f"- lesson: required={les.get('required')} passed={les.get('passed')}",
        f"- 结论: {outcome}",
        f"- 错误: {state.get('errors') or '无'}",
    ]
    tools.ledger_write(state["ledger_path"], "最终结论", lines)
    return {"outcome": outcome, "report": lines}
