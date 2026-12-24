"""review_pack —— 评审四清单：缺口（规则表 ≥8 条）/ 歧义 / 风险 / 用例-PRD 不一致。

缺口规则表全部是代码判定（不依赖 LLM）；歧义来自 llm.ambiguity_check（GLM 不可用时
如实标注「未检测」而非编造）。每项带：编号、问题、依据、产品/测试答复列（空）。
"""

GAP_RULES = [
    {"id": "GAP-01", "name": "空态/异常", "trigger": "存在 feature/ui 类页面条款，但无任何 boundary 条款",
     "check": lambda c: any(x["type"] in ("feature", "ui") for x in c) and not any(x["type"] == "boundary" for x in c)},
    {"id": "GAP-02", "name": "弱网/超时", "trigger": "存在接口调用类条款（text 含 接口/请求/拉取/上报/同步），但无对应异常/boundary 条款",
     "check": lambda c: any(_kw(x, ("接口", "请求", "拉取", "上报", "同步")) for x in c if x["type"] == "feature")
                        and not any(x["type"] == "boundary" for x in c)},
    {"id": "GAP-03", "name": "并发/重复操作", "trigger": "存在状态变更类条款（text 含 提交/下单/申请/支付/battery-swap），但无幂等/防重条款",
     "check": lambda c: any(_kw(x, ("提交", "下单", "申请", "支付", "battery-swap")) for x in c if x["type"] == "feature")
                        and not any(_kw(x, ("幂等", "重复", "防重", "防抖")) for x in c)},
    {"id": "GAP-04", "name": "多端差异", "trigger": "需求涉及 iOS/Android/Flutter 任一端，但无多端一致性标注条款",
     "check": lambda c: _mentions_platform(c) and not any(_kw(x, ("双端", "多端", "双仓", "两端", "一致")) for x in c)},
    {"id": "GAP-05", "name": "埋点", "trigger": "新增页面/按钮条款存在，但无 tracking 类条款",
     "check": lambda c: any(x["type"] in ("feature", "ui") for x in c) and not any(x["type"] == "tracking" for x in c)},
    {"id": "GAP-06", "name": "灰度回滚", "trigger": "条款涉及行为变更但无 release 类条款（灰度/回滚/开关）",
     "check": lambda c: any(x["priority"] == "P0" for x in c) and not any(x["type"] == "release" for x in c)},
    {"id": "GAP-07", "name": "旧版兼容", "trigger": "条款涉及数据结构/接口字段变更（text 含 字段/结构/迁移/缓存），但无兼容条款",
     "check": lambda c: any(_kw(x, ("字段", "数据结构", "迁移", "缓存")) for x in c)
                        and not any(_kw(x, ("兼容", "旧版", "老版本", "降级")) for x in c)},
    {"id": "GAP-08", "name": "接口契约", "trigger": "条款依赖新接口（text 含 接口/联调）但无接口文档确认 → 「契约何时给？字段在哪确认？」",
     "check": lambda c: any(_kw(x, ("接口", "联调")) for x in c)
                        and not any(_kw(x, ("接口文档", "契约", "Swagger", "Postman")) for x in c)},
    {"id": "GAP-09", "name": "权限", "trigger": "条款涉及相机/扫码/定位/通知/存储等系统能力，但无 permission 类条款",
     "check": lambda c: any(_kw(x, ("相机", "扫码", "定位", "通知", "相册", "存储", "蓝牙", "麦克风", "剪贴板")) for x in c)
                        and not any(x["type"] == "permission" for x in c)},
    {"id": "GAP-10", "name": "状态展示链路", "trigger": "存在状态展示类条款（状态/标签/展示文案），但无条款提及以上游统一逻辑"
     " —— 按 development.md 追踪「数据模型→枚举→映射→统一展示→页面入口」链路，优先扩展最上游统一逻辑",
     "check": lambda c: any(_kw(x, ("状态", "标签", "展示文案")) for x in c)
                        and not any(_kw(x, ("统一", "上游", "枚举扩展", "复用")) for x in c)},
]


def _kw(clause, words):
    return any(w in clause["text"] for w in words)


def _mentions_platform(clauses):
    return any(_kw(c, ("iOS", "Android", "Flutter")) for c in clauses)


def detect_gaps(clauses):
    """缺口规则表：命中返回 [{id, name, question}]——「该有的条款类型是否缺席」。"""
    out = []
    for rule in GAP_RULES:
        try:
            if rule["check"](clauses):
                out.append({"id": rule["id"], "name": rule["name"],
                            "question": rule["trigger"] + " —— 请产品确认是否需要补充条款"})
        except Exception:
            continue
    return out


def collect_risks(clauses):
    """风险清单：条款 risk_refs 汇总（来自 09_Lessons 检索命中）。"""
    out = []
    for c in clauses:
        for r in c.get("risk_refs", []):
            out.append({"clause_id": c["clause_id"], "lesson": r,
                        "question": f"历史教训命中，开发前先读：{r}"})
    return out


def case_inconsistencies(crosscheck_result, tcases):
    """用例-PRD 不一致清单：case_only（用例有 PRD 无）逐条列出请产品/测试确认。"""
    tc_map = {str(t.get("id", t.get("ID", ""))): t for t in tcases}
    out = []
    for tc_id in crosscheck_result.get("case_only", []):
        t = tc_map.get(tc_id, {})
        out.append({"tc_id": tc_id, "title": t.get("title", ""),
                    "expectation": (t.get("expectation") or "")[:120],
                    "question": "PRD 无对应条款：PRD 缺口还是用例多写？请确认"})
    return out


def render_review_pack_md(gaps, ambiguities, risks, inconsistencies, story_id, title=""):
    L = [f"# 评审包 — {story_id} {title}", "",
         "四清单齐备才是完整评审输入；每项需产品/测试答复后回填成正式条款（来源标 oral）。", ""]

    L.append("## 一、缺口清单（规则表机械判定）")
    L.append("")
    L.append("| 编号 | 规则 | 问题 | 产品答复 |")
    L.append("|---|---|---|---|")
    for g in gaps:
        L.append(f"| {g['id']} | {g['name']} | {g['question']} |  |")
    if not gaps:
        L.append("| - | - | 无缺口规则命中 |  |")
    L.append("")

    L.append("## 二、歧义清单（两种合理解读）")
    L.append("")
    L.append("| 条款 | 解读A | 解读B | 影响 | 产品答复 |")
    L.append("|---|---|---|---|---|")
    for a in ambiguities:
        r = a.get("readings", ["", ""])
        L.append(f"| {a['clause_id']} | {r[0] if len(r) > 0 else ''} | {r[1] if len(r) > 1 else ''} "
                 f"| {a.get('why', '')} |  |")
    if not ambiguities:
        L.append("| - | - | - | 未检测到歧义（或 GLM 不可用未检测，已如实标注） |  |")
    L.append("")

    L.append("## 三、风险清单（历史教训命中）")
    L.append("")
    L.append("| 条款 | 命中教训 | 答复 |")
    L.append("|---|---|---|")
    for r in risks:
        L.append(f"| {r['clause_id']} | {r['lesson']} |  |")
    if not risks:
        L.append("| - | - | 无命中 |  |")
    L.append("")

    L.append("## 四、用例-PRD 不一致清单")
    L.append("")
    L.append("| 用例 | 标题 | 预期（截断） | 答复 |")
    L.append("|---|---|---|---|")
    for i in inconsistencies:
        L.append(f"| {i['tc_id']} | {i['title']} | {i['expectation']} |  |")
    if not inconsistencies:
        L.append("| - | - | - | 无不一致（或本单无关联用例） |  |")
    return "\n".join(L) + "\n"
