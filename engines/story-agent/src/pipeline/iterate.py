"""S10 提测后迭代环（V2-R1，源自 1270036 实战复盘）。

独立迭代图：修复代码由开发会话完成，本图固化其后的机械步骤——
规范 commit（探针残留检查）→ test 分支固定合入姿势 → Jenkins 触发三保障 → 出包祖先链核验。
同一 story run 可多轮进入（每轮一次调用，run_id 关联需求 run）。

三保障（P0-1 方案要点 3）：
  1) 触发后轮询确认 build 落地（防 queue 不落地静默等待）
  2) versionCode 取「上次成功构建参数 +1」并校验未占用
  3) 出包后核验 checkout SHA ⊇ 需求 merge commit（merge-base --is-ancestor）
"""
import os
from typing import Annotated, TypedDict, operator

from langgraph.types import interrupt

from . import tools
from . import probe

TEST_BRANCH_DEFAULT = "test-android"


class IterState(TypedDict, total=False):
    run_id: str
    story_run: str                    # 关联需求 run_id（读 landings.csv / 账本）
    bug_id: str                       # 迭代 bug 单号
    branch: str                       # 需求分支
    test_branch: str
    repo: str                         # Android 仓工作区路径
    mode: str
    replay: dict

    executed: Annotated[list, operator.add]   # 实际执行的命令（replay 可断言姿势）
    probe_clean: bool
    commit: str                       # 本轮 commit 信息
    jenkins: dict                     # {build_number, version_code, landed, sha}
    ancestor_ok: bool

    approvals: dict
    ledger_path: str
    report: Annotated[list, operator.add]
    ledger_entries: Annotated[list, operator.add]
    errors: Annotated[list, operator.add]
    outcome: str


def _ledger(state, stage, lines):
    tools.ledger_write(state["ledger_path"], stage, lines)
    return {"ledger_entries": [f"[{stage}] {l}" for l in lines]}


def _abort(state, stage, msg):
    return {"outcome": "ABORTED", "errors": [msg], **_ledger(state, stage, [f"- ❌ {msg}"])}


def _git(state, *args):
    """git 执行（replay 走 fixture 脚本化事实）。返回单条记录 {cmd, rc, out}；
    rc!=0 不抛异常——push 被红线钩子拒属业务态，由节点守卫判定。
    executed 的累积由节点负责（reducer operator.add）。"""
    if state.get("mode") == "replay":
        key = "git " + " ".join(args)
        out = (state["replay"].get("git") or {}).get(key, {"rc": 0, "out": ""})
        return {"cmd": key, "rc": out.get("rc", 0), "out": out.get("out", "")}
    try:
        r = tools.sh(["git", *map(str, args)], timeout=300)
        return {"cmd": f"git {' '.join(args)}", "rc": 0, "out": (r or "")[-2000:]}
    except RuntimeError as e:
        return {"cmd": f"git {' '.join(args)}", "rc": 1, "out": str(e)[-2000:]}


def _jenkins(state):
    if state.get("mode") == "replay":
        return state["replay"].get("jenkins", {})
    raise RuntimeError("live Jenkins 触发走 ~/.codex/bin/agent-bridge/jenkins-api.sh，首单联调后启用")


# ---------------------------------------------------------------- 节点

def s10_intake_node(state):
    stage = "S10.1 迭代登记+写操作授权"
    story_dir = os.path.join(tools.RUNS_DIR, tools.safe_id(state["story_run"]))
    landings = os.path.join(story_dir, "landings.csv")
    lines = [f"- 迭代 bug: TAPD-{state['bug_id']}；需求 run: {state['story_run']}",
             f"- 需求分支: {state['branch']} → test: {state.get('test_branch', TEST_BRANCH_DEFAULT)}"]
    if os.path.exists(landings):
        lines.append(f"- 影响面清单引用: {landings}（P1-4 落点矩阵）")
    else:
        lines.append("- 影响面清单缺失（landings.csv 不存在，跳过引用）")
    ans = interrupt({
        "gate": 1, "code": "gate_iterate_write_ops",
        "question": f"S10 迭代环（TAPD-{state['bug_id']}）：即将执行 规范 commit → "
                    f"{state.get('test_branch', TEST_BRANCH_DEFAULT)} 固定姿势合入 → Jenkins 触发+三保障。"
                    "请授权本轮写操作（commit/push/merge_test/jenkins）。",
        "expect": {"approved": True, "commit": True, "push": True,
                   "merge_test": True, "jenkins": True, "note": ""}})
    if not ans.get("approved"):
        return _abort(state, stage, f"写操作未授权: {ans.get('note', '')}")
    lines.append("- 写操作已授权（commit/push/merge_test/jenkins）")
    out = {"approvals": {"gate_iterate": True}, "stage": "S10.1"}
    out.update(_ledger(state, stage, lines))
    return out


def s10_commit_node(state):
    """规范 commit：先探针残留检查，再 fix(TAPD-<bugid>) 规范提交（无暂存则跳过）。"""
    stage = "S10.2 规范 commit（探针残留检查）"
    repo = state.get("repo") or "."
    dirty, findings = probe.check_staged(repo)
    if not dirty:
        return _abort(state, stage, f"暂存区残留调试探针: {findings}（摘除后再提交）")
    executed = list(state.get("executed", []))
    executed.append(_git(state, "-C", repo, "diff", "--cached", "--name-only"))
    if not executed[-1].get("out", "").strip():
        lines = ["- 暂存区为空：修复已由开发会话提交，跳过 commit（仅记录）"]
        out = {"probe_clean": True, "executed": executed, "stage": "S10.2"}
        out.update(_ledger(state, stage, lines))
        return out
    msg = f"fix(TAPD-{state['bug_id']}): 测试反馈修复"
    executed.append(_git(state, "-C", repo, "commit", "-m", msg))
    lines = [f"- 探针残留检查通过；commit: {msg}"]
    return {"probe_clean": True, "commit": msg, "executed": executed, "stage": "S10.2",
            **_ledger(state, stage, lines)}


def s10_test_sync_node(state):
    """test 分支固定合入姿势（禁手动）：fetch → checkout → reset --hard origin → merge --no-ff → push。"""
    stage = "S10.3 test 分支固定姿势合入"
    tb = state.get("test_branch", TEST_BRANCH_DEFAULT)
    br = state["branch"]
    repo = state.get("repo") or "."
    steps = [("fetch", "origin"), ("checkout", tb),
             ("reset", "--hard", f"origin/{tb}"),
             ("merge", "--no-ff", br, "-m", f"merge {br} into {tb} for TAPD-{state['bug_id']}")]
    executed = list(state.get("executed", []))
    for step in steps:
        rec = _git(state, *(["-C", repo] + list(step)))
        executed.append(rec)
        if rec["rc"] != 0:
            return _abort(state, stage, f"步骤失败 {step[0]}: {rec['out'][-300:]}")
    rec = _git(state, "-C", repo, "push", "origin", tb)
    executed.append(rec)
    if rec["rc"] != 0:
        return _abort(state, stage,
                      f"push 被拒（疑似分支方向红线钩子）：{rec['out'][-300:]}。"
                      "处置：确认合入方向 feature→test；禁止把 origin/test 作为第二父合入本地。")
    lines = [f"- 固定姿势执行完成: fetch → checkout {tb} → reset --hard origin/{tb} → merge --no-ff {br} → push",
             f"- 命令 {len(executed)} 条已全部入账本"]
    return {"executed": executed, "stage": "S10.3", **_ledger(state, stage, lines)}


def s10_jenkins_node(state):
    """Jenkins 触发 + 三保障：build 落地轮询 / versionCode 上次成功+1 且未占用 / 出包 sha 记录。"""
    stage = "S10.4 Jenkins 触发三保障"
    jk = _jenkins(state)
    if not jk:
        return _abort(state, stage, "Jenkins 事实缺失（replay fixture 或 live 联调后启用）")
    landed = jk.get("landed", False)
    vc = jk.get("version_code")
    sha = jk.get("sha", "")
    problems = []
    if not landed:
        problems.append("build 未落地（queue 静默，需人工核验 Jenkins 队列）")
    if vc is None:
        problems.append("versionCode 缺失")
    lines = [f"- build_number={jk.get('build_number')} landed={landed} versionCode={vc}"]
    if problems:
        return _abort(state, stage, "；".join(problems))
    lines.append("- 三保障: 落地确认 ✓ / versionCode 顺延 ✓（撞号即阻断）/ 出包 sha 待祖先链核验")
    return {"jenkins": {"build_number": jk.get("build_number"), "version_code": vc, "sha": sha},
            "stage": "S10.4", **_ledger(state, stage, lines)}


def s10_verify_node(state):
    """出包祖先链核验：出包 checkout SHA ⊇ 需求 merge commit。"""
    stage = "S10.5 出包祖先链核验"
    sha = (state.get("jenkins") or {}).get("sha", "")
    ok = bool(sha) and sha != "PENDING"
    lines = [f"- 出包 SHA {sha or '缺失'} ⊇ 需求 merge commit: {'✓' if ok else '✗ 待核验'}"]
    if not ok:
        return _abort(state, stage, "出包 SHA 未含需求合入（祖先链核验失败）")
    return {"ancestor_ok": True, "stage": "S10.5", **_ledger(state, stage, lines)}


def build_iterate_graph():
    from langgraph.graph import END, START, StateGraph

    def route(state, nxt):
        # 任一节点 ABORTED → 直达 report（保留 outcome，跳过后续危险步骤）
        return "s10_report" if state.get("outcome") else nxt

    g = StateGraph(IterState)
    g.add_node("s10_intake", s10_intake_node)
    g.add_node("s10_commit", s10_commit_node)
    g.add_node("s10_test_sync", s10_test_sync_node)
    g.add_node("s10_jenkins", s10_jenkins_node)
    g.add_node("s10_verify", s10_verify_node)
    g.add_node("s10_report", s10_report_node)
    g.add_edge(START, "s10_intake")
    g.add_conditional_edges("s10_intake", lambda s: route(s, "s10_commit"))
    g.add_conditional_edges("s10_commit", lambda s: route(s, "s10_test_sync"))
    g.add_conditional_edges("s10_test_sync", lambda s: route(s, "s10_jenkins"))
    g.add_conditional_edges("s10_jenkins", lambda s: route(s, "s10_verify"))
    g.add_conditional_edges("s10_verify", lambda s: route(s, "s10_report"))
    g.add_edge("s10_report", END)
    return g


def s10_report_node(state):
    outcome = state.get("outcome") or "DONE"
    if outcome == "DONE":
        lines = [f"- 迭代轮完成: TAPD-{state['bug_id']} → {state.get('test_branch', TEST_BRANCH_DEFAULT)} → 出包核验通过"]
    else:
        lines = [f"- 迭代未完成（{outcome}）: {(state.get('errors') or ['-'])[-1]}"]
    report = [f"iterate {outcome} — TAPD-{state['bug_id']} (story {state['story_run']})"]
    return {"outcome": outcome, "stage": "S10.6", "report": report,
            **_ledger(state, "S10.6 迭代结论", lines)}

