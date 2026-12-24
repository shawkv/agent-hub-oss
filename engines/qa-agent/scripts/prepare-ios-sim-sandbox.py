#!/usr/bin/env python3
"""Prepare a simulator-buildable sandbox copy of ManagerApp iOS under agent-hub.

ManagerApp iOS contains several device-only static archives / prebuilt frameworks:
  * Pods: Tencent-MapSDK (QMapKit/QMapFoundationKit/...), UMAPM, UMDevice
  * project root: Tbit.framework, UMCommon.framework
  * localPod: XCBLETool.framework (device-only), SampleAppBle.framework (arm64 iOS + no simulator build)
and asserts `EXCLUDED_ARCHS[sdk=iphonesimulator*] = arm64` (designed for old x86_64 simulator).

This script NEVER touches the business repo. It copies `iOS/` into an agent-hub sandbox,
rewrites `flutter_application_path` to the modified Flutter worktree, converts the arm64
device objects' LC_BUILD_VERSION/LC_VERSION_MIN_IPHONEOS to IOSSIMULATOR platform, builds a
simulator-compatible SampleAppBle stub from the shipped swiftinterface, and runs `pod install`.

Usage:
  python3 prepare-ios-sim-sandbox.py
  python3 prepare-ios-sim-sandbox.py --src <ios-worktree>/iOS --dst <agent-hub>/data/ios-verify/ios-build-copy/iOS
  python3 prepare-ios-sim-sandbox.py --skip-pod-install

After this, build with:
  engines/qa-agent/scripts/ios-sim.sh ios-build --mode workspace \
    --worktree <agent-hub>/data/ios-verify/ios-build-copy
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

AGENT_HUB_ROOT = Path(__file__).resolve().parents[3]


def _load_local_ios_config() -> dict[str, Any]:
    raw_path = os.environ.get("QA_IOS_CONFIG", "").strip()
    cfg_path = Path(raw_path).expanduser() if raw_path else (AGENT_HUB_ROOT / "data" / "ios-verify" / "config.json")
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


_LOCAL_CFG = _load_local_ios_config()
_LOCAL_WORKTREE = str(_LOCAL_CFG.get("worktree") or "")
DEFAULT_SRC = os.environ.get("QA_IOS_WORKTREE") or (f"{_LOCAL_WORKTREE}/iOS" if _LOCAL_WORKTREE else "")
DEFAULT_DST = str(AGENT_HUB_ROOT / "data" / "ios-verify" / "ios-build-copy" / "iOS")
DEFAULT_FLUTTER = os.environ.get("QA_FLUTTER_PROJECT") or str(_LOCAL_CFG.get("flutter_project") or "")


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def patch_macho_object(data: bytes) -> tuple[bytes, str]:
    """Convert an arm64 object's platform to IOSSIMULATOR (platform 7)."""
    if data[:4] != b"\xcf\xfa\xed\xfe":
        return data, "nonmacho"
    data = bytearray(data)
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    cmds, off = [], 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        cmds.append(bytearray(data[off : off + cmdsize]))
        off += cmdsize

    def cmd_id(c: bytearray) -> int:
        return struct.unpack_from("<I", c, 0)[0]

    if any(cmd_id(c) == 0x32 for c in cmds):
        changed = False
        for c in cmds:
            if cmd_id(c) == 0x32 and struct.unpack_from("<I", c, 8)[0] != 7:
                struct.pack_into("<I", c, 8, 7)
                changed = True
        if changed:
            new = b"".join(bytes(c) for c in cmds)
            data[32 : 32 + len(new)] = new
        return bytes(data), "build_version"

    idx = next((i for i, c in enumerate(cmds) if cmd_id(c) == 0x25), None)
    if idx is None:
        return bytes(data), "no_version_min"
    ver, sdk = struct.unpack_from("<II", cmds[idx], 8)
    bv = bytearray(struct.pack("<IIIIII", 0x32, 24, 7, ver, sdk, 0))
    hint_idx = next(
        (i for i, c in enumerate(cmds) if cmd_id(c) == 0x2E and i != idx), None
    )
    if hint_idx is not None:
        cmds[idx] = bv
        cmds.pop(hint_idx)
        new = b"".join(bytes(c) for c in cmds)
        data[32 : 32 + sizeofcmds] = new + b"\0" * (sizeofcmds - len(new))
        struct.pack_into("<II", data, 16, len(cmds), len(new))
        return bytes(data), "drop_hint"
    # No LC_LINKER_OPTIMIZATION_HINT room: expand load commands by 8 bytes and
    # shift every file offset in LC_SEGMENT_64 / LC_SYMTAB / LC_DYSYMTAB.
    cmds[idx] = bv
    delta = 8
    for c in cmds:
        cid = cmd_id(c)
        if cid == 0x19:  # LC_SEGMENT_64
            fileoff, filemsoff = struct.unpack_from("<QQ", c, 40)
            struct.pack_into("<QQ", c, 40, fileoff + delta, filemsoff + delta)
            nsects = struct.unpack_from("<I", c, 64)[0]
            for j in range(nsects):
                so = 72 + j * 80
                sec_off = struct.unpack_from("<I", c, so + 48)[0]
                reloff = struct.unpack_from("<I", c, so + 56)[0]
                if sec_off:
                    struct.pack_into("<I", c, so + 48, sec_off + delta)
                if reloff:
                    struct.pack_into("<I", c, so + 56, reloff + delta)
        elif cid == 0x2:  # LC_SYMTAB
            symoff, nsyms, stroff, strsize = struct.unpack_from("<IIII", c, 8)
            struct.pack_into(
                "<IIII",
                c,
                8,
                symoff + delta if symoff else 0,
                nsyms,
                stroff + delta if stroff else 0,
                strsize,
            )
        elif cid == 0xB:  # LC_DYSYMTAB
            vals = list(struct.unpack_from("<18I", c, 8))
            for k in (6, 8, 10, 12, 14, 16):
                if vals[k]:
                    vals[k] += delta
            struct.pack_into("<18I", c, 8, *vals)
    new = b"".join(bytes(c) for c in cmds)
    data = bytearray(data[:32]) + new + data[32 + sizeofcmds :]
    struct.pack_into("<II", data, 16, len(cmds), len(new))
    return bytes(data), "shifted"


def iter_ar_members(path: Path) -> Iterator[tuple[str, bytes]]:
    """流式遍历 ar 归档成员，避免把整份大静态库多次复制到内存。"""
    with path.open("rb") as fh:
        magic = fh.read(8)
        if magic != b"!<arch>\n":
            raise ValueError("not ar archive")
        while True:
            hdr = fh.read(60)
            if len(hdr) < 60:
                break
            name = hdr[:16].strip()
            size = int(hdr[48:58].strip())
            payload = fh.read(size)
            if size & 1:
                fh.read(1)
            if name in (b"/", b"//", b"__.SYMDEF", b"__.SYMDEF SORTED", b"__.SYMDEF_64", b"__.SYMDEF_64 SORTED"):
                continue
            if name.startswith(b"#1/"):
                n = int(name[3:])
                name = payload[:n].rstrip(b"\0")
                payload = payload[n:]
            nm = name.decode("utf-8", "replace").strip()
            if "SYMDEF" in nm:
                continue
            yield nm, payload


def patch_static_archive(path: Path) -> dict[str, int]:
    """Replace a device-only arm64 static archive with simulator-platform arm64 objects.

    使用 TemporaryDirectory 自动清理所有中间 .o / thin.a / patched.a，避免磁盘膨胀。
    """
    if not path.is_file():
        return {}
    ftype = run(["file", "-b", str(path)]).stdout
    if "ar archive" not in ftype:
        return {}
    with tempfile.TemporaryDirectory(prefix="qa_ar_patch_") as td:
        work = Path(td)
        if "universal binary" in ftype:
            archive_src = work / "thin.a"
            run(["lipo", str(path), "-thin", "arm64", "-output", str(archive_src)])
        else:
            archive_src = path
        stats: dict[str, int] = {}
        files: list[Path] = []
        for i, (nm, payload) in enumerate(iter_ar_members(archive_src)):
            if payload[:4] == b"\xcf\xfa\xed\xfe":
                newp, st = patch_macho_object(payload)
            else:
                newp, st = payload, "nonmacho"
            stats[st] = stats.get(st, 0) + 1
            base = Path(nm).name or f"m{i}"
            if not base.endswith(".o"):
                base = f"m{i}_{base}.o"
            fp = work / f"{i:04d}_{base}"
            fp.write_bytes(newp)
            files.append(fp)
        newa = work / "patched.a"
        run(["libtool", "-static", "-o", str(newa), *[str(f) for f in files]])
        shutil.copy2(newa, path)
        return stats


def _detect_swift_version_banner() -> tuple[str, str]:
    """自动检测本机 Swift 版本与编译器版本号，替代硬编码 6.2.4。"""
    try:
        out = subprocess.check_output(["xcrun", "swift", "--version"], text=True, stderr=subprocess.STDOUT)
        first = out.splitlines()[0].strip()
        m = re.search(r"Apple Swift version (\d+\.\d+(?:\.\d+)?)", first)
        if m:
            return first, m.group(1)
    except (subprocess.SubprocessError, OSError):
        pass
    return (
        "Apple Swift version 6.2.4 effective-5.10 (swiftlang-6.2.4.1.4 clang-1700.6.4.2)",
        "6.2.4",
    )


def build_sample-app_sim_stub(src_fw: Path, dst_fw: Path) -> None:
    """Build vessel for SampleAppBle.framework usable by arm64 simulator builds（原地替换，不堆积 .bak 目录）。"""
    with tempfile.TemporaryDirectory(prefix="qa_sample-app_stub_") as td:
        stage_fw = Path(td) / dst_fw.name
        (stage_fw / "Modules" / "SampleAppBle.swiftmodule").mkdir(parents=True)
        shutil.copy2(src_fw / "Info.plist", stage_fw / "Info.plist")
        run(["vtool", "-arch", "arm64", "-set-build-version", "iossim", "15.6", "26.2", "-replace", "-o", str(stage_fw / "SampleAppBle"), str(src_fw / "SampleAppBle")])
        os.chmod(stage_fw / "SampleAppBle", 0o755)
        run(["codesign", "-s", "-", "--force", str(stage_fw / "SampleAppBle")])
        src_iface = src_fw / "Modules" / "SampleAppBle.swiftmodule" / "arm64-apple-ios.swiftinterface"
        if src_iface.is_file():
            text = src_iface.read_text(encoding="utf-8")
            text = text.replace("-target arm64-apple-ios15.6", "-target arm64-apple-ios15.6-simulator")
            banner, ver = _detect_swift_version_banner()
            text = re.sub(r"Apple Swift version [^\n]+", banner, text, count=1)
            text = re.sub(r"-interface-compiler-version\s+\S+", f"-interface-compiler-version {ver}", text)
            # 接口文件仅 re-export SwiftProtobuf，未实际使用其类型；移除避免跨模块版本校验失败
            text = text.replace("@_exported import SwiftProtobuf\n", "")
            dst_iface = stage_fw / "Modules" / "SampleAppBle.swiftmodule" / "arm64-apple-ios-simulator.swiftinterface"
            dst_iface.write_text(text, encoding="utf-8")
        if dst_fw.exists():
            shutil.rmtree(dst_fw)
        shutil.copytree(stage_fw, dst_fw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=DEFAULT_SRC)
    ap.add_argument("--dst", default=DEFAULT_DST)
    ap.add_argument("--flutter", default=DEFAULT_FLUTTER)
    ap.add_argument("--skip-pod-install", action="store_true")
    args = ap.parse_args()
    src, dst = Path(args.src), Path(args.dst)
    if not (src / "inspections").is_dir():
        sys.exit(f"invalid --src: {src}")
    dst.mkdir(parents=True, exist_ok=True)
    # 复制同级脚本与资源（sibling preCheck.sh/logoList.sh 是 saas target 构建脚本依赖）
    for name in ("preCheck.sh", "logoList.sh", "sipsImage.sh", "prepareIcons", "target.appiconset"):
        s = src / name
        d = dst / name
        if not s.exists():
            continue
        if s.is_dir():
            if not d.exists():
                shutil.copytree(s, d, symlinks=True)
        else:
            shutil.copy2(s, d)
    ins_dst = dst / "inspections"
    if not ins_dst.exists():
        shutil.copytree(
            src / "inspections",
            ins_dst,
            symlinks=True,
            ignore=shutil.ignore_patterns("build", "Pods", "Podfile.lock"),
        )
    lp_dst = dst / "localPod"
    if not lp_dst.exists():
        shutil.copytree(src / "localPod", lp_dst, symlinks=True)
    # 重写临时 Podfile：Flutter 使用指定工作树；git worktree 的 .git 是文件，hooks 守护
    podfile = ins_dst / "Podfile"
    if podfile.is_file():
        text = podfile.read_text(encoding="utf-8")
        lines = []
        for line in text.splitlines():
            if line.strip().startswith("flutter_application_path ="):
                line = f"flutter_application_path = '{args.flutter}'"
            lines.append(line)
        text = "\n".join(lines) + "\n"
        text = text.replace(
            "if Dir.exist?(hooks_src)",
            "if File.directory?(File.join(repo_root, '.git')) && Dir.exist?(hooks_src)",
        )
        podfile.write_text(text, encoding="utf-8")
    # SampleAppBle + XCBLETool simulator 化（自动清理临时目录）
    build_sample-app_sim_stub(
        src / "localPod" / "SampleAppBle.framework",
        lp_dst / "SampleAppBle.framework",
    )
    patch_static_archive(lp_dst / "XCBLETool.framework" / "XCBLETool")
    patch_static_archive(ins_dst / "Tbit.framework" / "Tbit")
    patch_static_archive(ins_dst / "UMCommon.framework" / "UMCommon")
    if not args.skip_pod_install:
        env = dict(os.environ)
        # 海外通版使用 Google Maps：Podfile 仅在 XA_GMAP_DEMO=1 时叠加 GoogleMaps / Google-Maps-iOS-Utils
        env["XA_GMAP_DEMO"] = "1"
        pod = shutil.which("pod") or "/opt/homebrew/bin/pod"
        subprocess.run([pod, "install"], cwd=ins_dst, env=env, check=True)
    # Pods 内各静态 archive 逐对象转换平台
    pods = ins_dst / "Pods"
    archive_paths = [
        pods / "Tencent-MapFoundation" / "QMapFoundationKit.framework" / "QMapFoundationKit",
        pods / "Tencent-MapSDK" / "QMapKit.framework" / "QMapKit",
        pods / "Tencent-MapVisualPlugin" / "QMapVisualPlugin.framework" / "QMapVisualPlugin",
        pods / "Tencent-MapUtils" / "QMapSDKUtils.framework" / "QMapSDKUtils",
        pods / "UMAPM" / "UMAPM_1.7.0" / "UMAPM.framework" / "UMAPM",
        pods / "UMDevice" / "UMDevice_2.2.1" / "UMDevice.framework" / "UMDevice",
    ]
    for apath in archive_paths:
        stats = patch_static_archive(apath)
        if stats:
            print(f"patched {apath.name}: {stats}")
    print(f"sandbox ready: {dst}")
    print("build: engines/qa-agent/scripts/ios-sim.sh ios-build --mode workspace --worktree " + str(dst.parent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
