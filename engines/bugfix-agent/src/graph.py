"""验证子图构建 — 直线旅程的图化（dispatcher 循环，无自愈）。

route() 是本图唯一"决策点"：判定用代码，不交给模型。
未知 action 落入 interact 默认分支并会在节点内 KeyError 显式失败——
比静默跳过更安全（失败要显式）。
"""
from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import VerifierState


def route(state):
    """调度器路由：自愈挂起→诊断；preflight 已 FAIL 或 steps 读完→finalize；否则按 action 分发。"""
    if state.get("retry_pending"):            # M2：上一步失败待诊断自愈
        return "diagnose"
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
    return "interact"                          # tap_text/input_text/tap/swipe/back/wait...


def build_graph():
    g = StateGraph(VerifierState)
    g.add_node("preflight", nodes.preflight_node)
    g.add_node("dispatcher", nodes.dispatcher_node)
    g.add_node("launch", nodes.launch_node)
    g.add_node("interact", nodes.interact_node)
    g.add_node("permission", nodes.permission_node)
    g.add_node("shot", nodes.shot_node)
    g.add_node("assert", nodes.assert_node)
    g.add_node("diagnose", nodes.diagnose_node)
    g.add_node("finalize", nodes.finalize_node)

    g.add_edge(START, "preflight")
    g.add_edge("preflight", "dispatcher")
    g.add_conditional_edges("dispatcher", route)
    for n in ("launch", "interact", "permission", "shot", "assert"):
        g.add_edge(n, "dispatcher")
    g.add_edge("diagnose", "dispatcher")       # M2 自愈环：诊断后回调度器重跑本步
    g.add_edge("finalize", END)
    return g.compile()
