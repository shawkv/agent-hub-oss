"""S10 迭代环回放验收（V2-R1）+ 探针检查单测。跑法: .venv/bin/python tests/test_iterate.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from src.pipeline import tools  # noqa: E402
from src.pipeline import probe  # noqa: E402
from src.pipeline.iterate import build_iterate_graph  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "replays", "iterate-1270036-demo.json")
tmp = tempfile.mkdtemp(prefix="story-iterate-test-")
tools.RUNS_DIR = tmp

fx = json.load(open(FIXTURE))


def run_iterate(run_id, fixture, answers):
    state0 = {"run_id": tools.safe_id(run_id), "mode": "replay", "replay": fixture,
              "story_run": fixture["story_run"], "bug_id": fixture["bug_id"],
              "branch": fixture["branch"], "test_branch": "test-android",
              "repo": ".", "ledger_path": tools.ledger_init(run_id, "iterate")}
    cfg = {"configurable": {"thread_id": state0["run_id"]}, "recursion_limit": 60}
    g = build_iterate_graph().compile(checkpointer=InMemorySaver())
    r = g.invoke(state0, cfg)
    for ans in answers:
        if not r.get("__interrupt__"):
            break
        r = g.invoke(Command(resume=ans), cfg)
    return r, state0


# ---- 正常一轮迭代 ----
r, st = run_iterate("iterate-demo-ok", fx, [{"approved": True}])
check("S10 全链路 DONE", r.get("outcome") == "DONE")
exec_cmds = [e["cmd"] for e in r.get("executed", [])]
pose = ["git -C . fetch origin",
        "git -C . checkout test-android",
        "git -C . reset --hard origin/test-android",
        "git -C . merge --no-ff android-fe-1270036/service-area-option -m merge android-fe-1270036/service-area-option into test-android for TAPD-1084985",
        "git -C . push origin test-android"]
actual = [e["cmd"] for e in r.get("executed", [])]
it = iter(actual)
check("固定姿势顺序：fetch→checkout→reset --hard origin/test-android→merge --no-ff→push（按序子序列）",
      all(c in it for c in pose) and "merge test-android" not in " ".join(actual))
import re as _re
check("merge 用 --no-ff 且无 test 反向合入形态",
      any("--no-ff" in c for c in exec_cmds) and
      not any(_re.search(r"merge.*origin/test-android", c) for c in exec_cmds))
check("Jenkins 三保障：build 落地 + versionCode + 出包 sha",
      r.get("jenkins", {}).get("build_number") == 895 and
      r.get("jenkins", {}).get("version_code") == 1140 and r.get("ancestor_ok"))
ledger = open(st["ledger_path"], encoding="utf-8").read()
check("账本含 S10 全阶段", all(s in ledger for s in
      ("S10.1", "S10.2", "S10.3", "S10.4", "S10.5", "S10.6")))

# ---- push 被红线钩子拦截 ----
fx2 = json.loads(json.dumps(fx))
fx2["git"]["git -C . push origin test-android"] = {
    "rc": 1, "out": "remote: 钩子拒绝：检测到把 origin/test-android 作为合入源的违规形态"}
r2, st2 = run_iterate("iterate-demo-hook", fx2, [{"approved": True}])
check("push 被红线钩子拒 → ABORTED 且给出处置指引",
      r2.get("outcome") == "ABORTED" and "红线钩子" in (r2.get("errors") or [""])[0])

# ---- Jenkins queue 不落地 ----
fx3 = json.loads(json.dumps(fx))
fx3["jenkins"] = {"build_number": None, "version_code": None, "sha": "", "landed": False}
r3, _ = run_iterate("iterate-demo-queue", fx3, [{"approved": True}])
check("Jenkins queue 不落地 → ABORTED（三保障之落地确认）",
      r3.get("outcome") == "ABORTED" and "未落地" in (r3.get("errors") or [""])[0])

# ---- 出包 sha 祖先链未核验 ----
fx4 = json.loads(json.dumps(fx))
fx4["jenkins"] = {"build_number": 896, "version_code": 1141, "sha": "PENDING", "landed": True}
r4, _ = run_iterate("iterate-demo-ancestor", fx4, [{"approved": True}])
check("出包 sha 缺失/PENDING → 祖先链核验 ABORTED",
      r4.get("outcome") == "ABORTED" and "祖先链" in (r4.get("errors") or [""])[0])

# ---- 探针残留检查（P1-5）----
repo = tempfile.mkdtemp(prefix="probe-repo-")
subprocess.run(["git", "init", "-q"], cwd=repo)
open(os.path.join(repo, "a.kt"), "w").write('fun x() { xLog("probe", v) }\n')
subprocess.run(["git", "add", "a.kt"], cwd=repo)
clean, findings = probe.check_staged(repo)
check("暂存区 xLog( 探针 → 检出", not clean and any("xLog(" in f for f in findings))
open(os.path.join(repo, "a.kt"), "w").write("fun x() { render(v) }\n")
subprocess.run(["git", "add", "a.kt"], cwd=repo)
clean2, findings2 = probe.check_staged(repo)
check("无探针 → 通过", clean2)
reg = probe.register(tmp, "add", "xLog(", "ServiceAreaOption.kt:88", "线宽渲染实证")
check("探针生命周期登记落盘", os.path.exists(reg))

shutil.rmtree(tmp, ignore_errors=True)
shutil.rmtree(repo, ignore_errors=True)
print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
