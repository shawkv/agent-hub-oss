"""release-agent 管线级回放验收（in-process，不触网/不执行真实脚本）。
跑法: .venv/bin/python tests/test_pipeline.py"""
import json
import os
import shutil
import sys
import tempfile

os.environ.pop("GLM_API_KEY", None)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from src.pipeline import tools  # noqa: E402
from src.pipeline.graph import build_graph  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "replays", "release-ub-eco-demo.json")

tmp = tempfile.mkdtemp(prefix="release-agent-test-")
tools.RUNS_DIR = tmp

fx = json.load(open(FIXTURE))
state0 = {"run_id": fx["run_id"], "mode": "replay", "replay": fx,
          "ledger_path": tools.ledger_init(fx["run_id"], "weekly")}
run_dir = os.path.dirname(state0["ledger_path"])
cfg = {"configurable": {"thread_id": fx["run_id"]}, "recursion_limit": 60}

app = build_graph().compile(checkpointer=InMemorySaver())
r = app.invoke(state0, cfg)

# ---- 闸门① 发版总闸 ----
intr = (r.get("__interrupt__") or [{}])[0]
val = getattr(intr, "value", intr) or {}
check("挂起在闸门①（gate1_release_authority）",
      val.get("gate") == 1 and val.get("code") == "gate1_release_authority")

r = app.invoke(Command(resume={"approved": True, "lines": ["ub", "eco"],
                               "note": "本周例行"}), cfg)
intr = (r.get("__interrupt__") or [{}])[0]
val = getattr(intr, "value", intr) or {}
check("闸门①批准后连跑到闸门②（上传放行）", val.get("gate") == 2)
check("R1-R4 阶段账本齐备",
      all(s in open(state0["ledger_path"], encoding="utf-8").read()
          for s in ("R1 前置校验", "R2 版本管理", "R3 构建验证", "R4 产物闸门")))
check("构建/版本输出留存落盘",
      os.path.exists(os.path.join(run_dir, "p3-build.log")) and
      os.path.exists(os.path.join(run_dir, "p12-output.log")))
check("产物清单 + sha256 落盘", os.path.exists(os.path.join(run_dir, "artifacts.json")))

# ---- 闸门②：缺双语 notes 也要拦（checks 守卫在 upload 节点）----
r = app.invoke(Command(resume={"approved": True, "mode": "upload", "notes": {}}), cfg)
check("闸门②批准但缺双语 notes → 上传被守卫拦截（ABORTED）", r.get("outcome") == "ABORTED")

# ---- 正常路径（新 run）----
state_b = {"run_id": "replay-release-ub-eco-demo-ok", "mode": "replay", "replay": fx,
           "ledger_path": tools.ledger_init("replay-release-ub-eco-demo-ok", "weekly")}
cfg_b = {"configurable": {"thread_id": state_b["run_id"]}, "recursion_limit": 60}
app.invoke(state_b, cfg_b)
r = app.invoke(Command(resume={"approved": True, "note": "例行"}), cfg_b)
r = app.invoke(Command(resume={"approved": True, "mode": "upload",
                               "notes": {"mn-MN": "Шинэ хувилбар", "en-US": "weekly release"}}), cfg_b)
check("闸门②批准 + 双语 notes → DONE", r.get("outcome") == "DONE")
check("notes.json 落盘（供 --notes-json）",
      os.path.exists(os.path.join(os.path.dirname(state_b["ledger_path"]), "notes.json")))
ledger = open(state_b["ledger_path"], encoding="utf-8").read()
check("账本含全部阶段与闸门", all(s in ledger for s in
      ("R0 发版分诊", "闸门①", "R1 前置校验", "R2 版本管理", "R3 构建验证",
       "R4 产物闸门", "闸门② 上传放行", "R5 上传", "R6 上传复核", "最终结论")))

# ---- 闸门①否决路径 ----
state_c = {"run_id": "replay-release-abort", "mode": "replay", "replay": fx,
           "ledger_path": tools.ledger_init("replay-release-abort", "weekly")}
cfg_c = {"configurable": {"thread_id": state_c["run_id"]}, "recursion_limit": 60}
app.invoke(state_c, cfg_c)
r = app.invoke(Command(resume={"approved": False, "note": "本周不发"}), cfg_c)
check("闸门①否决 → ABORTED 且经 report 节点落终态账本",
      r.get("outcome") == "ABORTED" and r.get("stage") == "R7"
      and "最终结论" in open(state_c["ledger_path"], encoding="utf-8").read())

# ---- 防穿透回归①：R1 前置校验失败绝不穿透到 R2 版本顺延 ----
fx_p0_fail = json.loads(json.dumps(fx))
fx_p0_fail["phase_results"]["p0"] = {"rc": 1, "output_tail": "git fetch failed"}
state_d = {"run_id": "replay-release-p0-fail", "mode": "replay", "replay": fx_p0_fail,
           "ledger_path": tools.ledger_init("replay-release-p0-fail", "weekly")}
cfg_d = {"configurable": {"thread_id": state_d["run_id"]}, "recursion_limit": 60}
app.invoke(state_d, cfg_d)
r = app.invoke(Command(resume={"approved": True, "note": "试跑"}), cfg_d)
ledger_d = open(state_d["ledger_path"], encoding="utf-8").read()
check("R1 前置失败 → ABORTED 且短路直达 R7（不穿透 R2 版本顺延）",
      r.get("outcome") == "ABORTED" and "R2 版本管理" not in ledger_d and "最终结论" in ledger_d)

# ---- 防穿透回归②：闸门③（新鲜度阻断）否决绝不穿透到 R2 版本顺延 ----
fx_fresh = json.loads(json.dumps(fx))
fx_fresh["phase_results"]["p0"] = {"rc": 2, "output_tail": "MR freshness check failed"}
state_e = {"run_id": "replay-release-fresh-deny", "mode": "replay", "replay": fx_fresh,
           "ledger_path": tools.ledger_init("replay-release-fresh-deny", "weekly")}
cfg_e = {"configurable": {"thread_id": state_e["run_id"]}, "recursion_limit": 60}
app.invoke(state_e, cfg_e)
r = app.invoke(Command(resume={"approved": True, "note": "继续"}), cfg_e)
intr_e = (r.get("__interrupt__") or [{}])[0]
val_e = getattr(intr_e, "value", intr_e) or {}
check("新鲜度阻断触发闸门③", val_e.get("gate") == 3)
r = app.invoke(Command(resume={"approved": False, "reason": "本周暂缓"}), cfg_e)
ledger_e = open(state_e["ledger_path"], encoding="utf-8").read()
check("闸门③否决 → ABORTED 且不穿透 R2 版本顺延",
      r.get("outcome") == "ABORTED" and "R2 版本管理" not in ledger_e and "最终结论" in ledger_e)

# ---- 防穿透回归③：R3 构建失败绝不进入闸门②上传放行 ----
fx_build_fail = json.loads(json.dumps(fx))
fx_build_fail["phase_results"]["p3"] = {"rc": 1, "output_tail": "16KB alignment check failed"}
state_f = {"run_id": "replay-release-build-fail", "mode": "replay", "replay": fx_build_fail,
           "ledger_path": tools.ledger_init("replay-release-build-fail", "weekly")}
cfg_f = {"configurable": {"thread_id": state_f["run_id"]}, "recursion_limit": 60}
app.invoke(state_f, cfg_f)
r = app.invoke(Command(resume={"approved": True, "note": "继续"}), cfg_f)
ledger_f = open(state_f["ledger_path"], encoding="utf-8").read()
check("R3 构建失败 → ABORTED 且不进入 R4/闸门②",
      r.get("outcome") == "ABORTED" and not r.get("__interrupt__")
      and "R4 产物闸门" not in ledger_f and "最终结论" in ledger_f)

shutil.rmtree(tmp, ignore_errors=True)
print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
