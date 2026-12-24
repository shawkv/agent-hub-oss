"""story-agent CLI 入口（模式照抄 bugfix-agent run.py）。

用法:
  .venv/bin/python -m src.pipeline.run --story <TAPD需求单号> [--ws 10000000]
  .venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'
  .venv/bin/python -m src.pipeline.run --replay replays/story-A-demo.json
  .venv/bin/python -m src.pipeline.run --list

退出码: 0 完成 / 30 人工闸门挂起 / 1 失败。
"""
import argparse
import json
import os
import sys
import time

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import tools
from .graph import build_graph

EXIT_DONE, EXIT_INTERRUPT, EXIT_ERROR = 0, 30, 1


def _print_interrupt(result, run_id):
    intr = (result.get("__interrupt__") or [{}])[0]
    val = intr.value if hasattr(intr, "value") else intr
    print("\n⏸ 人工闸门挂起（interrupt）— run_id:", run_id)
    print(json.dumps(val, ensure_ascii=False, indent=2))
    print(f"\n恢复命令:\n  python -m src.pipeline.run --resume {run_id} --answer '<按 expect 形状的 JSON>'")
    return EXIT_INTERRUPT


def _print_done(result):
    print("\n".join(result.get("report") or [f"outcome: {result.get('outcome', '?')}"]))
    return EXIT_DONE


def initial_state(args):
    if args.replay:
        fx = json.load(open(args.replay))
        run_id = tools.safe_id(fx["run_id"])
        ledger = tools.ledger_init(run_id, fx["ticket"].get("title", ""))
        return {"run_id": run_id, "mode": "replay", "replay": fx,
                "ticket": {"id": fx["ticket"].get("id", "")},
                "ledger_path": ledger, "ws": args.ws}
    run_id = tools.safe_id(args.run_id or f"story-{args.story}-{time.strftime('%Y%m%d%H%M%S')}")
    ledger = tools.ledger_init(run_id, args.story or "")
    state = {"run_id": run_id, "mode": "live",
             "ticket": {"id": args.story}, "ledger_path": ledger, "ws": args.ws}
    if args.design_tool:
        state["design_tool"] = args.design_tool
    if args.prd_file:
        state["prd_file"] = args.prd_file
    if args.prd_url:
        state["prd_url"] = args.prd_url
    if args.repo:
        # 支持逗号分隔多目标 "repo:platform,repo:platform"（首单联调 2026-10-16：
        # managerapp-cn 同一需求跨 android+flutter 双仓，单 --repo 会漏仓）
        targets = []
        for part in str(args.repo).split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                r, p = part.split(":", 1)
                targets.append({"repo": r.strip(), "platform": p.strip()})
            else:
                targets.append({"repo": part, "platform": args.platform or "?"})
        state["targets"] = targets
    return state


def main():
    ap = argparse.ArgumentParser(prog="story-agent")
    ap.add_argument("--replay", help="回放 fixture JSON 路径（不碰网络/GLM）")
    ap.add_argument("--story", help="live 模式 TAPD 需求单 ID")
    ap.add_argument("--ws", default="10000000", help="TAPD workspace（默认 10000000）")
    ap.add_argument("--design-tool", help="UI 稿来源（lanhu|figma），S0 记录")
    ap.add_argument("--repo", help="目标仓库（如 app-repo-cn/android），缺省 S0 interrupt 确认")
    ap.add_argument("--platform", help="目标平台（android|ios|flutter），与 --repo 搭配")
    ap.add_argument("--prd-file", dest="prd_file", help="本地 PRD 文件（docx/pdf/md/txt）——TAPD 正文为外链模板时的条款输入源")
    ap.add_argument("--prd-url", dest="prd_url", help="在线 PRD 链接（钉钉/飞书/语雀/Notion 等）——自动抓成本地 Markdown，等价于 --prd-file")
    ap.add_argument("--iterate", help="S10 迭代环：关联需求 run_id")
    ap.add_argument("--bug", help="迭代 bug 单号")
    ap.add_argument("--branch", help="需求分支（迭代环合入 test 用）")
    ap.add_argument("--test-branch", default="test-android", help="目标测试分支")
    ap.add_argument("--run-id", help="live 模式指定 run_id")
    ap.add_argument("--resume", help="从 interrupt 恢复的 run_id")
    ap.add_argument("--answer", help="resume 的回答 JSON")
    ap.add_argument("--list", action="store_true", help="列出可恢复的 run")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(tools.CHECKPOINT_DB), exist_ok=True)

    if args.list:
        import sqlite3
        if os.path.exists(tools.CHECKPOINT_DB):
            rows = sqlite3.connect(tools.CHECKPOINT_DB).execute(
                "SELECT DISTINCT thread_id FROM checkpoints").fetchall()
            for (tid,) in rows:
                print(tid)
        return 0

    with SqliteSaver.from_conn_string(tools.CHECKPOINT_DB) as saver:
        if args.iterate:
            from .iterate import build_iterate_graph
            graph = build_iterate_graph()
            app = graph.compile(checkpointer=saver)
            run_id = tools.safe_id(f"iterate-{args.bug or 'na'}-{time.strftime('%Y%m%d%H%M%S')}")
            ledger = tools.ledger_init(run_id, f"iterate TAPD-{args.bug}")
            state0 = {"run_id": run_id, "mode": "replay" if args.replay else "live",
                      "story_run": args.iterate, "bug_id": args.bug or "",
                      "branch": args.branch or "", "test_branch": args.test_branch,
                      "repo": args.repo or ".", "ledger_path": ledger}
            if args.replay:
                state0["replay"] = json.load(open(args.replay))
            cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": 60}
            result = app.invoke(state0, cfg)
            if result.get("__interrupt__"):
                return _print_interrupt(result, run_id)
            return _print_done(result)
        app = build_graph().compile(checkpointer=saver)
        if args.resume:
            if not args.answer:
                print("--resume 需要 --answer '<json>'", file=sys.stderr)
                return EXIT_ERROR
            run_id = args.resume
            payload = Command(resume=json.loads(args.answer))
        elif args.replay or args.story:
            state0 = initial_state(args)
            run_id = state0["run_id"]
            payload = state0
        else:
            ap.print_help()
            return EXIT_ERROR

        os.environ["STORY_AGENT_WIRE"] = os.path.join(
            os.path.dirname(tools.ledger_init(run_id, args.story or "")), "wire.jsonl")

        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 60}
        try:
            result = app.invoke(payload, config)
        except Exception as e:
            print(f"❌ 运行失败: {e}", file=sys.stderr)
            return EXIT_ERROR

        from . import llm as _llm
        ws = _llm.wire_summary()
        if ws:
            print(f"\n📊 GLM token 累计（本 run 全部调用）: {ws}")

        if result.get("__interrupt__"):
            return _print_interrupt(result, run_id)
        return _print_done(result)


if __name__ == "__main__":
    sys.exit(main())
