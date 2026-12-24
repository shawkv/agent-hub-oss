"""e2e 后端单元测试（无模拟器/无网络/无 e2e 安装依赖）。

覆盖：可用性判定 / 命令解析 / journey 契约校验 / report.json 口径映射 /
证据落盘 / 超时与退出码的显性失败。
跑法: cd engines/bugfix-agent && .venv/bin/python tests/test_e2e_backend.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import e2e_actions as EA                     # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


class _EnvCtx:
    """临时环境变量上下文（退出恢复原值）。"""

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


def _report(status="passed", step_status="passed"):
    return {
        "schemaVersion": 1,
        "run": {
            "status": status,
            "exitCode": 0 if status == "passed" else 1,
            "results": [
                {"kind": "test",
                 "status": "passed" if status == "passed" else "failed",
                 "attempts": [{"status": status, "steps": [
                     {"kind": "locator", "status": "passed"},
                     {"kind": "assertion", "status": step_status},
                     {"kind": "agent", "status": step_status},
                 ]}]},
                {"kind": "test", "status": "skipped", "attempts": []},
            ],
        },
    }


def _fake_run(report, rc=0):
    def run(cmd, **kw):
        proj = Path(kw["cwd"])
        (proj / ".e2e").mkdir(parents=True, exist_ok=True)
        (proj / ".e2e" / "report.json").write_text(
            json.dumps(report), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, rc, stdout="ok-run", stderr="")

    return run


def main():
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td)
        (proj / "node_modules" / ".bin").mkdir(parents=True)
        binp = proj / "node_modules" / ".bin" / "e2e"
        binp.write_text("#!/bin/sh\n", encoding="utf-8")
        binp.chmod(0o755)
        out = proj / "out"

        # ---------- 1. 可用性与命令解析 ----------
        with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                     E2E_CONFIG=None, E2E_TIMEOUT_S=None):
            check("本地 bin 命中 → available", EA.available())
            check("命令解析优先本地 node_modules/.bin/e2e",
                  EA.resolved_cmd()[0].endswith("node_modules/.bin/e2e"))
            check("工程目录按 E2E_PROJECT_DIR 解析", EA.project_dir() == proj)

        with _EnvCtx(E2E_DISABLE="1", E2E_PROJECT_DIR=str(proj), E2E_CONFIG=None):
            check("E2E_DISABLE=1 → available False", not EA.available())
            try:
                EA.run_journey({"backend": "e2e", "script": "tests/x.e2e.ts"}, out)
                check("禁用后 run_journey 显性失败", False)
            except RuntimeError:
                check("禁用后 run_journey 显性失败", True)

        # ---------- 2. journey 契约校验 ----------
        with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj), E2E_CONFIG=None):
            try:
                EA.run_journey({"backend": "e2e"}, out)
                check("缺 script → ValueError", False)
            except ValueError:
                check("缺 script → ValueError", True)

        # ---------- 3. PASS 口径 + 证据落盘 ----------
        old_run = EA._run
        try:
            with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                         E2E_CONFIG=None, E2E_TIMEOUT_S=None):
                EA._run = _fake_run(_report())
                jr = EA.run_journey(
                    {"backend": "e2e", "script": "tests/x.e2e.ts",
                     "config": "e2e.glm.config.ts"}, out)
                check("PASS 口径", jr["verdict"] == "PASS")
                check("断言计数（assertion + agent）", jr["asserts"] == 2)
                check("失败数为 0", jr["fails"] == 0)
                check("skipped 测试不计入", jr["tests_passed"] == 1)
                ev = Path(jr["out_dir"])
                check("证据目录含 report.json",
                      (ev / "report.json").is_file())
                check("证据目录含 summary.json",
                      (ev / "summary.json").is_file())
                check("证据记录 backend/script",
                      json.loads((ev / "summary.json").read_text(
                          encoding="utf-8"))["script"] == "tests/x.e2e.ts")

            # ---------- 4. FAIL 口径 ----------
            with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                         E2E_CONFIG=None):
                EA._run = _fake_run(_report(step_status="failed"), rc=1)
                jr = EA.run_journey(
                    {"backend": "e2e", "script": "tests/x.e2e.ts"}, out)
                check("report FAIL → verdict FAIL", jr["verdict"] == "FAIL")
                check("失败步计入 fails", jr["fails"] == 2)

            # ---------- 5. 退出码非 0 即使 report 绿也判 FAIL ----------
            with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                         E2E_CONFIG=None):
                EA._run = _fake_run(_report(), rc=2)
                jr = EA.run_journey(
                    {"backend": "e2e", "script": "tests/x.e2e.ts"}, out)
                check("退出码非 0 → FAIL（不静默放过）", jr["verdict"] == "FAIL")

            # ---------- 5b. 防假绿：未写入新 report（残影旧 PASS）→ FAIL ----------
            with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                         E2E_CONFIG=None):
                # 先确保存在一份历史 PASS 报告，但本次执行不更新它
                (proj / ".e2e").mkdir(parents=True, exist_ok=True)
                (proj / ".e2e" / "report.json").write_text(
                    json.dumps(_report()), encoding="utf-8")

                def _noop_run(cmd, **kw):
                    return subprocess.CompletedProcess(cmd, 0, stdout="no-report", stderr="")

                EA._run = _noop_run
                jr = EA.run_journey(
                    {"backend": "e2e", "script": "tests/x.e2e.ts"}, out)
                check("未更新 report.json（防读旧 PASS 残影）→ FAIL",
                      jr["verdict"] == "FAIL" and "stale_or_missing_report" in jr.get("guard_reasons", []))

            # ---------- 5c. 防假绿：0 断言但状态 passed → FAIL ----------
            with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                         E2E_CONFIG=None):
                empty_assert_report = {
                    "schemaVersion": 1,
                    "run": {"status": "passed", "exitCode": 0, "results": [
                        {"kind": "test", "status": "passed",
                         "attempts": [{"status": "passed", "steps": [{"kind": "locator", "status": "passed"}]}]},
                    ]},
                }
                EA._run = _fake_run(empty_assert_report, rc=0)
                jr = EA.run_journey(
                    {"backend": "e2e", "script": "tests/x.e2e.ts"}, out)
                check("0 断言通过（防空跑假绿）→ FAIL",
                      jr["verdict"] == "FAIL" and "zero_assertions" in jr.get("guard_reasons", []))

            # ---------- 6. 超时显性上抛 ----------
            with _EnvCtx(E2E_DISABLE=None, E2E_PROJECT_DIR=str(proj),
                         E2E_CONFIG=None):
                def _boom(*a, **k):
                    raise subprocess.TimeoutExpired(cmd="e2e", timeout=1)

                EA._run = _boom
                try:
                    EA.run_journey(
                        {"backend": "e2e", "script": "tests/x.e2e.ts"}, out)
                    check("超时 → TimeoutExpired 上抛", False)
                except subprocess.TimeoutExpired:
                    check("超时 → TimeoutExpired 上抛", True)
        finally:
            EA._run = old_run

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())