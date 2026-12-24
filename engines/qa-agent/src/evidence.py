"""Phase 1：证据包哈希签名清单 + Mock 残留洁净门禁 + 复用 engines/core/verify_contract。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

CORE_DIR = Path(__file__).resolve().parents[2]
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from core.verify_contract import enforce_verdict, evaluate_pair_verification, is_report_fresh  # noqa: E402

_MOCK_RESIDUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("debug_mock_receiver", re.compile(r"\bE2eDebugMockReceiver\b")),
    ("mock_header", re.compile(r"X-QA-Mock")),
    ("payload_b64_hook", re.compile(r"com\.agenthub\.debug\.MOCK_STATE")),
    ("mock_flag_comment", re.compile(r"\b(?:TEMP_MOCK|DO_NOT_COMMIT_MOCK|MOCK_ONLY|DEBUG_MOCK_DATA)\b")),
    ("force_mock_flag", re.compile(r"\bforceMock\b")),
    ("mock_artifact_ref", re.compile(r"\bmock_(?:rules\.json|hits\.jsonl)\b")),
)

_MOCK_FILENAME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("mock_receiver_file", re.compile(r"E2eDebugMockReceiver", re.IGNORECASE)),
    ("mock_rules_file", re.compile(r"(?:^|/)mock_(?:rules\.json|hits\.jsonl)$", re.IGNORECASE)),
    ("debug_mock_file", re.compile(r"(?:^|/)(?:temp|debug)_mock", re.IGNORECASE)),
)

_MAX_UNTRACKED_SCAN_BYTES = 2 * 1024 * 1024


def isolated_git_env() -> dict[str, str]:
    """返回隔离系统/全局 gitconfig 的环境变量（兼容沙盒与无 HOME 的 CI）。"""
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_evidence_manifest(
    evidence_dir: Path,
    *,
    tapd_id: str = "",
    git_sha: str = "",
    apk_path: Path | None = None,
    mock_tier: str = "REAL_ENV",
    out_path: Path | None = None,
) -> dict[str, Any]:
    """为本轮截图与同刻抓包 JSON 生成 SHA256 签名清单，防“A 包测完贴 B 包图”。"""
    items: list[dict[str, Any]] = []
    for p in sorted(evidence_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".json"):
            continue
        if p.name == "evidence_manifest.json":
            continue
        items.append(
            {
                "name": str(p.relative_to(evidence_dir)),
                "size": p.stat().st_size,
                "sha256": sha256_file(p),
                "mtime": round(p.stat().st_mtime, 2),
            }
        )
    sha_groups: dict[str, list[str]] = {}
    for item in items:
        sha_groups.setdefault(item["sha256"], []).append(item["name"])
    duplicate_groups = [names for names in sha_groups.values() if len(names) > 1]
    manifest: dict[str, Any] = {
        "tapd_id": tapd_id,
        "git_sha": git_sha,
        "mock_tier": mock_tier,
        "apk_sha256": sha256_file(apk_path) if (apk_path and apk_path.is_file()) else "",
        "file_count": len(items),
        "empty": len(items) == 0,
        "duplicate_sha256_groups": duplicate_groups,
        "files": items,
    }
    target = out_path or (evidence_dir / "evidence_manifest.json")
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _scan_text_for_mock(text: str, hits: list[dict[str, str]], *, source: str = "") -> None:
    for ln in text.splitlines():
        for name, pat in _MOCK_RESIDUE_PATTERNS:
            if pat.search(ln):
                entry = {"rule": name, "line": ln.strip()[:160]}
                if source:
                    entry["file"] = source
                hits.append(entry)


def check_git_diff_clean_of_mock(
    repo_path: Path,
    base_ref: str = "HEAD",
    *,
    include_untracked: bool = True,
    timeout: int = 60,
) -> dict[str, Any]:
    """提交前机械检查（Fail-Closed）：严禁业务仓库残留 Mock 代码/接收器/未跟踪临时文件。

    优化点：
    - 流式逐行读取 `git diff`，大仓库重构不把整份 diff 读进内存；
    - 补充扫描未跟踪新增文件（`git ls-files --others --exclude-standard`）；
    - 非 git 仓或命令超时返回 `clean=False` + `error`，绝不静默放行。
    """
    hits: list[dict[str, str]] = []
    untracked_scanned = 0
    untracked_skipped_large: list[str] = []

    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            ["git", "-C", str(repo_path), "diff", "--no-color", base_ref],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=isolated_git_env(),
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith("+") and not line.startswith("+++"):
                content = line[1:]
                for name, pat in _MOCK_RESIDUE_PATTERNS:
                    if pat.search(content):
                        hits.append({"rule": name, "line": content.strip()[:160]})
        proc.wait(timeout=timeout)
        stderr_txt = (proc.stderr.read() if proc.stderr else "").strip()
        if proc.returncode != 0:
            return {
                "repo": str(repo_path),
                "clean": False,
                "error": f"git diff failed (rc={proc.returncode}): {stderr_txt[:240]}",
                "hit_count": len(hits),
                "hits": hits,
            }
    except subprocess.TimeoutExpired:
        if proc is not None:
            proc.kill()
            proc.wait(timeout=5)
        return {
            "repo": str(repo_path),
            "clean": False,
            "error": f"git diff timed out after {timeout}s",
            "hit_count": len(hits),
            "hits": hits,
        }
    except OSError as exc:
        return {
            "repo": str(repo_path),
            "clean": False,
            "error": f"git diff os error: {exc}",
            "hit_count": len(hits),
            "hits": hits,
        }
    finally:
        if proc is not None:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    if include_untracked:
        try:
            res = subprocess.run(
                ["git", "-C", str(repo_path), "ls-files", "--others", "--exclude-standard"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=timeout,
                env=isolated_git_env(),
            )
            if res.returncode == 0:
                for rel in res.stdout.splitlines():
                    rel = rel.strip()
                    if not rel:
                        continue
                    for rule_name, fpat in _MOCK_FILENAME_PATTERNS:
                        if fpat.search(rel):
                            hits.append({"rule": rule_name, "file": rel, "line": rel})
                    fp = repo_path / rel
                    if not fp.is_file():
                        continue
                    try:
                        if fp.stat().st_size > _MAX_UNTRACKED_SCAN_BYTES:
                            untracked_skipped_large.append(rel)
                            continue
                        raw = fp.read_bytes()
                        if b"\x00" in raw[:4096]:
                            continue
                        _scan_text_for_mock(raw.decode("utf-8", errors="ignore"), hits, source=rel)
                        untracked_scanned += 1
                    except OSError:
                        hits.append({"rule": "unreadable_untracked_file", "file": rel, "line": rel})
            else:
                return {
                    "repo": str(repo_path),
                    "clean": False,
                    "error": f"git ls-files failed (rc={res.returncode}): {res.stderr.strip()[:240]}",
                    "hit_count": len(hits),
                    "hits": hits,
                }
        except (subprocess.TimeoutExpired, OSError) as exc:
            return {
                "repo": str(repo_path),
                "clean": False,
                "error": f"git ls-files error: {exc}",
                "hit_count": len(hits),
                "hits": hits,
            }

    return {
        "repo": str(repo_path),
        "base_ref": base_ref,
        "include_untracked": include_untracked,
        "untracked_scanned": untracked_scanned,
        "untracked_skipped_large": untracked_skipped_large,
        "clean": len(hits) == 0,
        "hit_count": len(hits),
        "hits": hits,
    }


__all__ = [
    "build_evidence_manifest",
    "check_git_diff_clean_of_mock",
    "enforce_verdict",
    "evaluate_pair_verification",
    "is_report_fresh",
    "isolated_git_env",
    "sha256_file",
]
