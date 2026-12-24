"""条款解析与位置回验单测（无网络/无 GLM/无设备）。跑法: .venv/bin/python tests/test_prd_parser.py"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.story import prd_parser as P  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


# ---- html_to_text：保表格、保断行 ----
html = "<h2>3.2 站点列表</h2><p>站点列表为空时展示空态插画。</p><table><tr><td>状态</td><td>展示</td></tr></table>"
text = P.html_to_text(html)
check("html_to_text 保留标题与正文文本", "站点列表为空时展示空态插画" in text)
check("html_to_text 表格单元格以 | 连接", "状态 | 展示" in text)
check("html_to_text 空输入返回空串", P.html_to_text("") == "")
check("html_to_text 剥离 script/style", "hidden" not in P.html_to_text("<style>.x{}</style><p>a</p><script>hidden</script>"))

# ---- verify_anchor：空白归一化命中 / 未命中 / 过短拒收 ----
src = "站点列表为空时，展示空态插画\n与「去battery-swap」按钮。"
check("anchor 命中（跨空白/换行归一化）", P.verify_anchor("空态插画与「去battery-swap」", ("doc", src)) == "doc")
check("anchor 未命中返回 None", P.verify_anchor("完全不存在的话", ("doc", src)) is None)
check("anchor 过短(<4)拒收", P.verify_anchor("空态", ("doc", src)) is None)
check("多来源命中第二个", P.verify_anchor("产品补充口径", ("doc", src), ("comment", "产品补充口径：xxx")) == "comment")

# ---- assemble_clauses：命中入清单、未命中进待人工、inferred 直通 ----
raw = [
    {"text": "空态展示插画", "type": "boundary", "source_from": "tapd_description", "locator": "1", "anchor": "空态插画", "priority": "P0"},
    {"text": "幻觉条款", "type": "feature", "source_from": "tapd_description", "locator": "9", "anchor": "原文完全没有的锚点片段", "priority": "P1"},
    {"text": "既有行为保持现状", "type": "feature", "source_from": "inferred", "locator": "-", "anchor": "既有行为保持现状", "priority": "P2"},
]
clauses, pending = P.assemble_clauses(raw, src)
check("命中条款入清单", len(clauses) == 2)
check("未命中条款进待人工区", len(pending) == 1 and pending[0]["verify_failed"])
check("条款 ID 自增编号 C-001 起", clauses[0]["clause_id"] == "C-001")
check("inferred 条款直通不入待人工", any(c["source"]["from"] == "inferred" for c in clauses))

# ---- 风险挂载：命中 09_Lessons 或为空都合规（降级不抛异常）----
clauses2 = P.mount_risks([dict(clauses[0])], extra_keywords=("不存在的关键词xyz",))
check("mount_risks 无命中不挂 risk_refs", clauses2[0]["risk_refs"] == [])

# ---- 用例交叉核对 ----
tcases = [
    {"id": "TC-1", "title": "空态展示", "expectation": "展示空态插画"},
    {"id": "TC-2", "title": "无关用例", "expectation": "别的功能"},
]
xc = P.crosscheck(clauses, tcases, mapping_hint={"TC-1": ["C-001", "C-999"], "TC-3": ["C-999"]})
check("mapping 只保留真实存在的条款 ID", xc["mapping"]["TC-1"] == ["C-001"])
check("幻觉用例拒绝进映射，真实未映射用例归入 case_only", "TC-2" in xc["case_only"] and "TC-3" not in xc["mapping"])
check("无映射条款归入 prd_only（inferred 条款编号顺延）", "C-003" in xc["prd_only"])

# ---- TAPD 响应多形态拍平 ----
check("flatten_tcases 解 {Tcase:{}} 包装", len(P.flatten_tcases({"data": [{"Tcase": {"id": 1, "title": "x"}}]})) == 1)
check("flatten_tcases 解裸数组", len(P.flatten_tcases({"data": [{"id": 2, "expectation": "y"}]})) == 1)
check("flatten_relation_ids 取 tcase_id 并去重",
      P.flatten_relation_ids({"data": [{"tcase_id": "1"}, {"tcase_id": "1"}, {"case_id": "2"}]}) == ["1", "2"])

# ---- 人审视图渲染 ----
md = P.render_review_md(clauses, pending, xc, "演示单")
check("人审视图含待人工区", "待人工确认" in md)
check("人审视图含双侧差异", "用例无条款" in md)

# ---- dump_json 落盘 ----
with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "sub", "clauses.json")
    P.dump_json(p, {"a": 1})
    check("dump_json 自动建目录并落盘", json.load(open(p)) == {"a": 1})

# ---- 附件解析（无网络路径：_local_path + txt/md；docx 走 python-docx）----
import tempfile as _tf
with _tf.TemporaryDirectory() as td:
    txtpath = os.path.join(td, "PRD-视觉规范.txt")
    with open(txtpath, "w", encoding="utf-8") as f:
        f.write("空态插画统一使用浅灰底与主色按钮。")
    recs = P.load_attachment_texts(
        [{"name": "PRD-视觉规范.txt", "_local_path": txtpath},
         {"name": "无链接.docx"}], os.path.join(td, "att"))
    check("附件 _local_path 直读解析文本", recs[0]["text"].startswith("空态插画"))
    check("无下载链接附件显性失败不阻塞", "无下载链接字段" in recs[1]["error"])
    check("附件解析产物含 name/text/path/error 四字段", all(k in recs[0] for k in ("name", "text", "path", "error")))

# ---- assemble_clauses：附件文本作为额外锚点来源 ----
att_src = [("tapd_attachment:PRD.docx", "空态插画统一使用浅灰底与主色按钮，禁止页面内单独绘制渐变。")]
raw_att = [{"text": "空态插画浅灰底主色按钮", "type": "ui", "source_from": "tapd_attachment",
            "locator": "附件", "anchor": "空态插画统一使用浅灰底", "priority": "P0"}]
clauses_att, _ = P.assemble_clauses(raw_att, "描述里没有这句话", extra_sources=att_src)
check("附件文本命中 → tapd_attachment 条款入清单", len(clauses_att) == 1
      and clauses_att[0]["source"]["from"] == "tapd_attachment")
clauses_miss, pending_miss = P.assemble_clauses(raw_att, "描述里没有这句话")
check("不给附件来源时同条款被位置回验拒收", len(clauses_miss) == 0 and len(pending_miss) == 1)

print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
