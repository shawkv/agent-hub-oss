"""story-agent 图节点（V1 = S0-S3）。

模式照抄 bugfix-agent：节点返回 State 增量；replay 模式用既录事实替换网络/LLM 副作用，
确定性判定（档位规则、位置回验、缺口规则、矩阵）永远真实执行；
interrupt 闸门不可跳过；GLM 不可用降级 interrupt 向会话索要，不 exit。
"""
import json
import os
import re
import sys

from langgraph.types import interrupt

from . import tools, webdoc
from ..story import prd_parser, review_pack, checklist_matrix

try:
    from . import llm
except Exception:                                     # openai 缺失等极端情况
    llm = None


def _ledger(state, stage, lines):
    tools.ledger_write(state["ledger_path"], stage, lines)
    return {"ledger_entries": [f"[{stage}] " + l for l in lines]}


def _abort(state, stage, msg):
    return {"outcome": "ABORTED", "stage": stage,
            "errors": [msg],
            **_ledger(state, stage, [f"- ❌ {msg}"])}


def _pick_entity(api_json, keys):
    return prd_parser._flatten(api_json, keys)


# --------------------------------------------------------------- S0

def _grade_of(desc_text, attachments, design_tool):
    """档位判定（代码规则，禁止模型参与路由）。返回 (grade, reason)。"""
    has_doc = bool(attachments) or len(desc_text or "") >= 300
    if has_doc:
        return "A", (f"PRD 文档存在（附件 {len(attachments)} 个 / 描述 {len(desc_text)} 字）"
                     f"，设计稿来源 {design_tool or '未提供'}")
    if design_tool:
        return "B", f"一句话描述（{len(desc_text)} 字）+ UI 稿（{design_tool}），走三角合成"
    return "C", "无 PRD 文档且无 UI 稿来源，属混合/信息不足档"


def _fetch_live_intake(state):
    sid = state["ticket"]["id"]
    ws = state["ws"]
    story = _pick_entity(tools.tapd_story(sid, ws), ("title", "description", "name"))
    if not story:
        raise RuntimeError(f"TAPD 未返回需求单 {sid}（检查单号/workspace）")
    s = story[0]
    comments = []
    attachments = []
    tcases = []
    endpoint_notes = []
    try:
        comments = _pick_entity(tools.tapd_comments(sid, ws), ("author", "description", "content"))
    except RuntimeError as e:
        endpoint_notes.append(f"评论拉取失败: {e}")
    try:
        attachments = _pick_entity(tools.tapd_attachments(sid, ws), ("name", "filename", "title"))
    except RuntimeError as e:
        endpoint_notes.append(f"附件拉取失败（端点待首单联调验证）: {e}")
    tcases, rel_note = [], ""
    try:
        ids = prd_parser.flatten_relation_ids(tools.tapd_relations(sid, ws))
        if ids:
            tcases = prd_parser.flatten_tcases(tools.tapd_tcases(ids, ws))
    except RuntimeError as e:
        rel_note = f"关联用例拉取失败（端点待首单联调验证，交叉核对降级）: {e}"
    return {
        "id": s.get("id", sid), "title": s.get("title", s.get("name", "")),
        "description_html": s.get("description", ""),
        "comments": comments, "attachments": attachments, "tcases": tcases,
        "notes": [n for n in endpoint_notes + [rel_note] if n],
    }


def _candidate_platforms(text):
    """代码规则预判涉及端（不猜 repo——多 checkout 项目分支名不作判据，Case 2/handoff 坑位）。"""
    t = (text or "").lower()
    return [p for kw, p in (("flutter", "flutter"), ("android", "android"), ("ios", "ios")) if kw in t] or []


def _targets_label(targets):
    return ", ".join("{}({})".format(t.get("repo", "?"), t.get("platform", "?")) for t in targets or [])


def _confirm_targets(state, intake):
    """端/仓库归属确认：--repo 显式指定 > replay 取 fixture > live interrupt 确认 > 禁止猜。
    ManagerApp 国内/海外、Android/Flutter 双仓，错仓 = Case 6/7 同源坑。"""
    targets = state.get("targets")
    if targets:
        return targets, []
    if state.get("mode") == "replay":
        return intake.get("targets") or [], []
    lines = []
    cand = _candidate_platforms(state["ticket"].get("title", "") + state["ticket"].get("description_html", ""))
    ans = interrupt({
        "gate": 0, "code": "intake_targets",
        "question": f"本需求涉及哪些仓库/端？（多 checkout 项目禁止按分支名猜 repo：ManagerApp 国内/海外、"
                    f"Android/Flutter 双仓须逐个核对；描述中检出端候选 {cand or '无'}）",
        "expect": {"targets": [{"repo": "app-repo-cn/android", "platform": "android"}],
                   "note": "如需双仓，targets 列多个"}})
    targets = [t for t in (ans.get("targets") or []) if t.get("repo")]
    if not targets:
        return [], [f"- ❌ 未确认目标仓库，禁止猜（{ans.get('note', '')}）"]
    lines.append(f"- 目标仓库/端: {_targets_label(targets)}")
    return targets, lines


def _resolve_webdoc(state, ticket, intake, run_dir):
    """把在线文档抓成本地 Markdown，等价于 --prd-file（S1 直接当条款原文）。
    优先级：--prd-url 显式指定 > TAPD 正文外链（仅当正文近空且无附件时自动识别）。
    抓取失败必须上抛，禁止降级成空正文。"""
    if state.get("prd_file"):
        return None
    url = (state.get("prd_url") or "").strip()
    source = "cli"
    if not url:
        desc = prd_parser.html_to_text(ticket.get("description_html", ""))
        plain = webdoc.strip_urls(desc).strip()
        if len(plain) < 50 and not intake.get("attachments"):
            urls = webdoc.find_doc_urls(ticket.get("description_html", "") + " " + desc)
            if urls:
                url, source = urls[0], "tapd_description"
    if not url:
        return None
    info = webdoc.fetch(url, os.path.join(run_dir, "prd_web"))
    return {"url": url, "source": source, **info}


def intake_node(state):
    """S0 输入分诊：拉单+附件+评论+关联用例；档位判定；在线文档抓取；写 intake.json。"""
    stage = "S0 输入分诊"
    if state.get("mode") == "replay":
        fx = state["replay"]
        ticket = dict(state["ticket"], **fx.get("ticket", {}))
        intake = dict(fx.get("intake", {}))
        intake.setdefault("grade", "A")
    else:
        try:
            live = _fetch_live_intake(state)
        except RuntimeError as e:
            return _abort(state, stage, f"需求单拉取失败: {e}")
        ticket = {"id": live["id"], "title": live["title"],
                  "url": f"https://tickets.example.com/{state['ws']}/prong/stories/view/{live['id']}",
                  "description_html": live["description_html"]}
        design_tool = state.get("design_tool") or ""
        intake = {
            "grade_reason": "", "design_tool": design_tool,
            "attachments": [{"name": a.get("name", a.get("filename", a.get("title", ""))),
                             "id": a.get("id", a.get("ID", ""))} for a in live["attachments"]],
            "comments": [{"author": c.get("author", ""), "description": c.get("description", c.get("content", ""))}
                         for c in live["comments"]],
            "tcases": live["tcases"], "tcases_fetched": bool(live["tcases"]),
            "endpoint_notes": live["notes"],
        }
        desc_text = prd_parser.html_to_text(live["description_html"])
        intake["grade"], intake["grade_reason"] = _grade_of(
            desc_text, intake["attachments"], design_tool)
        try:
            web = _resolve_webdoc(state, ticket, intake, tools.run_dir_of(state["ledger_path"]))
        except RuntimeError as e:
            return _abort(state, stage, f"在线文档抓取失败: {e}")
        if web:
            intake["webdoc"] = web
            intake["grade"] = "A"
            intake["grade_reason"] = (f"在线文档已抓成本地原文（{web['chars']} 字）；"
                                      + intake.get("grade_reason", ""))
    # 端/仓库归属确认（replay 用 fixture，live 强制确认或 --repo 显式指定）
    targets, target_lines = _confirm_targets(state, intake)
    if not targets and state.get("mode") != "replay":
        return _abort(state, stage, "未确认目标仓库/端")
    intake["targets"] = targets
    lines = [
        f"- 需求单: {ticket['id']} {ticket.get('title', '')}",
        f"- 档位: {intake['grade']}（{intake.get('grade_reason', '')}）",
        f"- 附件 {len(intake.get('attachments', []))} / 评论 {len(intake.get('comments', []))} / "
        f"关联用例 {len(intake.get('tcases', []))}",
        f"- 设计稿来源: {intake.get('design_tool') or '未提供（蓝湖/Figma MCP 在会话层可用，单内可补）'}",
    ]
    lines.extend(target_lines or [f"- 目标仓库/端: {_targets_label(targets) or '未指定'}"])
    for n in intake.get("endpoint_notes", []):
        lines.append(f"- ⚠️ {n}")
    if intake.get("webdoc"):
        lines.append("- " + webdoc.note(intake["webdoc"]) + f"　来源: {intake['webdoc'].get('source')}")
    desc_len = len(webdoc.strip_urls(prd_parser.html_to_text(ticket.get("description_html", ""))).strip())
    if (desc_len < 50 and not intake.get("attachments")
            and not state.get("prd_file") and not intake.get("webdoc")):
        lines.append("- ⚠️ TAPD 正文近空且无附件：PRD 可能为外链（钉钉文档等）。"
                     "加 --prd-url <链接> 重跑可直接抓取，或导出后用 --prd-file（1270036 教训）")
    rd = tools.run_dir_of(state["ledger_path"])
    prd_parser.dump_json(os.path.join(rd, "intake.json"), {"ticket": ticket, "intake": intake})
    if intake["grade"] != "A":
        ans = interrupt({"gate": 0, "code": "grade_confirm",
                         "question": f"本单判定为 {intake['grade']} 档（{intake.get('grade_reason','')}）。"
                                     "V1 引擎只覆盖 A 档条款抽取；B 档三角合成在 V1.1 交付。"
                                     "是否仍按 A 档语义继续（以描述文本为 PRD 原文），或终止等待 V1.1？",
                         "expect": {"continue_as_a": True, "note": "继续/终止说明"}})
        if not ans.get("continue_as_a"):
            return _abort(state, stage, f"用户选择不按 A 档继续（{ans.get('note','')}）")
        intake["grade"] = "A"
        intake["grade_reason"] += "；用户确认按 A 档语义继续"
        lines.append("- 用户确认按 A 档语义继续")
    out = {"ticket": ticket, "intake": intake, "stage": "S0",
           **_ledger(state, stage, lines)}
    # 在线文档抓取产物等价于 --prd-file：交给 S1 并入条款原文
    if intake.get("webdoc"):
        out["prd_file"] = intake["webdoc"]["md_path"]
    return out


# --------------------------------------------------------------- S1

def _tokens(text):
    """中英混合切分：英文/数字按词，中文按二元组（bigram）——中文无空格，整句单词无法重叠。"""
    grams = set()
    for w in re.split(r"[^\u4e00-\u9fffA-Za-z0-9_]+", text or ""):
        if not w:
            continue
        if re.fullmatch(r"[\u4e00-\u9fff]+", w):
            for i in range(len(w) - 1):
                grams.add(w[i:i + 2])
        else:
            grams.add(w.lower())
    return grams


def _lexical_mapping(clauses, tcases):
    """V1 词面映射（代码判定）：用例 title/expectation/precondition 与条款文本的
    中文二元组/英文词重叠 ≥6 视为关联。保守阈值——宁缺勿错配，未映射条款由自测补位。
    V1.1 可升级 LLM 辅助映射。"""
    mapping = {}
    for t in tcases:
        tid = str(t.get("id", t.get("ID", "")))
        text = " ".join(str(t.get(k, "") or "") for k in ("title", "expectation", "precondition"))
        grams = _tokens(text)
        hits = [c["clause_id"] for c in clauses
                if len(grams & _tokens(c["text"])) >= 6]
        if hits:
            mapping[tid] = hits
    return mapping


def clause_node(state):
    """S1 条款解析：HTML抽文本→LLM抽取→位置回验→风险挂载→用例交叉核对→clauses.json+人审视图。"""
    stage = "S1 条款解析"
    intake = state["intake"]
    rd = tools.run_dir_of(state["ledger_path"])

    doc_text = prd_parser.html_to_text(state["ticket"].get("description_html", ""))
    # P0-2：本地 PRD 文件输入源（TAPD 正文为外链空模板时的主原料），优先级高于正文
    prd_file = state.get("prd_file")
    prd_note = ""
    if prd_file:
        ptext = prd_parser.extract_file_text(prd_file)
        if ptext:
            doc_text = (ptext + "\n\n" + doc_text).strip()
            prd_note = f"本地 PRD 文件 {os.path.basename(prd_file)}（{len(ptext)} 字）已并入条款原文"
        else:
            prd_note = f"⚠️ 本地 PRD 文件 {prd_file} 解析为空"
    # P1-3：进度流式输出（1270036 教训：GLM 129s 无输出被中断成孤儿 run）
    print(f"⏳ [S1] 条款抽取中（GLM ≤{os.environ.get('STORY_LLM_TIMEOUT', '60')}s，"
          "超时自动降级为人工输入；进度见本行）…", file=sys.stderr, flush=True)
    comment_text = "\n".join(f"评论#{i+1} {c.get('author','')}: {c.get('description','')}"
                             for i, c in enumerate(intake.get("comments", [])))

    # 附件 → 文本（A 档 PRD 常藏附件；下载立即本地化防 300s 过期；失败逐条记录不阻塞）
    att_records = []
    if state.get("mode") == "replay":
        att_records = [{"name": a.get("name", ""), "text": a.get("text", ""),
                        "path": "", "error": ""} for a in intake.get("attachment_texts", [])]
    elif intake.get("attachments"):
        att_records = prd_parser.load_attachment_texts(
            intake["attachments"], os.path.join(rd, "attachments"))
    extra_sources = [(f"tapd_attachment:{a['name']}", a["text"]) for a in att_records if a.get("text")]
    if att_records:
        prd_parser.dump_json(os.path.join(rd, "attachments.json"), att_records)

    if state.get("mode") == "replay":
        raw = state["replay"].get("raw_clauses")
    elif state.get("clauses_input_needed") and state.get("clauses_manual"):
        raw = state["clauses_manual"]
    elif llm and llm.available():
        try:
            raw = llm.extract_clauses(
                "\n\n".join([doc_text] + [t for _n, t in extra_sources])
                + ("\n" + comment_text if comment_text else ""))
        except Exception as e:
            ans = interrupt({"gate": 0, "code": "clauses_input",
                             "question": f"GLM 条款抽取失败（{e}）。降级人工输入：请按 schema 提供条款数组，"
                                         "每条必须含 text/type/anchor（anchor=原文连续片段）。",
                             "expect": {"clauses": [{"text": "...", "type": "feature",
                                                     "source_from": "tapd_description",
                                                     "locator": "...", "anchor": "原文片段",
                                                     "priority": "P0"}]}})
            raw = ans.get("clauses") or []
    else:
        ans = interrupt({"gate": 0, "code": "clauses_input",
                         "question": "GLM 不可用（缺 GLM_API_KEY）。降级人工输入：请按 schema 提供条款数组。",
                         "expect": {"clauses": [{"text": "...", "type": "feature",
                                                 "source_from": "tapd_description",
                                                 "locator": "...", "anchor": "原文片段",
                                                 "priority": "P0"}]}})
        raw = ans.get("clauses") or []
    if not raw:
        return _abort(state, stage, "条款为空：无 PRD 原文或抽取/人工输入均未产出")

    clauses, pending = prd_parser.assemble_clauses(raw, doc_text, comment_text,
                                                   extra_sources=extra_sources)
    clauses = prd_parser.mount_risks(clauses)
    tcases = intake.get("tcases", [])
    xc = prd_parser.crosscheck(clauses, tcases, mapping_hint=_lexical_mapping(clauses, tcases))
    for tc, cls in xc["mapping"].items():
        for c in clauses:
            if c["clause_id"] in cls:
                c["test_cases"].append(tc)

    prd_parser.dump_json(os.path.join(rd, "clauses.json"),
                         {"clauses": clauses, "pending_manual": pending, "crosscheck": xc})
    with open(os.path.join(rd, "clauses_review.md"), "w", encoding="utf-8") as f:
        f.write(prd_parser.render_review_md(clauses, pending, xc, state["ticket"].get("title", "")))
    lines = [
        f"- 抽取 {len(raw)} 条 → 位置回验通过 {len(clauses)} / 拒收 {len(pending)}（待人工区）",
        f"- 附件文本源 {len(extra_sources)} 个" + ("" if not att_records else
          f"（解析失败 {sum(1 for a in att_records if a.get('error'))}，详见 attachments.json）"),
        f"- 用例交叉核对：映射 {len(xc['mapping'])} 条；条款无用例 {len(xc['prd_only'])}；用例无条款 {len(xc['case_only'])}",
        f"- 人审视图: {os.path.join(rd, 'clauses_review.md')}",
    ]
    return {"clauses": clauses, "pending_manual": pending, "crosscheck": xc,
            "stage": "S1", **_ledger(state, stage, lines)}


def gate1_node(state):
    """闸门① 条款基线确认：人审条款清单（增删改在此落定）。"""
    clauses = state.get("clauses", [])
    pending = state.get("pending_manual", [])
    xc = state.get("crosscheck", {})
    ans = interrupt({
        "gate": 1, "code": "gate1_clause_baseline",
        "question": f"条款基线待人审：已入清单 {len(clauses)} 条、待人工 {len(pending)} 条"
                    f"（详见账本目录 clauses_review.md）。请逐条核对后批准，或给出 drop/edit/adopt。",
        "expect": {"approved": True, "drop": ["C-003"], "edit": [{"id": "C-004", "text": "修正文本"}],
                   "adopt": ["C-011"], "note": "人审说明"}})
    if not ans.get("approved"):
        return _abort(state, "闸门①", f"用户否决条款基线: {ans.get('note', '')}")
    drop = set(ans.get("drop") or [])
    for e in ans.get("edit") or []:
        for c in clauses:
            if c["clause_id"] == e.get("id"):
                c["text"] = e.get("text", c["text"])
    adopt_ids = set(ans.get("adopt") or [])
    adopted = [p for p in pending if p["clause_id"] in adopt_ids]
    for a in adopted:
        a.pop("verify_failed", None)
        a["source"]["from"] = "oral"          # 人审采纳的未命中条款按口头确认溯源
        a["status"] = "confirmed"
    clauses = [c for c in clauses if c["clause_id"] not in drop] + adopted
    for c in clauses:
        c["status"] = "confirmed"
    lines = [
        f"- 条款基线已确认（drop {len(drop)} / edit {len(ans.get('edit') or [])} / "
        f"adopt {len(adopted)}），最终 {len(clauses)} 条",
        f"- 说明: {ans.get('note', '')}",
    ]
    return {"clauses": clauses, "approvals": {**state.get("approvals", {}), "gate1": True},
            **_ledger(state, "闸门① 条款基线", lines)}


# --------------------------------------------------------------- S2

def reviewpack_node(state):
    """S2 评审包：四清单（缺口/歧义/风险/用例不一致）→ review_pack.md。"""
    stage = "S2 评审包"
    clauses = state.get("clauses", [])
    intake = state["intake"]
    rd = tools.run_dir_of(state["ledger_path"])
    gaps = review_pack.detect_gaps(clauses)
    ambiguities = []
    amb_note = ""
    if state.get("mode") == "replay":
        amb_note = "回放模式不调用 GLM，歧义未检测（判定链路仍真实执行）"
    elif llm and llm.available():
        try:
            ambiguities = llm.ambiguity_check(clauses)
        except Exception as e:
            amb_note = f"歧义检测失败（{e}），如实标注未检测"
    else:
        amb_note = "GLM 不可用，歧义未检测（如实标注，不编造）"
    risks = review_pack.collect_risks(clauses)
    inconsistencies = review_pack.case_inconsistencies(state.get("crosscheck", {}), intake.get("tcases", []))
    md = review_pack.render_review_pack_md(gaps, ambiguities, risks, inconsistencies,
                                           state["ticket"]["id"], state["ticket"].get("title", ""))
    path = os.path.join(rd, "review_pack.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(md)
    lines = [
        f"- 缺口 {len(gaps)} / 歧义 {len(ambiguities)} / 风险 {len(risks)} / 用例不一致 {len(inconsistencies)}",
        f"- 评审包: {path}",
    ]
    if amb_note:
        lines.append(f"- ⚠️ {amb_note}")
    return {"review_pack": {"path": path, "gaps": gaps, "ambiguities": ambiguities,
                            "risks": risks, "case_inconsistencies": inconsistencies,
                            "sent": False, "feedback": []},
            "stage": "S2", **_ledger(state, stage, lines)}


def reviewconfirm_node(state):
    """评审确认（interrupt 循环）：评审包发出产品 → 反馈回填成 oral 条款；未齐可反复挂起。"""
    rp = dict(state.get("review_pack", {}))
    clauses = list(state.get("clauses", []))
    while True:
        ans = interrupt({
            "gate": 0, "code": "review_feedback",
            "question": "评审包已生成（review_pack.md）。请发给产品/测试确认后回填："
                        "① sent=true 表示已发出且反馈收齐；② feedback 为产品口径列表（将回捞成 oral 条款，"
                        "锚点=反馈原话，扯皮可溯源）。反馈未齐可 sent=false 再次挂起等待。",
            "expect": {"sent": True, "feedback": [{"text": "产品原话", "locator": "评论#12 / IM截图 / 评审会"}]}})
        for fb in ans.get("feedback") or []:
            nxt = max((int(c["clause_id"].split("-")[1]) for c in clauses
                       if re.fullmatch(r"C-\d+", c.get("clause_id", ""))), default=0) + 1
            clauses.append({
                "clause_id": f"C-{nxt:03d}",
                "text": fb.get("text", ""),
                "type": fb.get("type", "feature"),
                "source": {"from": "oral", "locator": fb.get("locator", ""), "anchor": fb.get("text", "")[:40]},
                "priority": fb.get("priority", "P1"), "status": "confirmed",
                "design_refs": [], "risk_refs": [], "contract": "confirmed", "test_cases": [],
            })
        rp["feedback"] = (rp.get("feedback") or []) + (ans.get("feedback") or [])
        if ans.get("sent"):
            break
    rd = tools.run_dir_of(state["ledger_path"])
    prd_parser.dump_json(os.path.join(rd, "clauses.json"),
                         {"clauses": clauses, "crosscheck": state.get("crosscheck", {})})
    lines = [
        f"- 评审反馈已收齐：oral 条款 {len(rp.get('feedback') or [])} 条（全部可溯源）",
    ]
    return {"clauses": clauses, "review_pack": rp,
            **_ledger(state, "S2 评审确认", lines)}


# --------------------------------------------------------------- S3

def feature_node(state):
    """S3 功能点基线：技术方案骨架 + 功能点清单（条款×用例矩阵）→ feature_baseline.md + matrix.csv。"""
    stage = "S3 功能点基线"
    clauses = state.get("clauses", [])
    intake = state["intake"]
    rows = checklist_matrix.build_rows(clauses, state.get("crosscheck", {}),
                                       targets=intake.get("targets"))
    skeleton = checklist_matrix.default_plan_skeleton(clauses, intake)
    rd = tools.run_dir_of(state["ledger_path"])
    base = os.path.join(rd, "feature_baseline.md")
    with open(base, "w", encoding="utf-8") as f:
        f.write(checklist_matrix.render_baseline_md(rows, state["ticket"]["id"],
                                                    state["ticket"].get("title", ""), skeleton))
    matrix_path = os.path.join(rd, "matrix.csv")
    checklist_matrix.write_matrix_csv(matrix_path, rows)
    landings_path = os.path.join(rd, "landings.csv")
    checklist_matrix.write_landings_csv(landings_path, clauses)
    pending_contract = [r["clause_id"] for r in rows if r["contract"] == "pending"]
    lines = [
        f"- 功能点 {len(rows)} 行（条款×用例矩阵）；无关联用例条款标 self_generated 由自测补位",
        f"- 落点矩阵: {landings_path}（开发会话填写 file/render_path/callers/regressions，S10 迭代环引用）",
        f"- 基线: {base}",
        f"- 矩阵: {matrix_path}",
    ]
    if pending_contract:
        lines.append(f"- ⚠️ 契约待定条款（contract: pending，S9 前必须清零）: {', '.join(pending_contract)}")
    return {"feature_baseline": {"path": base, "matrix_path": matrix_path, "rows": rows,
                                 "plan_skeleton": skeleton},
            "stage": "S3", **_ledger(state, stage, lines)}


def gate2_node(state):
    """闸门② 功能点基线确认 —— 全流程唯一开发放行。批准 = 开发契约生效。"""
    fb = state.get("feature_baseline", {})
    ans = interrupt({
        "gate": 2, "code": "gate2_feature_baseline",
        "question": "功能点基线待确认（feature_baseline.md / matrix.csv）。批准后本清单即开发契约："
                    "无条款对应的代码改动 = 超范围红线；完成后同一矩阵逐条自查。"
                    "可在 answer.rows 里直接带入方案落点/排期。",
        "expect": {"approved": True, "note": "确认说明",
                   "rows": {"C-012": {"design_point": "EmptyView 绑定", "schedule": "D1"}}}})
    if not ans.get("approved"):
        return _abort(state, "闸门②", f"用户未批准功能点基线: {ans.get('note', '')}")
    rows = checklist_matrix.apply_gate2_answer(fb.get("rows", []), ans)
    rd = tools.run_dir_of(state["ledger_path"])
    base = fb.get("path") or os.path.join(rd, "feature_baseline.md")
    with open(base, "w", encoding="utf-8") as f:
        f.write(checklist_matrix.render_baseline_md(
            rows, state["ticket"]["id"], state["ticket"].get("title", ""),
            fb.get("plan_skeleton"), ans.get("note", "")))
    matrix_path = fb.get("matrix_path") or os.path.join(rd, "matrix.csv")
    checklist_matrix.write_matrix_csv(matrix_path, rows)
    checklist_matrix.dump_contract(os.path.join(rd, "feature_baseline_contract.json"),
                                   state["ticket"]["id"], rows, ans.get("note", ""))
    lines = [
        f"- 功能点基线已批准，开发契约生效（{len(rows)} 行）",
        f"- 确认说明: {ans.get('note', '')}",
        f"- 契约快照: {os.path.join(rd, 'feature_baseline_contract.json')}",
    ]
    return {"approvals": {**state.get("approvals", {}), "gate2": True},
            "feature_baseline": {**fb, "rows": rows},
            "contract_effective": True,
            **_ledger(state, "闸门② 功能点基线", lines)}


# --------------------------------------------------------------- 收敛

def finalize_node(state):
    """收敛：S4-S9 为 V2/V3 范围；V1 在开发契约生效处以 DONE 收敛。"""
    outcome = state.get("outcome") or ("DONE" if state.get("contract_effective") else "BLOCKED")
    fb = state.get("feature_baseline", {})
    lines = [f"- 最终状态: {outcome}", f"- 阶段: {state.get('stage', '')}"]
    if outcome == "DONE":
        lines.append(f"- 开发契约: {fb.get('path', '')}（S4 对账与 S7 自查的唯一证据源）")
        lines.append("- V1 止步于 S3；S4-S9（开发/自测/UI走查/用例自查/评分/提测）由 V2/V3 接管")
    report = [f"story-agent V1 {outcome} — {state['ticket']['id']} {state['ticket'].get('title', '')}"]
    report += [f"  条款 {len(state.get('clauses', []))} 条 / 功能点 {len(fb.get('rows', []))} 行"]
    report += [f"  账本: {state['ledger_path']}"]
    return {"outcome": outcome, "report": report, **_ledger(state, "最终结论", lines)}
