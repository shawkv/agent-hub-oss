"""M1 图构建 — 直线旅程的图化（含 dispatcher 循环，无自愈）。
路由函数 route() 是本图唯一"决策点"：按 idx 与 action 分发，或进入 finalize。
"""
from langgraph.graph import StateGraph, START, END

from .state import VerifierState
from . import nodes


def route(state):
    """调度器路由：读完所有步 → finalize；否则按 action 类型分发到对应节点。"""
    if state.get("verdict") == "FAIL":        # preflight 失败直接收尾
        return "finalize"
    steps = state["journey"]["steps"]
    if state["idx"] >= len(steps):
        return "finalize"
    act = steps[state["idx"]].get("action")
    if act == "launch":
        return "launch"
    if act == "allow_permissions":
        return "permission"
    if act == "screenshot":
        return "shot"
    if act == "assert_ocr":
        return "assert"
    return "interact"                          # tap_text/input_text/tap/swipe/back/wait


def build_graph():
    g = StateGraph(VerifierState)
    g.add_node("preflight", nodes.preflight_node)
    g.add_node("dispatcher", nodes.dispatcher_node)
    g.add_node("launch", nodes.launch_node)
    g.add_node("interact", nodes.interact_node)
    g.add_node("permission", nodes.permission_node)
    g.add_node("shot", nodes.shot_node)
    g.add_node("assert", nodes.assert_node)
    g.add_node("finalize", nodes.finalize_node)

    g.add_edge(START, "preflight")
    g.add_edge("preflight", "dispatcher")
    g.add_conditional_edges("dispatcher", route)
    for n in ("launch", "interact", "permission", "shot", "assert"):
        g.add_edge(n, "dispatcher")
    g.add_edge("finalize", END)
    return g.compile()
