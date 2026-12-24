"""S5/S7 e2e 执行接缝 — 需求侧自查调用回归资产池。

定位：story-agent V1 只实现 S0-S3，S4-S9（含 S5 条款自测、S7 用例自查）尚未
落地。本模块是那两个阶段落地时的**唯一执行入口**，现在先把"怎么跑 e2e"这层
接口固定下来，避免届时再造一套。

跑的是 bugfix-agent 的资产池 CLI（`python -m src.e2e_assets`），不是复制一份
执行逻辑：两个引擎都有名为 `src` 的包，直接 import 会撞包名，因此用子进程调用，
只依赖对方 stdout 的 JSON 契约。

纪律：
- 不在这里判定「自测通过」——只回传资产池的 verdict 与证据目录，门禁判定留在
  各阶段节点里；
- EMPTY 不算通过（零证据不是零回归）；
- 模型不参与：选哪些资产、跑没跑过，全部由 id/文件与账本决定。

环境变量：
- BUGFIX_AGENT_DIR  被调引擎目录（默认 <engines>/bugfix-agent）
- E2E_PROJECT_DIR   实际执行目录（默认 <agent-hub>/pipeline/e2e-assets/runner）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_RUN = subprocess.run  # 单测替换点

_TIMEOUT_S = 1800

# 自测验证统一状态位（口径与 bugfix-gate V6 的验证状态一致，不做第二套）
STATUS_VERIFIED = "VERIFIED"      # 资产池全 PASS
STATUS_FAILED = "FAILED"          # 有资产 FAIL
STATUS_UNCOVERED = "UNCOVERED"    # EMPTY：无资产覆盖，不算通过
STATUS_DEGRADED = "DEGRADED"      # 框架不可用/执行异常，降级人工或真机接力


def bugfix_dir() -> Path:
    raw = os.environ.get("BUGFIX_AGENT_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parents[3] / "bugfix-agent"


def runner_dir() -> Path:
    raw = os.environ.get("E2E_PROJECT_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return bugfix_dir().parents[1] / "pipeline" / "e2e-assets" / "runner"


def _python() -> str:
    venv = bugfix_dir() / ".venv" / "bin" / "python"
    return str(venv) if venv.is_file() else sys.executable


def available() -> bool:
    """引擎模块 + 执行目录都在，才认为这条接缝可用。"""
    return ((bugfix_dir() / "src" / "e2e_assets.py").is_file()
            and runner_dir().is_dir())


def _norm(value) -> list:
    if not value:
        return []
    if isinstance(value, str):
        value = [value]
    out = []
    for item in value:
        for part in str(item).split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out


def build_cmd(ids=None, files=None, out_dir=None, tags=None, platform=None) -> list:
    ids, files, tags = _norm(ids), _norm(files), _norm(tags)
    if not ids and not files and not tags:
        raise ValueError("ids / files / tags 至少要给一个")
    cmd = [_python(), "-m", "src.e2e_assets"]
    if out_dir:
        cmd += ["--out", str(out_dir)]
    if ids:
        cmd += ["--ids", ",".join(ids)]
    if files:
        cmd += ["--files", ",".join(files)]
    if tags:
        cmd += ["--tags", ",".join(tags)]
    if platform and str(platform).strip():
        cmd += ["--platform", str(platform).strip().lower()]
    return cmd


def run(ids=None, files=None, out_dir=None, timeout=_TIMEOUT_S, tags=None, platform=None) -> dict:
    """回放资产并返回资产池结果（含 ok 便捷位）。

    抛错口径：子进程超时上抛 TimeoutExpired；退出码非 0（FAIL/EMPTY）而 stdout
    仍是合法 JSON 时照常返回，由调用方看 verdict；stdout 无法解析才抛 RuntimeError。
    """
    cmd = build_cmd(ids, files, out_dir, tags=tags, platform=platform)
    proc = _RUN(cmd, cwd=str(bugfix_dir()), capture_output=True,
                text=True, timeout=timeout)
    stdout = (proc.stdout or "").strip()
    try:
        data = json.loads(stdout)
    except ValueError:
        tail = stdout[-400:]
        err = (proc.stderr or "").strip()[-400:]
        raise RuntimeError(
            f"e2e 资产池输出不是 JSON（exit={proc.returncode}）: {err or tail}")
    if not isinstance(data, dict):
        raise RuntimeError(f"e2e 资产池输出结构异常: {type(data).__name__}")
    data["ok"] = data.get("verdict") == "PASS"
    return data


def prefer(files=None, ids=None, out_dir=None, timeout=_TIMEOUT_S, tags=None, platform=None) -> dict:
    """自测验证统一入口：**优先走 e2e 资产池**，跑不了再显式降级。

    返回结构固定为
    ``{status, ok, verdict, source, degraded, reason, asserts, fails, assets, out_dir}``：

    - 全 PASS → ``VERIFIED``（唯一可写「自测通过」的状态）
    - 有 FAIL → ``FAILED``
    - ``EMPTY``（无资产覆盖）→ ``UNCOVERED``：不算通过，需补资产或改人工/真机
    - 框架不可用/执行异常 → ``DEGRADED``：``reason`` 说明原因，同样不当作通过

    ``ok`` 只在 ``VERIFIED`` 时为真；调用方不得用「跑过了」代替「通过了」。
    """
    base = {"status": STATUS_DEGRADED, "ok": False, "verdict": None, "source": "e2e",
            "degraded": True, "reason": "", "asserts": 0, "fails": 0,
            "assets": [], "out_dir": str(out_dir) if out_dir else None}
    if not available():
        base["reason"] = (f"e2e 资产池不可用：{bugfix_dir()}/src/e2e_assets.py "
                          f"或 {runner_dir()} 缺失")
        return base
    try:
        res = run(ids=ids, files=files, out_dir=out_dir, timeout=timeout, tags=tags, platform=platform)
    except Exception as exc:                       # noqa: BLE001 - 降级口径统一收口
        base["reason"] = f"{type(exc).__name__}: {str(exc)[:400]}"
        return base

    verdict = res.get("verdict")
    if verdict == "PASS":
        status = STATUS_VERIFIED
    elif verdict == "FAIL":
        status = STATUS_FAILED
    elif verdict == "EMPTY":
        status = STATUS_UNCOVERED
    else:
        status = STATUS_DEGRADED
    if status == STATUS_UNCOVERED:
        reason = "无资产匹配落点（EMPTY），不算通过：补资产或降级人工/真机验证"
    elif status == STATUS_DEGRADED:
        reason = f"资产池返回未知 verdict: {verdict!r}"
    else:
        reason = ""
    return {**base, "status": status, "ok": status == STATUS_VERIFIED,
            "verdict": verdict, "degraded": status != STATUS_VERIFIED,
            "reason": reason,
            "asserts": int(res.get("asserts") or 0),
            "fails": int(res.get("fails") or 0),
            "assets": res.get("assets") or [],
            "out_dir": res.get("out_dir") or base["out_dir"]}


def main(argv=None) -> int:
    """命令行入口：``python -m src.story.e2e_verify --files <路径> [--out <证据目录>]``。

    退出码：0 = VERIFIED；1 = 其余（FAILED / UNCOVERED / DEGRADED 都不算通过）。
    """
    import argparse
    ap = argparse.ArgumentParser(description="自测验证优先走 e2e 资产池")
    ap.add_argument("--files", action="append", default=[], help="落点文件（可重复/逗号分隔）")
    ap.add_argument("--ids", action="append", default=[], help="资产 id（可重复/逗号分隔）")
    ap.add_argument("--tags", action="append", default=[], help="按 tag 筛选（如 clause:TC-005）")
    ap.add_argument("--platform", default=None, help="可选平台过滤（android / ios / flutter）")
    ap.add_argument("--out", default=None, help="证据目录")
    args = ap.parse_args(argv)
    files = [f.strip() for item in args.files for f in str(item).split(",") if f.strip()]
    ids = [i.strip() for item in args.ids for i in str(item).split(",") if i.strip()]
    tags = [t.strip() for item in args.tags for t in str(item).split(",") if t.strip()]
    if not files and not ids and not tags:
        ap.error("至少要给 --files / --ids / --tags 之一")
    res = prefer(files=files or None, ids=ids or None, out_dir=args.out,
                 tags=tags or None, platform=args.platform)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":
    raise SystemExit(main())