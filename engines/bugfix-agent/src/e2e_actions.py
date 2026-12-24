"""e2e 旅程执行后端 — bugfix-agent 验证层的"整条旅程"执行器。

职责边界（对齐「路由与放行永不交给模型」）：
本模块只做一次有界的 subprocess 调用与结果解析，不含任何测试智能；
是否使用 e2e、跑哪条用例、结果是否算证据，全部由 verify_node / gate-check 代码决定。

纪律对齐（同 agentest_client）：
- 一切外部调用必须有界（timeout 必设）；超时/工具错误显性翻译为 subprocess 异常；
- 不落任何凭据；子进程环境不新增、不打印密钥；
- e2e 只执行/回放已存在的 .e2e.ts 资产，本模块不生成用例。

与 adb/agentest 的差异：
e2e 的原子单位是"一条完整的测试文件"而不是"一步动作"，
因此它由 verify_node 直接分派（journey.backend == "e2e"），
不进 verifier 步进子图，也不参与 device_backend.for_journey 的选择。

约定（环境变量）：
- E2E_DISABLE=1        全局关闭
- E2E_PROJECT_DIR      e2e 工程目录（含 e2e.config.ts / tests / node_modules）
- E2E_CONFIG           配置文件（默认 e2e.config.ts）
- E2E_TIMEOUT_S        单次旅程超时秒数（默认 1800）
- ANDROID_SERIAL       目标设备（原样透传，mobile engine 按 serial 选设备）
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

_REPO_ROOT = Path(__file__).resolve().parents[3]          # agent-hub/
_ENGINES_ROOT = str(_REPO_ROOT / "engines")
if _ENGINES_ROOT not in sys.path:
    sys.path.insert(0, _ENGINES_ROOT)

from core.verify_contract import enforce_verdict, is_report_fresh  # noqa: E402

_DEFAULT_PROJECT = _REPO_ROOT / "pipeline" / "e2e-assets" / "runner"

_run = subprocess.run                                     # 测试可替换点


@contextlib.contextmanager
def _runner_lock(proj: Path):
    """串行保护共享 runner/.e2e/report.json，防止并发进程互相踩踏覆盖报告。"""
    if fcntl is None:
        yield
        return
    lock_dir = proj / ".e2e"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = lock_dir / ".run.lock"
    with open(lock_file, "a+", encoding="utf-8") as fp:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def project_dir() -> Path:
    raw = os.environ.get("E2E_PROJECT_DIR", "").strip()
    return Path(raw).expanduser() if raw else _DEFAULT_PROJECT


def resolved_cmd() -> list | None:
    """解析 e2e 可执行：本地 node_modules/.bin/e2e 优先，其次 npx --no-install。

    不自动安装依赖：运行期网络拉取会破坏流水线确定性；未安装即视为后端不可用。
    """
    if os.environ.get("E2E_DISABLE", "").strip() == "1":
        return None
    local = project_dir() / "node_modules" / ".bin" / "e2e"
    if local.is_file():
        return [str(local)]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--no-install", "e2e"]
    return None


def available() -> bool:
    """e2e 后端可用性（快速探测：不启动进程、不做网络请求）。"""
    return resolved_cmd() is not None and project_dir().is_dir()


def _config_name(journey: dict) -> str:
    return str(journey.get("config")
               or os.environ.get("E2E_CONFIG")
               or "e2e.config.ts")


def _summarize(report: dict) -> dict:
    """report.json → journey_result 兼容口径（PASS/FAIL + asserts/fails）。"""
    run = report.get("run") if isinstance(report, dict) else None
    if not isinstance(run, dict):
        return {"verdict": "FAIL", "asserts": 0, "fails": 1,
                "tests_passed": 0, "tests_failed": 0}
    results = [r for r in (run.get("results") or []) if isinstance(r, dict)]
    tests = [r for r in results
             if r.get("kind") == "test" and r.get("status") != "skipped"]
    asserts = fails = 0
    for t in tests:
        for attempt in (t.get("attempts") or []):
            for step in (attempt.get("steps") or []):
                if step.get("kind") in ("assertion", "agent"):
                    asserts += 1
                    if step.get("status") != "passed":
                        fails += 1
    return {
        "verdict": "PASS" if run.get("status") == "passed" else "FAIL",
        "asserts": asserts,
        "fails": fails,
        "tests_passed": sum(1 for t in tests if t.get("status") == "passed"),
        "tests_failed": sum(1 for t in tests if t.get("status") != "passed"),
    }


def run_journey(journey: dict, out_dir, timeout_s: float | None = None) -> dict:
    """执行一条 e2e 旅程并返回 journey_result 兼容结构。

    journey 形如：
      {"backend": "e2e", "script": "tests-internal/agent-mine.e2e.ts",
       "config": "e2e.glm.config.ts", "timeout_s": 900}

    失败口径：退出码非 0 或 report.status 非 passed → verdict=FAIL；
    超时 → subprocess.TimeoutExpired 上抛（由 verify_node 显性记录，不吞）。
    """
    if not isinstance(journey, dict):
        raise ValueError("e2e journey 必须是 dict（含 backend=e2e 与 script）")
    script = str(journey.get("script") or "").strip()
    if not script:
        raise ValueError("e2e journey 缺少 script（.e2e.ts 相对工程目录路径）")
    cmd = resolved_cmd()
    if not cmd:
        raise RuntimeError(
            "e2e 后端不可用：检查 E2E_PROJECT_DIR 与 node_modules/.bin/e2e，或 E2E_DISABLE=1")
    proj = project_dir()
    if not proj.is_dir():
        raise FileNotFoundError(f"e2e 工程目录不存在: {proj}")
    cfg = _config_name(journey)
    if timeout_s is None:
        timeout_s = float(journey.get("timeout_s")
                          or os.environ.get("E2E_TIMEOUT_S") or 1800)

    env = os.environ.copy()
    env["E2E_TELEMETRY_DISABLED"] = "1"
    report_path = proj / ".e2e" / "report.json"

    with _runner_lock(proj):
        prev_mtime_ns = report_path.stat().st_mtime_ns if report_path.is_file() else None
        started = time.time()
        proc = _run([*cmd, "run", script, "--config", cfg],
                    cwd=str(proj), env=env, capture_output=True, text=True,
                    timeout=timeout_s)
        duration = round(time.time() - started, 1)

        fresh = is_report_fresh(report_path, started, prev_mtime_ns=prev_mtime_ns)
        report = {}
        if fresh:
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
            except ValueError:
                report = {}
        summary = enforce_verdict(
            _summarize(report),
            proc.returncode,
            report_fresh=fresh,
            require_assertions=True,
        )

        evidence = Path(out_dir) / f"e2e-{time.strftime('%Y%m%d-%H%M%S')}"
        evidence.mkdir(parents=True, exist_ok=True)
        if fresh and report_path.is_file():
            shutil.copy2(report_path, evidence / "report.json")
    stdout_tail = (proc.stdout or "")[-2000:]
    stderr_tail = (proc.stderr or "")[-2000:]
    (evidence / "summary.json").write_text(json.dumps({
        "backend": "e2e", "script": script, "config": cfg,
        "exit_code": proc.returncode, "duration_s": duration,
        "report_fresh": fresh, **summary,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (evidence / "stdout-tail.txt").write_text(stdout_tail, encoding="utf-8")
    if stderr_tail:
        (evidence / "stderr-tail.txt").write_text(stderr_tail, encoding="utf-8")

    return {
        **summary,
        "out_dir": str(evidence),
        "backend": "e2e",
        "script": script,
        "config": cfg,
        "exit_code": proc.returncode,
        "duration_s": duration,
        "stdout_tail": stdout_tail[-500:],
    }