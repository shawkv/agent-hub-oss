"""通用状态机防穿透守卫基元（三大引擎与未来扩展引擎共用）。

铁律：
1. 任何节点只要写入非空 outcome（ABORTED / BLOCKED / FAILED），后续条件边必须立刻短路至收口节点，
   绝不允许穿透执行下游副作用节点（防 release-agent R1 失败穿透 R2 版本顺延类事故）。
2. 所有 add_conditional_edges 必须显式提供 path_map，杜绝悬空目标名被静默忽略（防 unknown channel）。
"""
from __future__ import annotations

from typing import Callable, Mapping


def abort_or(next_node: str, fallback: str = "report") -> tuple[Callable[[Mapping], str], dict[str, str]]:
    """返回 (router_fn, path_map)：state.outcome 非空时短路到 fallback，否则进入 next_node。"""
    def _route(state: Mapping) -> str:
        if state.get("outcome"):
            return fallback
        return next_node

    _route.__name__ = f"abort_or_{next_node}"
    return _route, {next_node: next_node, fallback: fallback}


def approval_or(
    gate_key: str,
    next_node: str,
    fallback: str = "finalize",
) -> tuple[Callable[[Mapping], str], dict[str, str]]:
    """返回 (router_fn, path_map)：仅当无异常终态且指定闸门获批时放行，否则短路到 fallback。"""
    def _route(state: Mapping) -> str:
        if state.get("outcome"):
            return fallback
        approvals = state.get("approvals") or {}
        return next_node if approvals.get(gate_key) else fallback

    _route.__name__ = f"approval_{gate_key}_or_{next_node}"
    return _route, {next_node: next_node, fallback: fallback}
