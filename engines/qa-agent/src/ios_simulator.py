"""iOS 模拟器测试环境与自动化执行器（qa-agent Phase 2）。

职责：
1. 环境体检（Xcode / simctl / CocoaPods / Flutter / 模拟器状态）
2. 模拟器 boot / 关机状态检查
3. 构建 ManagerApp iOS（Pod 依赖 + 主 target，支持 runtime/SDK 不匹配时的 target 构建回退）
4. install / launch / terminate / screenshot（xcrun simctl）
5. 封装 agent-device 做 iOS 语义化 UI 自动化（open/snapshot/press/scroll/screenshot）
6. 执行声明式 JSON flow，产出可复现的逐步证据

纪律：
- 不向业务仓库写入任何 Mock / 脚本 / 测试类；产物统一落在 agent-hub 的 artifact_dir。
- 删除操作禁止 rm -rf/find -delete；本模块只写日志与截图。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

Runner = Callable[..., subprocess.CompletedProcess]

AGENT_HUB_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ARTIFACT_DIR = AGENT_HUB_ROOT / "data" / "ios-verify"
DEFAULT_AGENT_DEVICE_BIN = (
    AGENT_HUB_ROOT
    / "pipeline"
    / "e2e-assets"
    / "runner"
    / "node_modules"
    / "agent-device"
    / "bin"
    / "agent-device.mjs"
)
DEFAULT_FLUTTER_BIN = os.environ.get("QA_FLUTTER_BIN") or shutil.which("flutter") or "flutter"
DEFAULT_LOCAL_CONFIG = DEFAULT_ARTIFACT_DIR / "config.json"


def _load_local_ios_config() -> dict[str, Any]:
    """可选读取本地 gitignored 配置（data/ios-verify/config.json 或 QA_IOS_CONFIG）。"""
    raw_path = os.environ.get("QA_IOS_CONFIG", "").strip()
    cfg_path = Path(raw_path).expanduser() if raw_path else DEFAULT_LOCAL_CONFIG
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


@dataclass
class IOSSimConfig:
    """iOS 模拟器验证配置（优先读环境变量 / 本地 config.json，不在源码中硬编码私有路径）。"""

    worktree: str = field(default_factory=lambda: os.environ.get("QA_IOS_WORKTREE") or str(_load_local_ios_config().get("worktree", "")))
    project_subdir: str = field(default_factory=lambda: os.environ.get("QA_IOS_PROJECT_SUBDIR") or str(_load_local_ios_config().get("project_subdir", "iOS/app")))
    flutter_project: str = field(default_factory=lambda: os.environ.get("QA_FLUTTER_PROJECT") or str(_load_local_ios_config().get("flutter_project", "")))
    flutter_bin: str = field(default_factory=lambda: os.environ.get("QA_FLUTTER_BIN") or str(_load_local_ios_config().get("flutter_bin", DEFAULT_FLUTTER_BIN)))
    simulator_name: str = field(default_factory=lambda: os.environ.get("QA_IOS_SIM_NAME") or str(_load_local_ios_config().get("simulator_name", "iPhone 16")))
    simulator_udid: str = field(default_factory=lambda: os.environ.get("QA_IOS_SIM_UDID") or str(_load_local_ios_config().get("simulator_udid", "")))
    bundle_id: str = field(default_factory=lambda: os.environ.get("QA_IOS_BUNDLE_ID") or str(_load_local_ios_config().get("bundle_id", "com.example.app")))
    xcode_project: str = field(default_factory=lambda: os.environ.get("QA_IOS_PROJECT") or str(_load_local_ios_config().get("xcode_project", "App")))
    scheme: str = field(default_factory=lambda: os.environ.get("QA_IOS_SCHEME") or str(_load_local_ios_config().get("scheme", "App")))
    target: str = field(default_factory=lambda: os.environ.get("QA_IOS_TARGET") or str(_load_local_ios_config().get("target", "App")))
    configuration: str = field(default_factory=lambda: os.environ.get("QA_IOS_CONFIG_NAME") or str(_load_local_ios_config().get("configuration", "Debug")))
    arch: str = field(default_factory=lambda: os.environ.get("QA_IOS_ARCH") or str(_load_local_ios_config().get("arch", "arm64")))
    artifact_dir: str = str(DEFAULT_ARTIFACT_DIR)
    agent_device_bin: str = str(DEFAULT_AGENT_DEVICE_BIN)

    @property
    def project_dir(self) -> Path:
        return Path(self.worktree) / self.project_subdir

    @property
    def project(self) -> Path:
        return self.project_dir / f"{self.xcode_project}.xcodeproj"

    @property
    def workspace(self) -> Path:
        return self.project_dir / f"{self.xcode_project}.xcworkspace"

    @property
    def pods_project(self) -> Path:
        return self.project_dir / "Pods" / "Pods.xcodeproj"

    @property
    def app_path(self) -> Path:
        return (
            self.project_dir
            / "build"
            / f"{self.configuration}-iphonesimulator"
            / f"{self.target}.app"
        )

    @property
    def artifacts(self) -> Path:
        return Path(self.artifact_dir)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.update(
            {
                "project_dir": str(self.project_dir),
                "project": str(self.project),
                "workspace": str(self.workspace),
                "pods_project": str(self.pods_project),
                "app_path": str(self.app_path),
            }
        )
        return data


def _runner(runner: Runner | None) -> Runner:
    return runner or subprocess.run


def _decode(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _kill_process_group(proc: subprocess.Popen[Any]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass


def run_cmd(
    cmd: list[str],
    *,
    runner: Runner | None = None,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 1800,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """执行命令并返回结构化结果，不抛 CalledProcessError。

    - 若提供 `log_file`，stdout/stderr 直接流式落盘（避免 xcodebuild 等大日志吃爆 Python 内存）；
    - 默认走独立进程组 `start_new_session=True`，超时时整组强杀防止遗留孤儿构建进程。
    """
    if runner is not None:
        try:
            proc = runner(
                cmd,
                cwd=str(cwd) if cwd else None,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            out = _decode(proc.stdout)
            err = _decode(proc.stderr)
            if log_file is not None:
                log_file.parent.mkdir(parents=True, exist_ok=True)
                log_file.write_text(out + err, encoding="utf-8")
            return {
                "cmd": cmd,
                "returncode": proc.returncode,
                "stdout": "" if log_file is not None else out,
                "stderr": "" if log_file is not None else err,
                "ok": proc.returncode == 0,
            }
        except subprocess.TimeoutExpired as exc:
            stderr = f"timeout after {timeout}s"
            partial_err = _decode(exc.stderr)
            if partial_err:
                stderr = f"{stderr}\n{partial_err}"
            return {
                "cmd": cmd,
                "returncode": 124,
                "stdout": _decode(exc.stdout),
                "stderr": stderr,
                "ok": False,
            }

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("w", encoding="utf-8", errors="replace") as fh:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd) if cwd else None,
                env=env,
                stdout=fh,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_process_group(proc)
                proc.wait(timeout=5)
                fh.write(f"\n[qa-agent] timeout after {timeout}s, killed process group\n")
                return {
                    "cmd": cmd,
                    "returncode": 124,
                    "stdout": "",
                    "stderr": f"timeout after {timeout}s",
                    "ok": False,
                }
        return {"cmd": cmd, "returncode": rc, "stdout": "", "stderr": "", "ok": rc == 0}

    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return {
            "cmd": cmd,
            "returncode": proc.returncode,
            "stdout": _decode(stdout),
            "stderr": _decode(stderr),
            "ok": proc.returncode == 0,
        }
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
        err_msg = f"timeout after {timeout}s"
        if stderr:
            err_msg = f"{err_msg}\n{_decode(stderr)}"
        return {
            "cmd": cmd,
            "returncode": 124,
            "stdout": _decode(stdout),
            "stderr": err_msg,
            "ok": False,
        }


def simctl_cmd(*args: str) -> list[str]:
    return ["xcrun", "simctl", *args]


def simctl_list_json(
    *, runner: Runner | None = None, device_type: str = "devices"
) -> dict[str, Any]:
    res = run_cmd(
        ["xcrun", "simctl", "list", device_type, "-j"],
        runner=runner,
        timeout=30,
    )
    if not res["ok"]:
        return {}
    try:
        return json.loads(res["stdout"] or "{}")
    except json.JSONDecodeError:
        return {}


def find_device(devices_json: dict[str, Any], udid: str = "", name: str = "") -> dict[str, Any] | None:
    """从 `simctl list devices -j` 结构中定位设备。"""
    for runtime, devices in (devices_json.get("devices") or {}).items():
        if not isinstance(devices, list):
            continue
        for dev in devices:
            if not isinstance(dev, dict):
                continue
            if udid and dev.get("udid") == udid:
                out = dict(dev)
                out["runtime"] = runtime
                return out
            if not udid and name and dev.get("name") == name:
                out = dict(dev)
                out["runtime"] = runtime
                return out
    return None


def simctl_device_state(cfg: IOSSimConfig, *, runner: Runner | None = None) -> str:
    dev = find_device(simctl_list_json(runner=runner), udid=cfg.simulator_udid)
    return str(dev.get("state", "MISSING")) if dev else "MISSING"


def list_runtime_identifiers(*, runner: Runner | None = None) -> list[str]:
    data = simctl_list_json(runner=runner, device_type="runtimes")
    out: list[str] = []
    for item in data.get("runtimes") or []:
        if isinstance(item, dict) and item.get("identifier"):
            out.append(str(item["identifier"]))
    return out


def _count_booted_devices(devices_json: dict[str, Any]) -> list[str]:
    booted: list[str] = []
    for devices in (devices_json.get("devices") or {}).values():
        if not isinstance(devices, list):
            continue
        for dev in devices:
            if isinstance(dev, dict) and dev.get("state") == "Booted":
                booted.append(f"{dev.get('name', '?')}({dev.get('udid', '?')})")
    return booted


def preflight(cfg: IOSSimConfig, *, runner: Runner | None = None) -> dict[str, Any]:
    """并发采集环境版本、模拟器状态与运行时，返回可落盘 JSON。"""
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_xcode = pool.submit(run_cmd, ["xcodebuild", "-version"], runner=runner, timeout=30)
        f_prov = pool.submit(run_cmd, ["xcode-select", "-p"], runner=runner, timeout=15)
        f_pod = pool.submit(run_cmd, ["pod", "--version"], runner=runner, timeout=30)
        f_flutter = pool.submit(
            run_cmd,
            [cfg.flutter_bin, "--suppress-analytics", "--version"],
            runner=runner,
            timeout=120,
        )
        f_devices = pool.submit(simctl_list_json, runner=runner, device_type="devices")
        f_runtimes = pool.submit(simctl_list_json, runner=runner, device_type="runtimes")
        xcode = f_xcode.result()
        prov = f_prov.result()
        pod = f_pod.result()
        flutter = f_flutter.result()
        devices = f_devices.result()
        runtimes = f_runtimes.result()
    device = find_device(devices, udid=cfg.simulator_udid)
    booted = _count_booted_devices(devices)
    warnings: list[str] = []
    if len(booted) > 1:
        warnings.append(f"当前有 {len(booted)} 台模拟器同时运行（每台常驻 2-4GB 内存），建议关闭闲置实例")
    return {
        "ok": device is not None and xcode["ok"],
        "xcodebuild": (xcode["stdout"] or xcode["stderr"]).strip(),
        "xcode_select": (prov["stdout"] or prov["stderr"]).strip(),
        "cocoapods": (pod["stdout"] or pod["stderr"]).strip(),
        "flutter": (flutter["stdout"].splitlines()[:2] if flutter["ok"] else [flutter["stderr"].strip()]),
        "flutter_bin": cfg.flutter_bin,
        "simulator": device,
        "booted_simulators": booted,
        "warnings": warnings,
        "runtimes": [
            {
                "identifier": r.get("identifier"),
                "name": r.get("name"),
                "version": r.get("version"),
                "isAvailable": r.get("isAvailable"),
            }
            for r in (runtimes.get("runtimes") or [])
            if isinstance(r, dict)
        ],
        "project_dir_exists": cfg.project_dir.is_dir(),
        "pods_installed": cfg.pods_project.is_dir(),
        "app_built": cfg.app_path.is_dir(),
        "config": cfg.to_dict(),
    }


def ensure_booted(cfg: IOSSimConfig, *, runner: Runner | None = None, timeout: int = 300) -> dict[str, Any]:
    """boot 模拟器（幂等）并等待 bootstatus 完成。"""
    state = simctl_device_state(cfg, runner=runner)
    if state == "MISSING":
        return {"ok": False, "state": state, "error": f"simulator not found: {cfg.simulator_udid}"}
    if state == "Booted":
        return {"ok": True, "state": "Booted", "booted_now": False}
    boot = run_cmd(simctl_cmd("boot", cfg.simulator_udid), runner=runner, timeout=120)
    already_booted = "Unable to boot device in current state: Booted" in (boot["stderr"] + boot["stdout"])
    if not boot["ok"] and not already_booted:
        return {"ok": False, "state": simctl_device_state(cfg, runner=runner), "boot": boot}
    status = run_cmd(
        simctl_cmd("bootstatus", cfg.simulator_udid, "-b"),
        runner=runner,
        timeout=timeout,
    )
    return {
        "ok": status["ok"],
        "state": "Booted" if status["ok"] else simctl_device_state(cfg, runner=runner),
        "booted_now": not already_booted,
        "bootstatus": status,
    }


def shutdown(cfg: IOSSimConfig, *, runner: Runner | None = None) -> dict[str, Any]:
    res = run_cmd(simctl_cmd("shutdown", cfg.simulator_udid), runner=runner, timeout=60)
    return {"ok": res["ok"], "state": simctl_device_state(cfg, runner=runner), "result": res}


def _default_build_jobs(jobs: int) -> int:
    if jobs > 0:
        return jobs
    return max(2, (os.cpu_count() or 4) // 2)


def build_overrides(cfg: IOSSimConfig) -> list[str]:
    """模拟器构建公共参数：绕过 arm64 排除，使用 ad-hoc 签名，并关闭索引库降内存/提速。

    模拟器包同样需要带 entitlements 的 ad-hoc 签名（CODE_SIGN_IDENTITY=-），
    否则运行期 KeychainItemWrapper 会崩溃。
    """
    return [
        f"ARCHS={cfg.arch}",
        "ONLY_ACTIVE_ARCH=YES",
        "EXCLUDED_ARCHS[sdk=iphonesimulator*]=",
        "CODE_SIGNING_ALLOWED=YES",
        "CODE_SIGN_IDENTITY=-",
        "COMPILER_INDEX_STORE_ENABLE=NO",
    ]


def target_build_commands(cfg: IOSSimConfig, *, build_pods: bool = True, jobs: int = 0) -> list[list[str]]:
    """不依赖 destination 运行时解析的 target 构建命令（SDK/runtime 不匹配时使用）。"""
    job_args = ["-jobs", str(jobs)] if jobs > 0 else []
    common = [
        "-sdk",
        "iphonesimulator",
        "-configuration",
        cfg.configuration,
        *job_args,
        *build_overrides(cfg),
    ]
    cmds: list[list[str]] = []
    if build_pods:
        cmds.append(
            [
                "xcodebuild",
                "-project",
                str(cfg.pods_project),
                "-alltargets",
                *common,
            ]
        )
    cmds.append(
        [
            "xcodebuild",
            "-project",
            str(cfg.project),
            "-target",
            cfg.target,
            *common,
        ]
    )
    return cmds


def workspace_build_commands(cfg: IOSSimConfig, *, build_pods: bool = True, jobs: int = 0) -> list[list[str]]:
    """标准 workspace + destination 构建命令（需要匹配的 simulator runtime）。"""
    del build_pods  # workspace 由 CocoaPods 依赖关系自动构建 Pods
    job_args = ["-jobs", str(jobs)] if jobs > 0 else []
    return [
        [
            "xcodebuild",
            "-workspace",
            str(cfg.workspace),
            "-scheme",
            cfg.scheme,
            "-configuration",
            cfg.configuration,
            "-sdk",
            "iphonesimulator",
            "-destination",
            f"platform=iOS Simulator,id={cfg.simulator_udid}",
            *job_args,
            *build_overrides(cfg),
        ]
    ]


def build_app(
    cfg: IOSSimConfig,
    *,
    runner: Runner | None = None,
    mode: str = "target",
    build_pods: bool = True,
    log_dir: Path | None = None,
    jobs: int = 0,
) -> dict[str, Any]:
    """执行构建；日志流式直写文件，并限制并行核数避免拖慢主机。"""
    out_dir = log_dir or cfg.artifacts
    out_dir.mkdir(parents=True, exist_ok=True)
    effective_jobs = _default_build_jobs(jobs)
    if mode == "workspace":
        cmds = workspace_build_commands(cfg, jobs=effective_jobs)
    elif mode == "target":
        cmds = target_build_commands(cfg, build_pods=build_pods, jobs=effective_jobs)
    else:
        return {"ok": False, "error": f"unknown build mode: {mode}"}

    steps: list[dict[str, Any]] = []
    for index, cmd in enumerate(cmds):
        log_path = out_dir / f"ios-build-{mode}-{index}.log"
        proc = run_cmd(cmd, runner=runner, cwd=cfg.project_dir, timeout=3600, log_file=log_path)
        steps.append(
            {
                "cmd": cmd,
                "returncode": proc["returncode"],
                "ok": proc["ok"],
                "log": str(log_path),
            }
        )
        if not proc["ok"]:
            return {
                "ok": False,
                "mode": mode,
                "jobs": effective_jobs,
                "steps": steps,
                "app_path": str(cfg.app_path),
                "app_exists": cfg.app_path.is_dir(),
            }

    return {
        "ok": all(step["ok"] for step in steps),
        "mode": mode,
        "jobs": effective_jobs,
        "steps": steps,
        "app_path": str(cfg.app_path),
        "app_exists": cfg.app_path.is_dir(),
        "note": "workspace builds may place the .app in DerivedData; resolve via xcodebuild -showBuildSettings",
    }


def install_app(
    cfg: IOSSimConfig,
    *,
    app_path: str | Path | None = None,
    runner: Runner | None = None,
) -> dict[str, Any]:
    target = str(app_path or cfg.app_path)
    res = run_cmd(
        simctl_cmd("install", cfg.simulator_udid, target),
        runner=runner,
        timeout=180,
    )
    return {
        "ok": res["ok"],
        "app_path": target,
        "returncode": res["returncode"],
        "output": (res["stdout"] + res["stderr"]).strip(),
    }


def launch_app(
    cfg: IOSSimConfig,
    *,
    bundle_id: str = "",
    args: Iterable[str] = (),
    runner: Runner | None = None,
) -> dict[str, Any]:
    bid = bundle_id or cfg.bundle_id
    cmd = simctl_cmd("launch", cfg.simulator_udid, bid, *args)
    res = run_cmd(cmd, runner=runner, timeout=90)
    return {
        "ok": res["ok"],
        "bundle_id": bid,
        "pid": (res["stdout"] or "").strip(),
        "output": (res["stdout"] + res["stderr"]).strip(),
    }


def terminate_app(
    cfg: IOSSimConfig, *, bundle_id: str = "", runner: Runner | None = None
) -> dict[str, Any]:
    bid = bundle_id or cfg.bundle_id
    res = run_cmd(simctl_cmd("terminate", cfg.simulator_udid, bid), runner=runner, timeout=60)
    return {"ok": res["ok"], "bundle_id": bid, "output": (res["stdout"] + res["stderr"]).strip()}


def screenshot(
    cfg: IOSSimConfig, out_path: str | Path, *, runner: Runner | None = None
) -> dict[str, Any]:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    res = run_cmd(simctl_cmd("io", cfg.simulator_udid, "screenshot", str(path)), runner=runner, timeout=60)
    return {
        "ok": res["ok"] and path.is_file(),
        "path": str(path),
        "bytes": path.stat().st_size if path.is_file() else 0,
        "output": (res["stdout"] + res["stderr"]).strip(),
    }


def agent_device_args(cfg: IOSSimConfig, args: Iterable[str], *, json_output: bool = True) -> list[str]:
    """构造 agent-device 命令，显式绑定 iOS 模拟器 UDID。"""
    argv = [
        "node",
        cfg.agent_device_bin,
        *[str(a) for a in args],
        "--platform",
        "ios",
        "--udid",
        cfg.simulator_udid,
    ]
    if json_output:
        argv.append("--json")
    return argv


def _list_crash_reports(crash_dir: Path | None = None) -> set[str]:
    target = crash_dir or (Path.home() / "Library" / "Logs" / "DiagnosticReports")
    try:
        if not target.is_dir():
            return set()
        return {p.name for p in target.iterdir() if p.suffix in (".ips", ".crash")}
    except OSError:
        return set()


def is_app_alive(cfg: IOSSimConfig, *, bundle_id: str = "", runner: Runner | None = None) -> bool:
    bid = bundle_id or cfg.bundle_id
    res = run_cmd(
        simctl_cmd("spawn", cfg.simulator_udid, "launchctl", "list"),
        runner=runner,
        timeout=15,
    )
    if not res["ok"]:
        return False
    for line in res["stdout"].splitlines():
        if bid in line:
            parts = line.split()
            return bool(parts and parts[0].isdigit())
    return False


def agent_device(
    cfg: IOSSimConfig,
    args: Iterable[str],
    *,
    runner: Runner | None = None,
    timeout: int = 180,
    json_output: bool = True,
) -> dict[str, Any]:
    cmd = agent_device_args(cfg, args, json_output=json_output)
    res = run_cmd(cmd, runner=runner, timeout=timeout)
    parsed: Any = None
    text = (res["stdout"] or "").strip()
    if json_output and text:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            # 某些子命令会在 JSON 前输出进度行，取最后一个可解析 JSON 对象防前导日志干扰
            dec = json.JSONDecoder()
            for idx in range(len(text) - 1, -1, -1):
                if text[idx] == "{":
                    try:
                        parsed, _ = dec.raw_decode(text, idx)
                        break
                    except json.JSONDecodeError:
                        continue
    ok = bool(res["ok"])
    # 防假绿：CLI 返回 0 但 JSON 业务层明确报错时仍判失败
    if ok and isinstance(parsed, dict):
        if parsed.get("ok") is False or parsed.get("success") is False or parsed.get("error"):
            ok = False
    return {
        "ok": ok,
        "cmd": cmd,
        "returncode": res["returncode"],
        "stdout": res["stdout"],
        "stderr": res["stderr"],
        "json": parsed,
    }


_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


def run_flow(
    cfg: IOSSimConfig,
    steps: list[dict[str, Any]],
    *,
    out_dir: str | Path | None = None,
    runner: Runner | None = None,
    log_name: str = "ios-flow.json",
    shutdown_after: bool = False,
    require_assertions: bool = False,
    crash_dir: Path | None = None,
) -> dict[str, Any]:
    """执行声明式步骤列表（含断言原语、崩溃/活体检测、流式落盘与可选自动关机释放内存）。

    支持的 step:
      - {"action": "agent", "args": ["open", "<bundleId>", "--foreground"]}
      - {"action": "simctl", "args": ["launch", "<udid>", "<bundleId>"]}
      - {"action": "screenshot", "name": "01-home.png"}
      - {"action": "sleep", "seconds": 1.5}
      - {"action": "note", "text": "..."}
      - {"action": "assert_text_present", "text": "EbikeOps"}
      - {"action": "assert_text_absent", "text": "鉴权失败"}
      - {"action": "assert_no_cjk"}
      - {"action": "assert_app_alive"}
      - {"action": "assert_no_crash"}
    """
    target_dir = (Path(out_dir) if out_dir else cfg.artifacts / "flow").resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = target_dir / "ios-flow.jsonl"
    baseline_crashes = _list_crash_reports(crash_dir)
    last_snapshot_text = ""
    assertions_passed = 0
    assertions_failed = 0
    results: list[dict[str, Any]] = []
    failed = False

    try:
        with jsonl_path.open("w", encoding="utf-8") as stream:
            for idx, step in enumerate(steps):
                action = str(step.get("action", "")).lower()
                if failed:
                    rec: dict[str, Any] = {"index": idx, "action": action, "skipped": True}
                    results.append(rec)
                    stream.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    continue

                try:
                    if action == "agent":
                        res = agent_device(cfg, step.get("args", []), runner=runner, timeout=int(step.get("timeout", 180)))
                        raw_out = str(res.get("stdout") or "")
                        if raw_out:
                            last_snapshot_text = raw_out
                        # 内存中仅保留截断摘要，避免长 flow 累积数 MB 无障碍树 JSON
                        compact_res = {
                            "ok": res.get("ok"),
                            "returncode": res.get("returncode"),
                            "stdout_preview": raw_out[:400],
                            "stderr_preview": str(res.get("stderr") or "")[:400],
                        }
                        rec = {"index": idx, "action": action, **compact_res}
                    elif action == "simctl":
                        raw_args = [str(a).replace("$UDID", cfg.simulator_udid) for a in step.get("args", [])]
                        res = run_cmd(simctl_cmd(*raw_args), runner=runner, timeout=int(step.get("timeout", 120)))
                        rec = {
                            "index": idx,
                            "action": action,
                            "ok": res["ok"],
                            "returncode": res["returncode"],
                            "stdout_preview": str(res["stdout"])[:400],
                            "stderr_preview": str(res["stderr"])[:400],
                        }
                    elif action == "screenshot":
                        name = str(step.get("name", f"step-{idx}.png"))
                        shot_path = (target_dir / name).resolve()
                        if target_dir not in shot_path.parents:
                            rec = {"index": idx, "action": action, "ok": False, "error": f"unsafe screenshot path: {name}"}
                        else:
                            rec = {"index": idx, "action": action, **screenshot(cfg, shot_path, runner=runner)}
                    elif action == "sleep":
                        seconds = float(step.get("seconds", 1))
                        time.sleep(seconds)
                        rec = {"index": idx, "action": action, "ok": True, "seconds": seconds}
                    elif action == "note":
                        rec = {"index": idx, "action": action, "ok": True, "note": str(step.get("text", ""))}
                    elif action == "assert_text_present":
                        needle = str(step.get("text", ""))
                        ok = bool(needle) and needle in last_snapshot_text
                        assertions_passed += int(ok)
                        assertions_failed += int(not ok)
                        rec = {"index": idx, "action": action, "ok": ok, "expected_text": needle}
                    elif action == "assert_text_absent":
                        needle = str(step.get("text", ""))
                        ok = bool(needle) and needle not in last_snapshot_text
                        assertions_passed += int(ok)
                        assertions_failed += int(not ok)
                        rec = {"index": idx, "action": action, "ok": ok, "forbidden_text": needle}
                    elif action == "assert_no_cjk":
                        hits = _CJK_RE.findall(last_snapshot_text)
                        ok = len(hits) == 0
                        assertions_passed += int(ok)
                        assertions_failed += int(not ok)
                        rec = {"index": idx, "action": action, "ok": ok, "cjk_hits": hits[:10]}
                    elif action == "assert_app_alive":
                        ok = is_app_alive(cfg, runner=runner)
                        assertions_passed += int(ok)
                        assertions_failed += int(not ok)
                        rec = {"index": idx, "action": action, "ok": ok}
                    elif action == "assert_no_crash":
                        new_crashes = sorted(_list_crash_reports(crash_dir) - baseline_crashes)
                        ok = len(new_crashes) == 0
                        assertions_passed += int(ok)
                        assertions_failed += int(not ok)
                        rec = {"index": idx, "action": action, "ok": ok, "new_crashes": new_crashes}
                    else:
                        rec = {"index": idx, "action": action, "ok": False, "error": f"unknown action: {action}"}
                except (ValueError, TypeError) as exc:
                    rec = {"index": idx, "action": action, "ok": False, "error": f"invalid step parameter: {exc}"}

                results.append(rec)
                stream.write(json.dumps(rec, ensure_ascii=False) + "\n")
                stream.flush()
                if not rec.get("ok"):
                    failed = True
    finally:
        if shutdown_after:
            shutdown(cfg, runner=runner)

    new_crash_reports = sorted(_list_crash_reports(crash_dir) - baseline_crashes)
    verdict = "PASS"
    guard_reasons: list[str] = []
    if failed:
        verdict = "FAIL"
        guard_reasons.append("step_failed")
    if new_crash_reports:
        verdict = "FAIL"
        guard_reasons.append("new_crash_report_detected")
    if require_assertions and assertions_passed == 0:
        verdict = "UNVERIFIABLE"
        guard_reasons.append("zero_passing_assertions")

    report = {
        "ok": verdict == "PASS",
        "verdict": verdict,
        "guard_reasons": guard_reasons,
        "assertions_passed": assertions_passed,
        "assertions_failed": assertions_failed,
        "new_crash_reports": new_crash_reports,
        "device": cfg.simulator_udid,
        "bundle_id": cfg.bundle_id,
        "out_dir": str(target_dir),
        "stream_log": str(jsonl_path),
        "steps": results,
    }
    (target_dir / log_name).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _parse_pref_value(raw_value: str) -> tuple[str, Any]:
    """解析 `int:4` / `bool:YES` / `array:a,b` / 普通字符串值。"""
    if raw_value.startswith("int:"):
        return "int", raw_value[4:]
    if raw_value.startswith("bool:"):
        return "bool", raw_value[5:]
    if raw_value.startswith("array:"):
        return "array", [v for v in raw_value[6:].split(",") if v != ""]
    return "string", raw_value


def _pref_write_args(key: str, raw_value: str) -> list[str]:
    """把 `key=int:4` / `key=array:a,b` / `key=str` 解析成 defaults write 参数。"""
    kind, value = _parse_pref_value(raw_value)
    if kind == "array":
        return [key, "-array", *value]
    return [key, f"-{kind}", value]


def _plutil_args(key: str, raw_value: str) -> list[str]:
    kind, value = _parse_pref_value(raw_value)
    if kind == "array":
        return ["-replace", key, "-json", json.dumps(value, ensure_ascii=False)]
    flag = "-integer" if kind == "int" else f"-{kind}"
    return ["-replace", key, flag, value]


def set_app_preferences(
    cfg: IOSSimConfig,
    entries: Iterable[str],
    *,
    bundle_id: str = "",
    runner: Runner | None = None,
) -> dict[str, Any]:
    """预置 App UserDefaults（环境/语言/区号等），避免手工点击切换。

    iOS 模拟器沙盒 App 的 UserDefaults 位于数据容器
    `Library/Preferences/<bundle>.plist`，`simctl spawn defaults write <bundle>`
    只写模拟器全局域，不会进入 App 沙盒。因此优先直接 plutil 改容器 plist，
    并重启 cfprefsd；改完建议先 terminate App 再重新 launch。
    """
    bid = bundle_id or cfg.bundle_id
    results: list[dict[str, Any]] = []
    container = run_cmd(
        simctl_cmd("get_app_container", cfg.simulator_udid, bid, "data"),
        runner=runner,
        timeout=30,
    )
    plist_path = ""
    if container["ok"]:
        candidate = Path(container["stdout"].strip()) / "Library" / "Preferences" / f"{bid}.plist"
        if candidate.is_file():
            plist_path = str(candidate)
    if not plist_path:
        return {
            "ok": False,
            "bundle_id": bid,
            "plist": "",
            "error": "app sandbox plist not found; launch app once before calling ios-prefs (refusing silent global defaults write)",
            "results": results,
        }
    for entry in entries:
        if "=" not in entry:
            return {"ok": False, "error": f"invalid preference entry: {entry}", "results": results}
        key, value = entry.split("=", 1)
        cmd = ["/usr/bin/plutil", *_plutil_args(key, value), plist_path]
        res = run_cmd(cmd, runner=runner, timeout=30)
        results.append(
            {
                "key": key,
                "value": value,
                "ok": res["ok"],
                "output": (res["stdout"] + res["stderr"]).strip(),
                "target": plist_path,
            }
        )
        if not res["ok"]:
            return {"ok": False, "bundle_id": bid, "results": results}
    kill_res = run_cmd(
        simctl_cmd("spawn", cfg.simulator_udid, "killall", "cfprefsd"),
        runner=runner,
        timeout=15,
    )
    return {
        "ok": True,
        "bundle_id": bid,
        "plist": plist_path,
        "cfprefsd_restarted": kill_res["ok"],
        "results": results,
    }


def _dir_size_bytes(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                continue
    return total


def cleanup_temp_artifacts(
    artifact_dir: Path,
    *,
    keep_apps: int = 2,
    keep_logs_days: int = 7,
    apply: bool = False,
) -> dict[str, Any]:
    """安全巡检与定期清理 qa-agent 临时文件（默认 dry-run，仅作用于白名单临时产物）。

    白名单清理项：
    - `tmp-patch*` / `stub-old-*`（历史静态库 patch 解包残留）
    - `ios-build-copy/iOS/localPod/*.bak-*`（历史 SampleAppBle 备份）
    - `artifacts/` 下陈旧备份包（`*.backup*` / `*.before-*` / `*.unsigned-*` / `*.tencent-*`，保留最新 `keep_apps` 个）
    - 超过 `keep_logs_days` 天的 `*.log` 文件
    严禁自动删除 `business-repo-moved/`、`_backup/`、`shots/`、`REPORT.md` 或当前 `saas.app`/`inspections.app`。
    """
    if not artifact_dir.is_dir():
        return {"ok": True, "mode": "apply" if apply else "dry-run", "candidates": [], "reclaimed_bytes": 0}

    candidates: list[dict[str, Any]] = []
    manual_review: list[dict[str, Any]] = []
    cutoff_ts = time.time() - max(0, keep_logs_days) * 86400

    for entry in sorted(artifact_dir.iterdir()):
        if entry.name.startswith("tmp-patch") or entry.name.startswith("stub-old-"):
            candidates.append({"path": str(entry), "kind": "temp_dir", "bytes": _dir_size_bytes(entry)})
        elif entry.name == "business-repo-moved":
            manual_review.append({"path": str(entry), "kind": "moved_repo_backup", "bytes": _dir_size_bytes(entry)})
        elif entry.is_file() and entry.suffix == ".log":
            try:
                st = entry.stat()
                if st.st_mtime < cutoff_ts:
                    candidates.append({"path": str(entry), "kind": "stale_log", "bytes": st.st_size})
            except OSError:
                continue

    lp_dir = artifact_dir / "ios-build-copy" / "iOS" / "localPod"
    if lp_dir.is_dir():
        for entry in sorted(lp_dir.iterdir()):
            if ".bak-" in entry.name:
                candidates.append({"path": str(entry), "kind": "stub_backup", "bytes": _dir_size_bytes(entry)})

    art_sub = artifact_dir / "artifacts"
    if art_sub.is_dir():
        backup_markers = ("backup", ".before-", ".unsigned-", ".tencent-")
        backups = [
            e
            for e in art_sub.iterdir()
            if e.is_dir() and any(mk in e.name for mk in backup_markers)
        ]
        backups.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in backups[max(0, keep_apps) :]:
            candidates.append({"path": str(stale), "kind": "stale_app_backup", "bytes": _dir_size_bytes(stale)})

    total_bytes = sum(int(c["bytes"]) for c in candidates)
    removed: list[str] = []
    errors: list[str] = []

    if apply:
        resolved_root = artifact_dir.resolve()
        for c in candidates:
            target = Path(c["path"]).resolve()
            if resolved_root not in target.parents:
                errors.append(f"refused_outside_artifact_dir:{target}")
                continue
            try:
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                elif target.exists() or target.is_symlink():
                    target.unlink()
                removed.append(str(target))
            except OSError as exc:
                errors.append(f"remove_failed:{target}:{exc}")

    return {
        "ok": len(errors) == 0,
        "mode": "apply" if apply else "dry-run",
        "artifact_dir": str(artifact_dir),
        "keep_apps": keep_apps,
        "keep_logs_days": keep_logs_days,
        "candidate_count": len(candidates),
        "reclaimable_bytes": total_bytes,
        "reclaimable_mb": round(total_bytes / (1024 * 1024), 2),
        "removed_count": len(removed),
        "errors": errors,
        "candidates": candidates,
        "manual_review": manual_review,
    }
