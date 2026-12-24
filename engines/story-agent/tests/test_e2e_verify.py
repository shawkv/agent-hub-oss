"""story 侧 e2e 执行接缝单测（无设备/无网络/不真跑资产池）。

覆盖：命令拼接（id/文件/两者/字符串拆分/缺参）/ cwd 与解释器 /
stdout JSON 解析与 ok 位 / 非 JSON 报错 / 超时上抛 / available 判定。
跑法: cd engines/story-agent && .venv/bin/python tests/test_e2e_verify.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.story import e2e_verify as EV                # noqa: E402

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


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def _fake_run(proc, captured=None):
    def _f(cmd, **kw):
        if captured is not None:
            captured.append((cmd, kw))
        if isinstance(proc, BaseException):
            raise proc
        return proc
    return _f


def main():
    with tempfile.TemporaryDirectory() as td:
        # ---------- 1. 路径与可用性 ----------
        real = EV.bugfix_dir()
        check("默认指向 engines/bugfix-agent",
              real.name == "bugfix-agent" and real.is_dir())
        check("执行目录默认在 pipeline/e2e-assets/runner",
              EV.runner_dir().name == "runner"
              and EV.runner_dir().parent.name == "e2e-assets")
        check("真实仓库 available()", EV.available() is True)

        empty = Path(td) / "empty-agent"
        empty.mkdir()
        with _EnvCtx(BUGFIX_AGENT_DIR=str(empty), E2E_PROJECT_DIR=str(empty)):
            check("BUGFIX_AGENT_DIR/E2E_PROJECT_DIR 覆盖生效",
                  EV.bugfix_dir() == empty and EV.runner_dir() == empty)
            check("空目录 available() 为假", EV.available() is False)
            try:
                EV.build_cmd(ids=["x"])
                check("空目录仍能拼命令（可用性由 available 判定）", True)
            except Exception:
                check("空目录仍能拼命令（可用性由 available 判定）", False)

        # ---------- 2. 命令拼接 ----------
        cmd = EV.build_cmd(ids=["a", "b"])
        check("ids → --ids a,b", cmd[-2:] == ["--ids", "a,b"])
        check("解释器取 bugfix venv",
              cmd[0].endswith("/.venv/bin/python") or cmd[0] == sys.executable)
        check("模块入口固定", cmd[1:3] == ["-m", "src.e2e_assets"])

        cmd = EV.build_cmd(files=["src/x/MineFragment.kt"])
        check("files → --files", cmd[-2:] == ["--files", "src/x/MineFragment.kt"])

        cmd = EV.build_cmd(ids=["a"], files=["x/y.kt"], out_dir="/tmp/ev")
        check("ids + files 同时给", "--ids" in cmd and "--files" in cmd)
        check("out_dir → --out", cmd[cmd.index("--out") + 1] == "/tmp/ev")

        cmd = EV.build_cmd(ids="a,b")
        check("字符串按逗号拆分", cmd[-2:] == ["--ids", "a,b"])
        check("空串被丢弃", EV.build_cmd(ids="", files=[" x.kt "])[-2:] == ["--files", "x.kt"])

        for bad in (None, {}, [], "", "  "):
            try:
                EV.build_cmd(ids=bad)
                check(f"缺参抛 ValueError（{bad!r}）", False)
            except ValueError:
                check(f"缺参抛 ValueError（{bad!r}）", True)

        # ---------- 3. run：解析与 ok 位 ----------
        good = json.dumps({"verdict": "PASS", "selected": 1, "asserts": 3,
                           "fails": 0, "out_dir": "/tmp/ev"})
        cap = []
        old = EV._RUN
        EV._RUN = _fake_run(_Proc(stdout=good + "\n"), cap)
        try:
            res = EV.run(ids=["mine"], out_dir="/tmp/ev")
        finally:
            EV._RUN = old
        check("PASS → ok 为真", res["ok"] is True and res["verdict"] == "PASS")
        check("断言数透传", res["asserts"] == 3)
        check("cwd 指向 bugfix-agent", cap[0][1].get("cwd") == str(real))
        check("capture_output + text", cap[0][1].get("capture_output") is True
              and cap[0][1].get("text") is True)

        fail = json.dumps({"verdict": "FAIL", "selected": 1, "asserts": 1, "fails": 1})
        old = EV._RUN
        EV._RUN = _fake_run(_Proc(stdout=fail, returncode=1))
        try:
            res = EV.run(files=["x/MineFragment.kt"])
        finally:
            EV._RUN = old
        check("FAIL/退出码 1 仍返回结果", res["verdict"] == "FAIL" and res["ok"] is False)

        empty_js = json.dumps({"verdict": "EMPTY", "selected": 0, "assets": []})
        old = EV._RUN
        EV._RUN = _fake_run(_Proc(stdout=empty_js, returncode=1))
        try:
            res = EV.run(ids=["nope"])
        finally:
            EV._RUN = old
        check("EMPTY → ok 为假（不算通过）", res["ok"] is False)

        # ---------- 4. run：异常口径 ----------
        old = EV._RUN
        EV._RUN = _fake_run(_Proc(stdout="Traceback: boom", stderr="ModuleNotFound",
                                 returncode=3))
        try:
            EV.run(ids=["a"])
            check("非 JSON → RuntimeError", False)
        except RuntimeError as exc:
            check("非 JSON → RuntimeError", "ModuleNotFound" in str(exc))
        finally:
            EV._RUN = old

        old = EV._RUN
        EV._RUN = _fake_run(_Proc(stdout="[1,2]", returncode=0))
        try:
            EV.run(ids=["a"])
            check("非对象 JSON → RuntimeError", False)
        except RuntimeError:
            check("非对象 JSON → RuntimeError", True)
        finally:
            EV._RUN = old

        old = EV._RUN
        EV._RUN = _fake_run(subprocess.TimeoutExpired(cmd="e2e", timeout=1))
        try:
            EV.run(ids=["a"], timeout=1)
            check("超时上抛 TimeoutExpired", False)
        except subprocess.TimeoutExpired:
            check("超时上抛 TimeoutExpired", True)
        finally:
            EV._RUN = old

        # ---------- 5. prefer：优先 e2e 的状态位 ----------
        def _prefer_with(payload, returncode=0):
            old_run = EV._RUN
            EV._RUN = _fake_run(_Proc(stdout=json.dumps(payload), returncode=returncode))
            try:
                return EV.prefer(files=["x/MineFragment.kt"], out_dir="/tmp/ev")
            finally:
                EV._RUN = old_run

        r = _prefer_with({"verdict": "PASS", "selected": 1, "asserts": 4, "fails": 0,
                          "assets": [{"id": "mine-tab", "verdict": "PASS"}],
                          "out_dir": "/tmp/ev/e2e-pool"})
        check("PASS → VERIFIED/ok/降级位为假", r["status"] == EV.STATUS_VERIFIED
              and r["ok"] is True and r["degraded"] is False)
        check("PASS → 证据与断言数透传", r["asserts"] == 4
              and r["out_dir"] == "/tmp/ev/e2e-pool" and r["assets"][0]["id"] == "mine-tab")
        check("PASS → source 标注为 e2e", r["source"] == "e2e")

        r = _prefer_with({"verdict": "FAIL", "selected": 1, "asserts": 1, "fails": 1}, 1)
        check("FAIL → FAILED 且不算通过", r["status"] == EV.STATUS_FAILED
              and r["ok"] is False and r["degraded"] is True)

        r = _prefer_with({"verdict": "EMPTY", "selected": 0, "assets": []}, 1)
        check("EMPTY → UNCOVERED 且不算通过", r["status"] == EV.STATUS_UNCOVERED
              and r["ok"] is False and "补资产" in r["reason"])

        r = _prefer_with({"verdict": "WHATEVER", "selected": 1}, 0)
        check("未知 verdict → DEGRADED", r["status"] == EV.STATUS_DEGRADED
              and "未知 verdict" in r["reason"])

        old_run = EV._RUN
        EV._RUN = _fake_run(subprocess.TimeoutExpired(cmd="e2e", timeout=1))
        try:
            r = EV.prefer(ids=["a"], timeout=1)
        finally:
            EV._RUN = old_run
        check("执行异常 → DEGRADED 且带 reason", r["status"] == EV.STATUS_DEGRADED
              and "TimeoutExpired" in r["reason"] and r["ok"] is False)

        with _EnvCtx(BUGFIX_AGENT_DIR=str(empty), E2E_PROJECT_DIR=str(empty)):
            r = EV.prefer(ids=["a"])
        check("框架不可用 → DEGRADED（不看 verdict）", r["status"] == EV.STATUS_DEGRADED
              and "不可用" in r["reason"] and r["verdict"] is None)

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())