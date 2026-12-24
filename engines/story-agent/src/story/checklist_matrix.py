"""checklist_matrix —— 功能点基线：条款×用例映射矩阵 + 开发契约落盘。

S3 生成骨架 → 闸门② 用户确认 = 全流程唯一开发放行；确认后同一份矩阵
在 S4 当对账依据、S7 当自查验收（同一数据两次消费，V2/V3 接管消费侧）。
"""
import csv
import json
import os

MATRIX_COLUMNS = ["clause_id", "clause_text", "clause_type", "priority", "test_cases",
                  "design_point", "code_target", "schedule", "status", "contract", "repo"]


def repo_label(targets):
    return "、".join(f"{t.get('repo', '?')}({t.get('platform', '?')})" for t in targets or []) or ""


def build_rows(clauses, crosscheck_result, targets=None):
    """功能点清单骨架：方案落点/排期留空待填（闸门② answer 可带入）；repo 列来自 S0 归属确认。"""
    tc_of = {}
    for tc_id, cls in (crosscheck_result.get("mapping") or {}).items():
        for c in cls:
            tc_of.setdefault(c, []).append(tc_id)
    repo = repo_label(targets)
    rows = []
    for c in clauses:
        tcs = c.get("test_cases") or tc_of.get(c["clause_id"], [])
        if not tcs:
            tcs = ["self_generated"]        # 无关联用例 → 自测用例补位（S5 生成）
        rows.append({
            "clause_id": c["clause_id"],
            "clause_text": c["text"],
            "clause_type": c["type"],
            "priority": c.get("priority", "P1"),
            "test_cases": ", ".join(tcs),
            "design_point": "",             # 方案设计点（开发前填）
            "code_target": "",              # 代码落点 文件:行（开发中填）
            "schedule": "",                 # 排期 D1/D2（开发前填）
            "status": "confirmed",
            "contract": c.get("contract", "confirmed"),
            "repo": repo,
        })
    return rows


def apply_gate2_answer(rows, answer):
    """闸门② answer 可带入方案落点/排期填充：{"rows": {clause_id: {design_point, schedule}}}。"""
    for patch in (answer.get("rows") or {}).items():
        cid, fields = patch
        for r in rows:
            if r["clause_id"] == cid:
                r.update({k: v for k, v in fields.items() if k in MATRIX_COLUMNS})
    return rows


def render_baseline_md(rows, story_id, title, plan_skeleton, answer_note=""):
    L = [f"# 功能点基线（开发契约） — {story_id} {title}", "",
         "> 闸门②批准后本清单即开发契约：无条款对应的代码改动 = 超范围红线；",
         "> 完成后同一份矩阵逐条自查闭环。", "",
         "## 技术方案骨架", ""]
    L.extend(plan_skeleton or ["（方案要点待开发会话补充，此处为骨架）"])
    L += ["", "## 功能点清单（条款 × 用例 × 方案落点 × 排期）", "",
          "| 条款 | 文本 | 类型 | 用例 | 方案设计点 | 代码落点 | 排期 | 契约 |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| {r['clause_id']} | {r['clause_text']} | {r['clause_type']} "
                 f"| {r['test_cases']} | {r['design_point'] or '待填'} | {r['code_target'] or '待填'} "
                 f"| {r['schedule'] or '待填'} | {r['contract']} |")
    if answer_note:
        L += ["", f"> 确认说明：{answer_note}"]
    return "\n".join(L) + "\n"


def write_matrix_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=MATRIX_COLUMNS)
        w.writeheader()
        w.writerows(rows)


LANDINGS_COLUMNS = ["clause_id", "page", "file", "render_path", "callers", "regressions"]


def write_landings_csv(path, clauses):
    """P1-4 落点矩阵骨架（1270036 教训：页面→渲染路径→调用方矩阵只存在会话里无法复用）。
    S3 生成骨架；开发会话填写 file/render_path/callers/regressions；S10 迭代环自动引用作影响面清单。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LANDINGS_COLUMNS)
        w.writeheader()
        for c in clauses:
            w.writerow({"clause_id": c["clause_id"],
                        "page": c.get("design_refs", [""])[0] if c.get("design_refs") else "",
                        "file": "", "render_path": "", "callers": "", "regressions": ""})


def load_landings(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


UI_CUTTING_RULE = ("- 切图纪律（lesson 2026-08-17 + 用户全局规则）：设计提供完整生产切图时，直接按资源密度导入切图"
                   "并仅挂载对应业务/弹窗类型，禁止用多个 Drawable、渐变和装饰代码近似重绘；"
                   "切图无法满足布局或用户明确要求时才允许代码实现")


def default_plan_skeleton(clauses, intake):
    """按条款类型自动生成方案骨架（内容开发会话补全）；UI 切图纪律与状态展示链路为强制小节。"""
    types = sorted({c["type"] for c in clauses})
    secs = []
    for t in types:
        names = {"feature": "功能实现要点", "boundary": "边界与异常处理", "ui": "UI 还原（蓝湖/Figma 对照）",
                 "tracking": "埋点接入", "permission": "权限申请链路", "release": "灰度与回滚"}
        secs.append(f"### {names.get(t, t)}")
        secs.append(f"- 涉及条款：{', '.join(c['clause_id'] for c in clauses if c['type'] == t)}")
        if t == "ui":
            secs.append(UI_CUTTING_RULE)
        secs.append("- 方案要点：（开发前填写）")
        secs.append("")
    if any(("状态" in c["text"] or "标签" in c["text"] or "展示文案" in c["text"]) for c in clauses):
        secs += ["### 状态展示链路追踪（development.md 强制门禁）",
                 "- 修改前必须追踪并写明链路：数据模型 → 枚举 → 映射 → 统一展示 → 页面入口（逐环节落点）",
                 "- 优先扩展最上游统一逻辑；未证明既有绑定/统一控件无法承载前，"
                 "禁止新增/修改页面 XML、增加页面专用判断、复制状态映射",
                 ""]
    repo = repo_label(intake.get("targets"))
    if repo:
        secs.append(f"- 目标仓库/端：{repo}（多仓需求逐仓核对工作区归属，禁止按分支名猜 repo）")
    secs.append(f"- 设计稿来源：{intake.get('design_tool', '未提供')}")
    return secs


def load_matrix_csv(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def dump_contract(path, story_id, rows, answer_note=""):
    """闸门②批准后落开发契约快照（feature_baseline_contract.json）——S4 对账的唯一证据源。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"story_id": story_id, "rows": rows, "note": answer_note},
                  f, ensure_ascii=False, indent=2)
