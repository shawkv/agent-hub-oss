"""自动影响面图谱分析器（engines/core/impact_analyzer.py，Phase 2B）。

核心目标（杜绝「改 A 坏 B」）：
1. 从改动文件清单 / Git Diff 文本自动识别：
   - 跨端契约联动点（MethodChannel / EventChannel / FlutterPageRoute / 路由常量），检查跨端（Android/Flutter/iOS）是否成对变更；
   - 公共基座放大范围（common/base/util/net/map/permission/ble/flutter）；
   - 匹配 `pipeline/e2e-assets/ledger.json` 中受影响的回归资产（touchpoints + tags）；
2. 输出确定性 `impact-report` 结构，供 bugfix-agent / story-agent 自动驱动必跑测试集。
"""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

COMMON_BASE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"/(common|base|util|helper|widget|component|models|constant)/", "公共基础组件"),
    (r"/(net|service|repository|aop)/", "网络/服务/切面层"),
    (r"/(map|homeV2|fence)/", "地图/首页/围栏核心"),
    (r"(permission|bluetooth|/ble/|mmkv|login|auth)", "权限/蓝牙/存储/认证核心"),
    (r"(ChannelName|FlutterPageRoute|inspection_router|/flutter/)", "跨端桥接协议"),
)

# 从 diff 文本中抽取跨端契约符号（Channel 名、路由常量、MethodCall 方法名）
CROSS_PLATFORM_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"""["']([a-zA-Z0-9_.-]+/(?:channel|method|event|bridge)[a-zA-Z0-9_.-]*)["']"""),
    re.compile(r"""ChannelName\.([A-Za-z0-9_]+)"""),
    re.compile(r"""FlutterPageRoute\.([A-Za-z0-9_]+)"""),
    re.compile(r"""MethodChannel\(\s*[^,]+,\s*["']([^"']+)["']"""),
)


def _file_platform(path: str) -> str:
    p = path.lower()
    if p.endswith(".dart") or "flutter-module" in p or "inspections_flutter" in p:
        return "flutter"
    if p.endswith((".swift", ".m", ".mm", ".h")) or "/ios/" in p:
        return "ios"
    if p.endswith((".kt", ".java", ".xml", ".gradle", ".kts")) or "/android/" in p:
        return "android"
    return "other"


def extract_cross_platform_symbols(diff_text: str) -> list[str]:
    """从 git diff 中提取潜在跨端契约符号（Channel/Route 常量）。"""
    found: list[str] = []
    seen: set[str] = set()
    for line in (diff_text or "").splitlines():
        if not line.startswith(("+", "-")) or line.startswith(("+++", "---")):
            continue
        for pat in CROSS_PLATFORM_PATTERNS:
            for m in pat.finditer(line):
                sym = m.group(1).strip()
                if sym and sym not in seen:
                    seen.add(sym)
                    found.append(sym)
    return found


def select_impacted_assets(
    files_changed: Sequence[str],
    ledger: dict[str, Any],
    *,
    expand_on_common: bool = True,
) -> list[dict[str, Any]]:
    """根据改动文件与公共基座放大规则匹配 `e2e-assets/ledger.json` 中的 active 资产。"""
    files = [str(f).strip() for f in (files_changed or ()) if str(f).strip()]
    assets = [a for a in (ledger.get("assets") or []) if isinstance(a, dict) and a.get("status", "active") == "active"]
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _take(a: dict[str, Any], reason: str) -> None:
        aid = str(a.get("id") or "")
        if not aid or aid in seen:
            return
        seen.add(aid)
        chosen.append({"id": aid, "kind": a.get("kind", ""), "reason": reason})

    # 1. 直接 touchpoints 命中
    for a in assets:
        patterns = [p for p in (a.get("touchpoints") or []) if p]
        for f in files:
            name = Path(f).name
            if any(fnmatch.fnmatch(f, p) or fnmatch.fnmatch(name, p) for p in patterns):
                _take(a, f"touchpoint:{name}")
                break

    # 2. 若命中公共基座/跨端协议/地图权限核心，自动扩大回归范围
    if expand_on_common:
        common_hits = [
            label for f in files for pat, label in COMMON_BASE_PATTERNS if re.search(pat, f, re.I)
        ]
        if common_hits:
            for a in assets:
                _take(a, f"common_blast_radius:{common_hits[0]}")

    return chosen


def analyze_impact(
    files_changed: Sequence[str],
    *,
    diff_text: str = "",
    ledger: dict[str, Any] | None = None,
    ledger_path: Path | None = None,
) -> dict[str, Any]:
    """执行确定性影响面分析，输出跨端联动警告、公共基座命中与必跑回归资产清单。"""
    files = [str(f).strip() for f in (files_changed or ()) if str(f).strip()]
    platforms = sorted({_file_platform(f) for f in files if _file_platform(f) != "other"})

    common_hits: list[dict[str, str]] = []
    for f in files:
        for pat, label in COMMON_BASE_PATTERNS:
            if re.search(pat, f, re.I):
                common_hits.append({"file": f, "category": label})
                break

    cross_symbols = extract_cross_platform_symbols(diff_text)
    cross_warnings: list[str] = []
    if cross_symbols and len(platforms) <= 1:
        only_p = platforms[0] if platforms else "unknown"
        cross_warnings.append(
            f"检测到跨端契约符号变更 {cross_symbols}，但仅改动了单一端({only_p})，请核对对应端(Android/Flutter/iOS)是否需同步"
        )

    led_data = ledger
    if led_data is None and ledger_path is not None and ledger_path.is_file():
        try:
            led_data = json.loads(ledger_path.read_text(encoding="utf-8"))
        except ValueError:
            led_data = {"assets": []}
    impacted_assets = select_impacted_assets(files, led_data or {"assets": []})

    return {
        "files_count": len(files),
        "platforms_touched": platforms,
        "common_blast_hits": common_hits,
        "cross_platform_symbols": cross_symbols,
        "cross_platform_warnings": cross_warnings,
        "recommended_e2e_assets": impacted_assets,
        "recommended_asset_ids": [a["id"] for a in impacted_assets],
    }
