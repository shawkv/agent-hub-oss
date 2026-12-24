"""评审包四清单单测（缺口规则表逐条触发，无网络/无 GLM）。跑法: .venv/bin/python tests/test_review_pack.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.story import review_pack as R  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


def C(cid, text, ctype="feature", priority="P1"):
    return {"clause_id": cid, "text": text, "type": ctype, "priority": priority,
            "source": {"from": "tapd_description"}, "risk_refs": [], "test_cases": []}


# ---- GAP-01 空态/异常：有 feature 无 boundary ----
g = R.detect_gaps([C("C-1", "新增收藏站点功能")])
check("GAP-01 有功能无边界条款触发", any(x["id"] == "GAP-01" for x in g))
g = R.detect_gaps([C("C-1", "新增收藏站点功能"), C("C-2", "收藏失败时提示", "boundary")])
check("GAP-01 有边界条款不触发", not any(x["id"] == "GAP-01" for x in g))

# ---- GAP-02 弱网/超时 ----
g = R.detect_gaps([C("C-1", "站点列表从接口分页拉取")])
check("GAP-02 接口条款无异常条款触发", any(x["id"] == "GAP-02" for x in g))

# ---- GAP-03 并发/重复操作 ----
g = R.detect_gaps([C("C-1", "点击提交battery-swap订单")])
check("GAP-03 状态变更无幂等触发", any(x["id"] == "GAP-03" for x in g))
g = R.detect_gaps([C("C-1", "点击提交battery-swap订单"), C("C-2", "重复点击防重", "boundary")])
check("GAP-03 有防重条款不触发", not any(x["id"] == "GAP-03" for x in g))

# ---- GAP-04 多端差异 ----
g = R.detect_gaps([C("C-1", "Android 端新增页面")])
check("GAP-04 提及单端无一致性标注触发", any(x["id"] == "GAP-04" for x in g))

# ---- GAP-05 埋点 ----
g = R.detect_gaps([C("C-1", "新增按钮入口")])
check("GAP-05 新按钮无埋点条款触发", any(x["id"] == "GAP-05" for x in g))
g = R.detect_gaps([C("C-1", "新增按钮入口"), C("C-2", "按钮曝光上报埋点", "tracking")])
check("GAP-05 有 tracking 不触发", not any(x["id"] == "GAP-05" for x in g))

# ---- GAP-06 灰度回滚 ----
g = R.detect_gaps([C("C-1", "重构battery-swap首页", priority="P0")])
check("GAP-06 P0 行为变更无 release 条款触发", any(x["id"] == "GAP-06" for x in g))

# ---- GAP-07 旧版兼容 ----
g = R.detect_gaps([C("C-1", "订单列表新增优惠券字段")])
check("GAP-07 字段变更无兼容条款触发", any(x["id"] == "GAP-07" for x in g))

# ---- GAP-08 接口契约 ----
g = R.detect_gaps([C("C-1", "新增联调接口调用")])
check("GAP-08 新接口无契约确认触发", any(x["id"] == "GAP-08" for x in g))

# ---- GAP-09 权限 ----
g = R.detect_gaps([C("C-1", "新增扫码功能")])
check("GAP-09 涉及系统能力无 permission 条款触发", any(x["id"] == "GAP-09" for x in g))

# ---- GAP-10 状态展示链路（development.md 强制门禁）----
g = R.detect_gaps([C("C-1", "订单状态标签样式调整")])
check("GAP-10 状态展示条款无上游统一逻辑触发", any(x["id"] == "GAP-10" for x in g))
g = R.detect_gaps([C("C-1", "订单状态标签样式调整"), C("C-2", "枚举扩展统一映射复用既有展示组件")])
check("GAP-10 有上游统一逻辑条款不触发", not any(x["id"] == "GAP-10" for x in g))

# ---- 规则表规模 ≥8（方案 SOT §7.2 要求）----
check("缺口规则表 ≥8 条", len(R.GAP_RULES) >= 8)

# ---- 风险清单与用例不一致 ----
c = C("C-1", "x")
c["risk_refs"] = ["lessons:private/lessons/a.md"]
check("collect_risks 汇总条款 risk_refs", R.collect_risks([c]) == [
    {"clause_id": "C-1", "lesson": "lessons:private/lessons/a.md", "question": "历史教训命中，开发前先读：lessons:private/lessons/a.md"}])
incons = R.case_inconsistencies(
    {"case_only": ["TC-9"]},
    [{"id": "TC-9", "title": "多写的用例", "expectation": "预期内容"}])
check("case_inconsistencies 列出用例无条款项", incons and incons[0]["tc_id"] == "TC-9")

# ---- 四清单渲染 ----
md = R.render_review_pack_md(
    [{"id": "GAP-01", "name": "空态/异常", "question": "q"}], [], [], [],
    "STORY-1", "标题")
check("review_pack.md 四个章节齐备", all(s in md for s in ("缺口清单", "歧义清单", "风险清单", "用例-PRD 不一致清单")))
check("每项带空答复列（产品答复）", "产品答复" in md)

print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
