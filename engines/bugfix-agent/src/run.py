"""M1 入口：python -m src.run <journey.json>
与 device-verify.py 同参同产出（screenshots/ + report.md + 退出码），用于对比验收。
"""
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, "pipeline-scripts"))

from . import adb_actions as A   # noqa: E402
from .graph import build_graph   # noqa: E402


def main():
    if len(sys.argv) != 2:
        print("用法: python -m src.run <journey.json>")
        sys.exit(2)
    t0 = time.time()
    A.inject_credentials()
    journey = json.load(open(sys.argv[1]))
    name = journey.get("name", "unnamed")
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = journey.get("output_dir") or os.path.join(SCRIPTS, "runs", f"{ts}-{name}-M1")
    os.makedirs(out_dir, exist_ok=True)

    app = build_graph()
    result = app.invoke({
        "journey": journey,
        "idx": 0,
        "out_dir": out_dir,
        "pkg": journey.get("package") or journey.get("bundle_id", ""),
    })
    verdict = result.get("verdict", "FAIL")
    print(f"\n总耗时: {time.time() - t0:.1f}s（含 OCR 预编译与逐步截图/断言）")
    sys.exit(0 if verdict == "PASS" else 1)


if __name__ == "__main__":
    main()
