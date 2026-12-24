"""story-agent 主图（V1 = S0-S3）。

条件边：闸门未批准 → finalize（ABORTED）；S4-S9 节点位是 V2/V3 范围，图上不占位。
判定原则：路由与放行永不交给模型——所有条件边读 State 的确定性字段。
"""
import os
import sys

from langgraph.graph import END, START, StateGraph

_ENGINES_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _ENGINES_ROOT not in sys.path:
    sys.path.insert(0, _ENGINES_ROOT)

from core.graph_guards import abort_or  # noqa: E402
from . import nodes  # noqa: E402
from .state import StoryState  # noqa: E402


def after_gate1(state):
    return "reviewpack" if state.get("approvals", {}).get("gate1") else "finalize"


def after_gate2(state):
    return "finalize"       # V1 无论批准与否都在 finalize 收敛（批准→DONE，否决→ABORTED）


def build_graph():
    g = StateGraph(StoryState)
    g.add_node("intake", nodes.intake_node)
    g.add_node("clause", nodes.clause_node)
    g.add_node("gate1", nodes.gate1_node)
    g.add_node("reviewpack", nodes.reviewpack_node)
    g.add_node("reviewconfirm", nodes.reviewconfirm_node)
    g.add_node("feature", nodes.feature_node)
    g.add_node("gate2", nodes.gate2_node)
    g.add_node("finalize", nodes.finalize_node)

    g.add_edge(START, "intake")
    g.add_conditional_edges("intake", *abort_or("clause", fallback="finalize"))
    g.add_conditional_edges("clause", *abort_or("gate1", fallback="finalize"))
    g.add_conditional_edges("gate1", after_gate1, {"reviewpack": "reviewpack", "finalize": "finalize"})
    g.add_edge("reviewpack", "reviewconfirm")
    g.add_edge("reviewconfirm", "feature")
    g.add_edge("feature", "gate2")
    g.add_conditional_edges("gate2", after_gate2, {"finalize": "finalize"})
    g.add_edge("finalize", END)
    return g
