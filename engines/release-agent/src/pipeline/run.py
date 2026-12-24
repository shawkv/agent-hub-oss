"""release-agent CLI 入口（模式照抄 story-agent/run.py）。

用法:
  .venv/bin/python -m src.pipeline.run --app shareapp-intl --lines ub,eco --type weekly
  .venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'
  .venv/bin/python -m src.pipeline.run --replay replays/release-ub-eco-demo.json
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
        ledger = tools.ledger_init(run_id, fx.get("release", {}).get("type", ""))
        return {"run_id": run_id, "mode": "replay", "replay": fx,
                "ledger_path": ledger}
    run_id = tools.safe_id(args.run_id or
                           f"release-{args.type or 'weekly'}-{time.strftime('%Y%m%d%H%M%S')}")
    ledger = tools.ledger_init(run_id, args.type or "")
    return {"run_id": run_id, "mode": "live", "ledger_path": ledger,
            "app": args.app or "shareapp-intl",
            "lines": [x for x in (args.lines or "").split(",") if x],
            "type": args.type or "weekly"}


def main():
    ap = argparse.ArgumentParser(prog="release-agent")
    ap.add_argument("--replay", help="回放 fixture JSON 路径（不触网/不执行真实脚本）")
    ap.add_argument("--app", default="shareapp-intl", help="应用（当前仅 shareapp-intl 海外用户端）")
    ap.add_argument("--lines", help="客户线，逗号分隔（ub,eco / generic）")
    ap.add_argument("--type", default="weekly", help="发版类型 weekly|generic|batch|hotfix")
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
        elif args.replay or args.lines or args.type:
            state0 = initial_state(args)
            run_id = state0["run_id"]
            payload = state0
        else:
            ap.print_help()
            return EXIT_ERROR

        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 60}
        try:
            result = app.invoke(payload, config)
        except Exception as e:
            print(f"❌ 运行失败: {e}", file=sys.stderr)
            return EXIT_ERROR

        if result.get("__interrupt__"):
            return _print_interrupt(result, run_id)
        return _print_done(result)


if __name__ == "__main__":
    sys.exit(main())
