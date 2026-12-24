"""Phase 3：跨引擎子进程桥接（qa-agent -> bugfix-agent / story-agent）。

对齐 story-agent/src/story/e2e_verify.py 的设计纪律：
- 四个姊妹引擎都使用名为 `src` 的包，禁止直接跨仓 import，统一走子进程 + JSON/退出码契约；
- 只有 `fix_loop.decide_fix_loop_action` 放行 `AUTO_FIX_A` 时才允许调起 `bugfix-agent`；
- `bugfix-agent` 退出码原样透传：0=完成 / 30=人工闸门(interrupt) / 1=失败；
- `story-agent` 的 `EMPTY/UNCOVERED/DEGRADED` 一律 `ok=False`，严禁空跑假绿。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from .fix_loop import FixLoopInput, decide_fix_loop_action

_RUN: Callable[..., subprocess.CompletedProcess] = subprocess.run
_ENGINES_ROOT = Path(__file__).resolve().parents[2]


def _engine_python(engine_dir: Path) -> str:
    venv_py = engine_dir / ".venv" / "bin" / "python"
    return str(venv_py) if venv_py.is_file() else sys.executable


def bugfix_engine_dir() -> Path:
    raw = os.environ.get("BUGFIX_AGENT_DIR", "").strip()
    return Path(raw).expanduser() if raw else (_ENGINES_ROOT / "bugfix-agent")


def story_engine_dir() -> Path:
    raw = os.environ.get("STORY_AGENT_DIR", "").strip()
    return Path(raw).expanduser() if raw else (_ENGINES_ROOT / "story-agent")


def _local_default_ws() -> str:
    env_ws = os.environ.get("TAPD_WORKSPACE_ID", "").strip()
    if env_ws:
        return env_ws
    cfg_path = _ENGINES_ROOT.parent / "data" / "qa_local.json"
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return str(data.get("tapd_workspace_id") or "").strip()
        except (OSError, json.JSONDecodeError):
            pass
    return ""


def dispatch_bugfix(
    inp: FixLoopInput,
    *,
    replay_path: str = "",
    ws: str = "",
    dry_run: bool = True,
    timeout: int = 300,
) -> dict[str, Any]:
    """经确定性门禁裁决后，向 bugfix-agent 派发修复子图（默认 dry-run）。"""
    ws = ws or _local_default_ws()
    decision = decide_fix_loop_action(inp)
    if decision["action"] != "AUTO_FIX_A":
        return {
            "dispatched": False,
            "exit_code": 0 if decision["action"] == "VERIFIED" else 30,
            "decision": decision,
            "cmd": [],
            "stdout_tail": "",
        }

    bdir = bugfix_engine_dir()
    py = _engine_python(bdir)
    if replay_path:
        cmd = [py, "-m", "src.pipeline.run", "--replay", replay_path]
    else:
        cmd = [py, "-m", "src.pipeline.run", "--ticket", inp.bug_id]
    if ws:
        cmd += ["--ws", ws]

    if dry_run:
        return {
            "dispatched": False,
            "mode": "dry-run",
            "exit_code": 0,
            "decision": decision,
            "cwd": str(bdir),
            "cmd": cmd,
            "stdout_tail": "",
        }

    if replay_path:
        rp = Path(replay_path)
        resolved_rp = rp if rp.is_absolute() else (bdir / rp)
        if not resolved_rp.is_file():
            return {
                "dispatched": False,
                "mode": "apply",
                "exit_code": 1,
                "decision": decision,
                "cwd": str(bdir),
                "cmd": cmd,
                "stdout_tail": f"replay file missing: {resolved_rp}",
            }

    if not (bdir / "src" / "pipeline" / "run.py").is_file():
        return {
            "dispatched": False,
            "mode": "apply",
            "exit_code": 1,
            "decision": decision,
            "cwd": str(bdir),
            "cmd": cmd,
            "stdout_tail": f"bugfix-agent entrypoint missing under {bdir}",
        }

    try:
        proc = _RUN(
            cmd,
            cwd=str(bdir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "dispatched": True,
            "mode": "apply",
            "exit_code": 124,
            "decision": decision,
            "cwd": str(bdir),
            "cmd": cmd,
            "stdout_tail": f"bugfix-agent timed out after {timeout}s",
        }
    except OSError as exc:
        return {
            "dispatched": False,
            "mode": "apply",
            "exit_code": 1,
            "decision": decision,
            "cwd": str(bdir),
            "cmd": cmd,
            "stdout_tail": f"bugfix-agent launch error: {exc}",
        }
    tail = (proc.stdout or proc.stderr or "").strip()[-800:]
    return {
        "dispatched": True,
        "mode": "apply",
        "exit_code": proc.returncode,
        "decision": decision,
        "cwd": str(bdir),
        "cmd": cmd,
        "stdout_tail": tail,
    }


def run_story_e2e(
    *,
    files: list[str] | None = None,
    ids: list[str] | None = None,
    tags: list[str] | None = None,
    platform: str | None = None,
    out_dir: str | None = None,
    timeout: int = 1800,
) -> dict[str, Any]:
    """调用 story-agent 的 S5/S7 统一接缝（e2e_verify），严格防 EMPTY 假绿。"""
    if not (files or ids or tags):
        raise ValueError("files / ids / tags 至少提供一个")

    sdir = story_engine_dir()
    py = _engine_python(sdir)
    cmd = [py, "-m", "src.story.e2e_verify"]
    if files:
        cmd += ["--files", ",".join(files)]
    if ids:
        cmd += ["--ids", ",".join(ids)]
    if tags:
        cmd += ["--tags", ",".join(tags)]
    if platform:
        cmd += ["--platform", platform]
    if out_dir:
        cmd += ["--out", out_dir]

    if not (sdir / "src" / "story" / "e2e_verify.py").is_file():
        return {
            "status": "DEGRADED",
            "ok": False,
            "reason": f"story-agent e2e_verify.py missing under {sdir}",
            "cmd": cmd,
        }

    try:
        proc = _RUN(cmd, cwd=str(sdir), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {
            "status": "TIMEOUT",
            "ok": False,
            "exit_code": 124,
            "reason": f"story-agent e2e_verify timed out after {timeout}s",
            "cmd": cmd,
        }
    except OSError as exc:
        return {
            "status": "DEGRADED",
            "ok": False,
            "exit_code": 1,
            "reason": f"story-agent launch error: {exc}",
            "cmd": cmd,
        }
    raw = (proc.stdout or "").strip()
    data: dict[str, Any] | None = None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            data = parsed
    except ValueError:
        # 容忍子进程在最终 JSON 之前输出日志行：取最后一个可解析 dict
        dec = json.JSONDecoder()
        for idx in range(len(raw) - 1, -1, -1):
            if raw[idx] == "{":
                try:
                    parsed, _ = dec.raw_decode(raw, idx)
                    if isinstance(parsed, dict):
                        data = parsed
                        break
                except ValueError:
                    continue
    if data is None:
        return {
            "status": "DEGRADED",
            "ok": False,
            "exit_code": proc.returncode,
            "reason": f"non-json output: {(proc.stderr or raw)[-400:]}",
            "cmd": cmd,
        }
    status = str(data.get("status") or "DEGRADED")
    ok = status == "VERIFIED" and proc.returncode == 0
    return {**data, "status": status, "ok": ok, "exit_code": proc.returncode, "cmd": cmd}
