"""e2e 资产池单元测试（无设备/无网络）。

覆盖：落点选择（basename/路径/失活跳过）/ 批量聚合口径 /
账本统计更新 / 空选 EMPTY / dry-run 不执行 / 单资产异常不中断批次。
跑法: cd engines/bugfix-agent && .venv/bin/python tests/test_e2e_assets.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import contextlib
import io

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import e2e_assets as EA                     # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


class _EnvCtx:
    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        self.saved = {k: os.environ.get(k) for k in self.kw}
        for k, v in self.kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _ledger():
    return {"version": 1, "assets": [
        {"id": "mine", "script": "tests/agent-mine.e2e.ts",
         "config": "e2e.glm.config.ts",
         "touchpoints": ["*MineFragment*", "*mine*"], "status": "active",
         "runs": 0, "passes": 0, "failures": 0},
        {"id": "daily", "script": "tests/flutter-agent.e2e.ts",
         "config": "e2e.glm.config.ts",
         "touchpoints": ["*DailyDashboard*"], "status": "active",
         "runs": 0, "passes": 0, "failures": 0},
        {"id": "old", "script": "tests/old.e2e.ts",
         "touchpoints": ["*MineFragment*"], "status": "archived",
         "runs": 0, "passes": 0, "failures": 0},
    ]}


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "e2e-assets"
        out = Path(td) / "out"
        with _EnvCtx(E2E_ASSETS_DIR=str(root)):
            EA.save_ledger(_ledger())

            # ---------- 1. 选择 ----------
            check("basename 命中 touchpoint",
                  [a["id"] for a in EA.select(["x/MineFragment.kt"])] == ["mine"])
            check("完整路径命中 touchpoint",
                  [a["id"] for a in EA.select(["/r/DailyDashboard.kt"])] == ["daily"])
            check("无匹配 → 空", EA.select(["x/Unrelated.kt"]) == [])
            check("失活资产跳过",
                  [a["id"] for a in EA.select(["x/MineFragment.kt"])] == ["mine"])

            # ---------- 1b. 按资产 id 选择 ----------
            check("按 id 精确选中",
                  [a["id"] for a in EA.select(ids=["mine"])] == ["mine"])
            check("多 id 保持账本顺序",
                  [a["id"] for a in EA.select(ids=["daily", "mine"])] == ["mine", "daily"])
            check("id + 文件合并去重",
                  [a["id"] for a in EA.select(["x/MineFragment.kt", "/r/DailyDashboard.kt"],
                                              ids=["daily"])] == ["mine", "daily"])
            check("id 命中失活资产 → 空", EA.select(ids=["old"]) == [])
            check("id 不存在 → 空", EA.select(ids=["nope"]) == [])
            check("既无 files 也无 ids → 空",
                  EA.select() == [] and EA.select(files=[], ids=[]) == [])

            # ---------- 2. 空选与 dry-run ----------
            calls = []
            old_run = EA.e2e_actions.run_journey
            EA.e2e_actions.run_journey = lambda j, o: calls.append(j["script"])
            try:
                empty = EA.replay(["x/Unrelated.kt"], out)
                check("空选 → EMPTY（不当作通过）", empty["verdict"] == "EMPTY")
                check("空选不执行", calls == [])
                check("空选无证据目录", empty["out_dir"] is None)

                dry = EA.replay(["x/MineFragment.kt"], out, dry_run=True)
                check("dry-run → DRY", dry["verdict"] == "DRY")
                check("dry-run 不执行", calls == [])
                led = EA.load_ledger()
                check("dry-run 不改账本", led["assets"][0]["runs"] == 0)
            finally:
                EA.e2e_actions.run_journey = old_run

            # ---------- 2b. 按 id 回放 ----------
            called = []
            old_run = EA.e2e_actions.run_journey
            EA.e2e_actions.run_journey = (
                lambda j, o: called.append(j["script"]) or
                {"verdict": "PASS", "asserts": 1, "fails": 0,
                 "out_dir": str(Path(o) / "ev")})
            try:
                by_id = EA.replay(ids=["mine"], out_dir=out)
                by_files = EA.replay(["x/MineFragment.kt"], out)
                missing = EA.replay(ids=["nope"], out_dir=out)
            finally:
                EA.e2e_actions.run_journey = old_run
            check("按 id 回放 → PASS", by_id["verdict"] == "PASS")
            check("按 id 回放命中脚本",
                  called[:1] == ["tests/agent-mine.e2e.ts"])
            check("按 id 与按文件选到同一资产",
                  len(called) == 2 and called[0] == called[1])
            check("id 不存在 → EMPTY", missing["verdict"] == "EMPTY")

            # ---------- 3. 全部 PASS + 账本统计 ----------
            def fake_pass(j, o):
                return {"verdict": "PASS", "asserts": 2, "fails": 0,
                        "out_dir": str(Path(o) / "ev"), "duration_s": 1.0}

            old_run = EA.e2e_actions.run_journey
            EA.e2e_actions.run_journey = fake_pass
            led_before = {a["id"]: a for a in EA.load_ledger()["assets"]}
            try:
                res = EA.replay(["x/MineFragment.kt", "/r/DailyDashboard.kt"], out)
            finally:
                EA.e2e_actions.run_journey = old_run
            check("全 PASS → 聚合 PASS", res["verdict"] == "PASS")
            check("选中 2 条资产", res["selected"] == 2)
            check("断言聚合", res["asserts"] == 4)
            check("证据目录存在", Path(res["out_dir"]).is_dir())
            led = {a["id"]: a for a in EA.load_ledger()["assets"]}
            check("账本 runs 累加",
                  led["mine"]["runs"] == led_before["mine"]["runs"] + 1
                  and led["daily"]["runs"] == led_before["daily"]["runs"] + 1)
            check("账本 passes 累加",
                  led["mine"]["passes"] == led_before["mine"]["passes"] + 1)
            check("账本 last_verdict 记录", led["daily"]["last_verdict"] == "PASS")

            # ---------- 4. 混合失败 + 单资产异常不中断 ----------
            def fake_mixed(j, o):
                if "flutter" in j["script"]:
                    raise OSError("device offline")
                return {"verdict": "FAIL", "asserts": 1, "fails": 1,
                        "out_dir": str(Path(o) / "ev")}

            old_run = EA.e2e_actions.run_journey
            EA.e2e_actions.run_journey = fake_mixed
            try:
                res = EA.replay(["x/MineFragment.kt", "/r/DailyDashboard.kt"], out)
            finally:
                EA.e2e_actions.run_journey = old_run
            check("任一失败 → 聚合 FAIL", res["verdict"] == "FAIL")
            check("异常资产也记入结果（不中断批次）", len(res["assets"]) == 2)
            check("异常资产错误显性记录",
                  any("OSError" in (a.get("error") or "") for a in res["assets"]))
            led = {a["id"]: a for a in EA.load_ledger()["assets"]}
            check("失败计入 failures", led["daily"]["failures"] == 1)

            # ---------- 5. CLI + tags / platform 精准筛选 ----------
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = EA.main(["--ids", "mine", "--dry-run", "--out", str(out)])
            payload = json.loads(buf.getvalue())
            check("CLI --ids 可用", rc == 0 and payload["assets"] == ["mine"])

            tag_led = {"version": 1, "assets": [
                {"id": "ios-only", "script": "tests/a.e2e.ts", "status": "active",
                 "touchpoints": ["*Detail*"], "tags": ["clause:TC-005", "platform:ios"]},
                {"id": "android-default", "script": "tests/b.e2e.ts", "status": "active",
                 "touchpoints": ["*Detail*"], "tags": ["clause:TC-005"]},
            ]}
            check("按 tag 筛选命中双端资产",
                  [a["id"] for a in EA.select(ledger=tag_led, tags=["clause:TC-005"])] == ["ios-only", "android-default"])
            check("按 platform=ios 过滤仅命中 iOS 资产",
                  [a["id"] for a in EA.select(ledger=tag_led, tags=["clause:TC-005"], platform="ios")] == ["ios-only"])
            check("按 platform=android 过滤默认兼容未标注平台旧资产",
                  [a["id"] for a in EA.select(ledger=tag_led, tags=["clause:TC-005"], platform="android")] == ["android-default"])
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    EA.main([])
                check("CLI 缺参报错", False)
            except SystemExit as exc:
                check("CLI 缺参报错", exc.code != 0)

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())