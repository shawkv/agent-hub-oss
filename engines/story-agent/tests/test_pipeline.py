"""管线级回放验收（in-process，不碰网络/GLM/设备）：S0→S3 两闸门全序列 + ABORT 路径。
跑法: .venv/bin/python tests/test_pipeline.py"""
import json
import os
import shutil
import sys
import tempfile

os.environ.pop("GLM_API_KEY", None)          # 强制无 GLM，保证确定性

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from src.pipeline import tools  # noqa: E402
from src.pipeline.graph import build_graph  # noqa: E402
from src.pipeline.nodes import _lexical_mapping  # noqa: E402
from src.story import checklist_matrix as M  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "replays", "story-A-demo.json")

# ---- 中文二元组词面映射：语义相近用例应命中，无关用例不命中 ----
_tcases = [
    {"id": "TC-1", "title": "站点列表空态展示",
     "expectation": "站点列表为空时展示空态插画与去battery-swap按钮", "precondition": ""},
    {"id": "TC-2", "title": "扫码battery-swap流程", "expectation": "扫码后进入battery-swap工单页", "precondition": ""},
]
_clauses = [
    {"clause_id": "C-001", "text": "站点列表为空时展示空态插画与「去battery-swap」按钮"},
    {"clause_id": "C-002", "text": "battery-swap首页曝光时上报埋点 sw_home_show"},
]
_m = _lexical_mapping(_clauses, _tcases)
check("词面映射：中文相近用例命中条款", _m.get("TC-1") == ["C-001"])
check("词面映射：无关用例不命中（宁缺勿错配）", "TC-2" not in _m)

# ---- 方案骨架强制小节（lesson 2026-08-17 + development.md 门禁）----
_skel_ui = M.default_plan_skeleton(
    [{"type": "ui", "text": "空态视觉", "clause_id": "C-1"}], {})
check("方案骨架：UI 小节含切图纪律（禁代码重绘渐变/装饰）", any("切图纪律" in s and "重绘" in s for s in _skel_ui))
_skel_st = M.default_plan_skeleton(
    [{"type": "feature", "text": "订单状态标签样式调整", "clause_id": "C-1"}], {})
check("方案骨架：状态展示条款触发链路追踪小节（模型→枚举→映射→展示→入口）",
      any("状态展示链路追踪" in s for s in _skel_st))
check("方案骨架：targets 写入目标仓库行",
      "app-repo-cn/android" in "\n".join(
          M.default_plan_skeleton([{"type": "feature", "text": "x", "clause_id": "C-1"}],
                                  {"targets": [{"repo": "app-repo-cn/android", "platform": "android"}]})))

# 账本/产物落临时目录（不污染 98_Reports）
tmp = tempfile.mkdtemp(prefix="story-agent-test-")
tools.RUNS_DIR = tmp
os.environ["STORY_AGENT_WIRE"] = os.path.join(tmp, "wire.jsonl")

fx = json.load(open(FIXTURE))
state0 = {"run_id": fx["run_id"], "mode": "replay", "replay": fx,
          "ticket": {"id": fx["ticket"]["id"]},
          "ledger_path": tools.ledger_init(fx["run_id"], fx["ticket"]["title"]),
          "ws": "10000000"}
run_dir = os.path.dirname(state0["ledger_path"])
cfg = {"configurable": {"thread_id": fx["run_id"]}, "recursion_limit": 60}

app = build_graph().compile(checkpointer=InMemorySaver())
r = app.invoke(state0, cfg)

# ---- 闸门①：条款基线 ----
intr = (r.get("__interrupt__") or [{}])[0]
val = getattr(intr, "value", intr) or {}
check("挂起在闸门①（gate=1, code=gate1_clause_baseline）",
      val.get("gate") == 1 and val.get("code") == "gate1_clause_baseline")
check("S1 产物已落盘（clauses.json + clauses_review.md + intake.json）",
      all(os.path.exists(os.path.join(run_dir, f)) for f in
          ("intake.json", "clauses.json", "clauses_review.md")))
cj = json.load(open(os.path.join(run_dir, "clauses.json")))
check("位置回验真实执行：拒收条款进待人工区", len(cj["pending_manual"]) == 1)
check("条款无用例/用例无条款双侧差异产出",
      len(cj["crosscheck"]["prd_only"]) >= 1 and len(cj["crosscheck"]["case_only"]) >= 1)

r = app.invoke(Command(resume={"approved": True, "drop": [], "edit": [],
                               "adopt": [], "note": "回放验收人审通过"}), cfg)
intr = (r.get("__interrupt__") or [{}])[0]
val = getattr(intr, "value", intr) or {}
check("闸门① 批准后推进到评审确认（code=review_feedback）",
      val.get("code") == "review_feedback")
check("评审包 review_pack.md 已落盘且含四清单",
      os.path.exists(os.path.join(run_dir, "review_pack.md")) and
      "缺口清单" in open(os.path.join(run_dir, "review_pack.md"), encoding="utf-8").read())

# ---- 评审确认：先 sent=false 挂起一次，再回填反馈收齐 ----
r = app.invoke(Command(resume={"sent": False, "feedback": []}), cfg)
check("sent=false 再次挂起（interrupt 循环生效）", bool(r.get("__interrupt__")))
r = app.invoke(Command(resume={"sent": True, "feedback": [
    {"text": "空态插画使用最新视觉稿", "locator": "评论#1"}]}), cfg)
intr = (r.get("__interrupt__") or [{}])[0]
val = getattr(intr, "value", intr) or {}
check("反馈收齐后推进到闸门②（gate=2）", val.get("gate") == 2)
check("oral 条款回捞入清单且可溯源",
      any(c["source"]["from"] == "oral" for c in json.load(open(os.path.join(run_dir, "clauses.json")))["clauses"]))

check("功能点基线产物落盘（feature_baseline.md + matrix.csv）",
      all(os.path.exists(os.path.join(run_dir, f)) for f in ("feature_baseline.md", "matrix.csv")))
check("无关联用例条款标 self_generated",
      "self_generated" in open(os.path.join(run_dir, "matrix.csv"), encoding="utf-8").read())
check("矩阵含 repo 列且来自 S0 归属确认", "app-repo-cn/android" in
      open(os.path.join(run_dir, "matrix.csv"), encoding="utf-8-sig").read())
check("附件来源条款（tapd_attachment）通过位置回验入清单",
      any(c["source"]["from"] == "tapd_attachment" for c in json.load(open(os.path.join(run_dir, "clauses.json")))["clauses"]))
check("方案骨架含切图纪律小节", "切图纪律" in
      open(os.path.join(run_dir, "feature_baseline.md"), encoding="utf-8").read())

# ---- 闸门②：批准 = 开发契约生效 ----
r = app.invoke(Command(resume={"approved": True, "note": "回放验收批准",
                               "rows": {}}), cfg)
check("闸门②批准后 DONE 收敛", r.get("outcome") == "DONE")
check("开发契约快照落盘", os.path.exists(os.path.join(run_dir, "feature_baseline_contract.json")))
contract = json.load(open(os.path.join(run_dir, "feature_baseline_contract.json")))
check("契约行数 = 最终条款数（1 oral 回捞并入）",
      len(contract["rows"]) == len(cj["clauses"]) + 1)
ledger = open(state0["ledger_path"], encoding="utf-8").read()
check("账本含全部阶段节", all(s in ledger for s in
      ("S0 输入分诊", "S1 条款解析", "闸门① 条款基线", "S2 评审包", "S2 评审确认",
       "S3 功能点基线", "闸门② 功能点基线", "最终结论")))

# ---- ABORT 路径：闸门①否决 ----
state_b = dict(state0, run_id="replay-story-A-demo-abort")
cfg_b = {"configurable": {"thread_id": state_b["run_id"]}, "recursion_limit": 60}
state_b["ledger_path"] = tools.ledger_init(state_b["run_id"], fx["ticket"]["title"])
app.invoke(state_b, cfg_b)
rb = app.invoke(Command(resume={"approved": False, "note": "否决"}), cfg_b)
check("闸门①否决 → ABORTED 收敛", rb.get("outcome") == "ABORTED")

shutil.rmtree(tmp, ignore_errors=True)
print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
