"""自测验证 e2e 优先：无显式 journey 时按改动文件自动选资产（无设备/无网络）。

覆盖：命中资产 → 自动 e2e-pool；无改动文件 / 无匹配资产 / 资产池异常 /
E2E_DISABLE=1 → 返回 None（回落到原有 adb journey 或人工申报通道）。
跑法: cd engines/bugfix-agent && .venv/bin/python tests/test_e2e_first.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import e2e_assets as EA                     # noqa: E402
from src.pipeline import nodes                       # noqa: E402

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


def main():
    old_select = EA.select

    # ---------- 1. 命中资产 → 自动 e2e-pool ----------
    try:
        EA.select = lambda files=None, ledger=None, ids=None: [
            {"id": "map-toolbar-guide-1247682"}]
        j = nodes._auto_e2e_journey(
            {"diff_audit": {"files": [".../HomeMapControlView.kt"]}})
        check("命中资产 → backend=e2e-pool", (j or {}).get("backend") == "e2e-pool")
        check("带上改动文件", (j or {}).get("files") == [".../HomeMapControlView.kt"])
        check("标记 auto（账本可区分来源）", (j or {}).get("auto") is True)
        check("记录命中的资产 id",
              (j or {}).get("assets") == ["map-toolbar-guide-1247682"])
    finally:
        EA.select = old_select

    # ---------- 2. 不该接管的情形一律返回 None ----------
    try:
        EA.select = lambda files=None, ledger=None, ids=None: [{"id": "x"}]
        check("无 diff 文件 → None", nodes._auto_e2e_journey({}) is None)
        check("diff_audit 为空 → None",
              nodes._auto_e2e_journey({"diff_audit": {}}) is None)
        check("files 为空数组 → None",
              nodes._auto_e2e_journey({"diff_audit": {"files": []}}) is None)
    finally:
        EA.select = old_select

    try:
        EA.select = lambda files=None, ledger=None, ids=None: []
        check("无匹配资产 → None（回落 adb/人工）",
              nodes._auto_e2e_journey({"diff_audit": {"files": ["a.kt"]}}) is None)
    finally:
        EA.select = old_select

    def _boom(*a, **k):
        raise RuntimeError("ledger 坏了")

    try:
        EA.select = _boom
        check("资产池异常 → None（不阻断主流程）",
              nodes._auto_e2e_journey({"diff_audit": {"files": ["a.kt"]}}) is None)
    finally:
        EA.select = old_select

    try:
        EA.select = lambda files=None, ledger=None, ids=None: [{"id": "x"}]
        with _EnvCtx(E2E_DISABLE="1"):
            check("E2E_DISABLE=1 → None",
                  nodes._auto_e2e_journey({"diff_audit": {"files": ["a.kt"]}}) is None)
    finally:
        EA.select = old_select

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())