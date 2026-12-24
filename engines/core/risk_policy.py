"""确定性风险指纹评估引擎（engines/core/risk_policy.py）。

定位：支撑信任等级从 TL0/TL1 演进到 TL2/TL3（风险分层自动化，缓解审批疲劳）：
- 低风险只读/本地测试/单测动作可自动执行；
- 高风险路径（布局/公共组件/网络/地图/围栏/权限/蓝牙/构建签名）或主分支/发版动作，
  无论信任等级如何均强制保留人工闸门，绝不把红线托付给概率。
"""
from __future__ import annotations

import re
from typing import Iterable, Sequence

# 与 pipeline/gate-check.sh 条件 8 高风险路径同源
HIGH_RISK_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"res[^/]*/layout/", "UI 布局 XML"),
    (r"/(component|common|base|constant|widget|helper|models|util)/", "公共组件/基础库"),
    (r"/(service|repository|net|aop)/", "服务/网络异步链路"),
    (r"/view/fragment/(map|homeV2)/", "首页/地图核心链路"),
    (r"/fence/", "围栏核心逻辑"),
    (r"(permission|bluetooth|/ble/|camera)", "权限/蓝牙/硬件能力"),
    (r"(AndroidManifest\.xml|build\.gradle(\.kts)?|Podfile|Info\.plist|keystore|signing)", "构建/清单/签名配置"),
)

PROTECTED_BRANCH_PATTERNS: tuple[str, ...] = (
    r"^main$",
    r"^master(/.*)?$",
    r"^release(/.*)?$",
    r"^prod(/.*)?$",
)

READONLY_OPS = frozenset({"read", "diagnose", "lint", "unit_test", "e2e_dry_run", "e2e_replay", "static_audit"})
ALWAYS_HUMAN_OPS = frozenset({"release_upload", "merge_main", "force_push", "tapd_submit"})


def detect_high_risk_files(files_changed: Iterable[str]) -> list[dict[str, str]]:
    """返回命中高风险白名单的文件及原因。"""
    hits: list[dict[str, str]] = []
    for path in files_changed or ():
        s = str(path or "").strip()
        if not s:
            continue
        for pat, label in HIGH_RISK_PATTERNS:
            if re.search(pat, s, re.I):
                hits.append({"file": s, "category": label})
                break
    return hits


def is_protected_branch(branch: str) -> bool:
    b = (branch or "").strip()
    return any(re.match(pat, b, re.I) for pat in PROTECTED_BRANCH_PATTERNS)


def assess_risk(
    files_changed: Sequence[str],
    *,
    target_branch: str = "",
    ops: Sequence[str] = (),
    trust_level: str = "TL1",
    max_low_risk_files: int = 3,
) -> dict:
    """输出确定性风险评估与分操作放行清单（auto_allowed_ops / requires_human_ops）。"""
    files = [str(f).strip() for f in (files_changed or ()) if str(f).strip()]
    op_list = [str(o).strip() for o in (ops or ()) if str(o).strip()]
    reasons: list[str] = []

    high_hits = detect_high_risk_files(files)
    protected = is_protected_branch(target_branch)

    if protected:
        reasons.append(f"受保护主干/发版分支: {target_branch}")
    if any(op in ALWAYS_HUMAN_OPS for op in op_list):
        reasons.append("包含不可逆对外/主干操作")
    if high_hits:
        reasons.append(f"命中高风险区域 {len(high_hits)} 处: " + ", ".join(h["category"] for h in high_hits[:3]))
    if len(files) > max_low_risk_files:
        reasons.append(f"改动文件数 {len(files)} 超过阈值 {max_low_risk_files}")

    if protected or any(op in ALWAYS_HUMAN_OPS for op in op_list):
        level = "CRITICAL"
    elif high_hits or len(files) > max_low_risk_files:
        level = "HIGH"
    elif len(files) >= 2:
        level = "MEDIUM"
    else:
        level = "LOW"

    auto_allowed: list[str] = []
    requires_human: list[str] = []
    for op in op_list:
        if op in READONLY_OPS:
            auto_allowed.append(op)
        elif op in ALWAYS_HUMAN_OPS:
            requires_human.append(op)
        elif trust_level in ("TL2", "TL3") and level == "LOW" and op in ("commit_draft", "push_feature", "create_draft_mr"):
            auto_allowed.append(op)
        else:
            requires_human.append(op)

    return {
        "level": level,
        "trust_level": trust_level,
        "files_count": len(files),
        "high_risk_hits": high_hits,
        "protected_branch": protected,
        "reasons": reasons,
        "auto_allowed_ops": auto_allowed,
        "requires_human_ops": requires_human,
    }
