"""跨端设备验证统一抽象（engines/core/device_adapter.py，Phase 2B）。

目标：让 Android（adb / uiautomator / e2e-assets）与 iOS（simctl / Maestro / WDA）
共享同一套标准化动作契约，并把双端截图 + 无障碍树接入同一套 testkit（D11 跨源截断检测）。
"""
from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class DeviceTarget:
    platform: str          # "android" | "ios"
    device_id: str         # adb serial or iOS simulator UDID
    app_id: str            # packageId or bundleId


class DeviceAdapter(ABC):
    """跨端设备适配器基类（确定性执行，无模型决策）。"""

    def __init__(self, target: DeviceTarget, runner: Callable[..., Any] | None = None) -> None:
        self.target = target
        self._run = runner or subprocess.run

    @abstractmethod
    def preflight(self) -> bool:
        """检查目标设备是否在线且就绪。"""

    @abstractmethod
    def launch(self, activity_or_url: str = "") -> bool:
        """启动被测应用。"""

    @abstractmethod
    def screenshot(self, out_path: Path) -> bool:
        """采集屏幕截图到指定路径。"""

    @abstractmethod
    def inject_debug_mock(self, payload_b64: str) -> bool:
        """向 Debug 包注入本地 Mock 状态（仅 Debug 构建生效）。"""


class AndroidDeviceAdapter(DeviceAdapter):
    def _adb(self, args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
        cmd = ["adb"]
        if self.target.device_id:
            cmd += ["-s", self.target.device_id]
        cmd += args
        return self._run(cmd, capture_output=True, text=True, timeout=timeout)

    def preflight(self) -> bool:
        r = self._adb(["get-state"], timeout=10)
        return r.returncode == 0 and "device" in (r.stdout or "")

    def launch(self, activity_or_url: str = "") -> bool:
        if activity_or_url:
            r = self._adb(["shell", "am", "start", "-n", f"{self.target.app_id}/{activity_or_url}"])
        else:
            r = self._adb(["shell", "monkey", "-p", self.target.app_id, "-c", "android.intent.category.LAUNCHER", "1"])
        return r.returncode == 0

    def screenshot(self, out_path: Path) -> bool:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        r = self._adb(["exec-out", "screencap", "-p"], timeout=20)
        return r.returncode == 0

    def inject_debug_mock(self, payload_b64: str) -> bool:
        r = self._adb([
            "shell", "am", "broadcast",
            "-p", self.target.app_id,
            "-a", "com.agenthub.debug.MOCK_STATE",
            "--es", "payload_b64", payload_b64,
        ])
        return r.returncode == 0 and "result=0" in (r.stdout or "")


class IosDeviceAdapter(DeviceAdapter):
    def _simctl(self, args: list[str], timeout: int = 20) -> subprocess.CompletedProcess:
        return self._run(["xcrun", "simctl", *args], capture_output=True, text=True, timeout=timeout)

    def preflight(self) -> bool:
        r = self._simctl(["list", "devices", "booted"])
        if r.returncode != 0:
            return False
        if self.target.device_id:
            return self.target.device_id in (r.stdout or "")
        return "(Booted)" in (r.stdout or "")

    def launch(self, activity_or_url: str = "") -> bool:
        dev = self.target.device_id or "booted"
        if activity_or_url and "://" in activity_or_url:
            r = self._simctl(["openurl", dev, activity_or_url])
        else:
            r = self._simctl(["launch", dev, self.target.app_id])
        return r.returncode == 0

    def screenshot(self, out_path: Path) -> bool:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        dev = self.target.device_id or "booted"
        r = self._simctl(["io", dev, "screenshot", str(out_path)])
        return r.returncode == 0

    def inject_debug_mock(self, payload_b64: str) -> bool:
        dev = self.target.device_id or "booted"
        url = f"agenthub-debug://mock?payload_b64={payload_b64}"
        r = self._simctl(["openurl", dev, url])
        return r.returncode == 0


def create_adapter(target: DeviceTarget, runner: Callable[..., Any] | None = None) -> DeviceAdapter:
    p = (target.platform or "").strip().lower()
    if p == "android":
        return AndroidDeviceAdapter(target, runner=runner)
    if p == "ios":
        return IosDeviceAdapter(target, runner=runner)
    raise ValueError(f"不支持的设备平台: {target.platform!r}")
