"""release-agent 主图（V1 = R0-R7）。

条件边：任一闸门未批准或任一阶段返回非空 outcome（ABORTED/BLOCKED）→ 立即短路到 report 节点收口，
绝不穿透到下游副作用节点；所有条件边显式声明 path_map，杜绝 unknown channel。
路由与放行永不交给模型——条件边只读 State 确定性字段。
"""
import os
import sys

from langgraph.graph import END, START, StateGraph

# 引入共享防穿透守卫内核（engines/core）
_ENGINES_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _ENGINES_ROOT not in sys.path:
    sys.path.insert(0, _ENGINES_ROOT)

from core.graph_guards import abort_or, approval_or  # noqa: E402
from . import nodes  # noqa: E402
from .state import ReleaseState  # noqa: E402


def build_graph():
    g = StateGraph(ReleaseState)
    g.add_node("intake", nodes.intake_node)
    g.add_node("precheck", nodes.precheck_node)
    g.add_node("version", nodes.version_node)
    g.add_node("build", nodes.build_node)
    g.add_node("artifact", nodes.artifact_node)
    g.add_node("gate2", nodes.gate2_node)
    g.add_node("upload", nodes.upload_node)
    g.add_node("verify", nodes.verify_node)
    g.add_node("report", nodes.report_node)

    g.add_edge(START, "intake")
    g.add_conditional_edges("intake", *approval_or("gate1", "precheck", fallback="report"))
    g.add_conditional_edges("precheck", *abort_or("version", fallback="report"))
    g.add_conditional_edges("version", *abort_or("build", fallback="report"))
    g.add_conditional_edges("build", *abort_or("artifact", fallback="report"))
    g.add_conditional_edges("artifact", *abort_or("gate2", fallback="report"))
    g.add_conditional_edges("gate2", *approval_or("gate2", "upload", fallback="report"))
    g.add_conditional_edges("upload", *abort_or("verify", fallback="report"))
    g.add_edge("verify", "report")
    g.add_edge("report", END)
    return g
