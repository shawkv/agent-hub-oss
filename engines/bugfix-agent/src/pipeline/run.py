"""bugfix-agent CLI 入口。

用法（在 bugfix-agent/ 目录下，用 .venv/bin/python）：
  python -m src.pipeline.run --replay replays/1081242.json      # 回放验收
  python -m src.pipeline.run --ticket <TAPD_ID> [--ws 10000000] # live 运行
  python -m src.pipeline.run --resume <run_id> --answer '<json>' # 从 interrupt 恢复
  python -m src.pipeline.run --list                              # 列出可恢复的 run

退出码：0 完成；30 等待人工闸门（interrupt）；1 运行失败。
checkpointer: SqliteSaver(~/.agents/bugfix-agent/checkpoints.sqlite)，thread_id=run_id，
进程重启后 --resume 可从断点继续，不重跑已完成节点。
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
    print(f"\n恢复命令:\n  python -m src.pipeline.run --resume {run_id} --answer '<上面 expect 形状的 JSON>'")
    return EXIT_INTERRUPT


def _print_done(result):
    print("\n✅ 运行完成")
    for line in result.get("report", []):
        print("  " + line)
    return EXIT_DONE


def initial_state(args):
    if args.replay:
        fx = json.load(open(args.replay))
        run_id = fx["run_id"]
        ledger = tools.ledger_init(run_id, fx["ticket"]["title"])
        return {"run_id": run_id, "mode": "replay", "replay": fx,
                "ledger_path": ledger,
                "ci": fx.get("ci", {"build_green": True, "regression_passed": True}),
                "precommit": fx.get("precommit", {"blockers": 0}),
                "review": fx.get("review", {"conclusion": "PASS"}), "ws": args.ws}
    run_id = args.run_id or f"live-{args.ticket}-{time.strftime('%Y%m%d%H%M%S')}"
    ledger = tools.ledger_init(run_id, args.ticket or "")
    return {"run_id": run_id, "mode": "live",
            "ticket": {"id": args.ticket}, "ledger_path": ledger, "ws": args.ws}


def main():
    ap = argparse.ArgumentParser(prog="bugfix-agent")
    ap.add_argument("--replay", help="回放 fixture JSON 路径")
    ap.add_argument("--ticket", help="live 模式 TAPD 工单 ID")
    ap.add_argument("--ws", default="10000000", help="TAPD workspace（默认 10000000）")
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
        app = build_graph().compile(checkpointer=saver)
        if args.resume:
            if not args.answer:
                print("--resume 需要 --answer '<json>'", file=sys.stderr)
                return EXIT_ERROR
            run_id = args.resume
            payload = Command(resume=json.loads(args.answer))
        elif args.replay or args.ticket:
            state0 = initial_state(args)
            run_id = state0["run_id"]
            payload = state0
        else:
            ap.print_help()
            return EXIT_ERROR

        # V6.1.1 §8.4：GLM usage 采集落 run 目录 wire.jsonl（resume 指向同一 run 目录，跨次累计）
        os.environ["BUGFIX_AGENT_WIRE"] = os.path.join(
            os.path.dirname(tools.ledger_init(run_id, args.ticket or "")), "wire.jsonl")

        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 80}
        try:
            result = app.invoke(payload, config)
        except Exception as e:                       # 显式失败，禁止吞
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
