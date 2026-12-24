"""bugfix-agent 主图 — 路由全部是代码（确定性护栏），LLM 只在分析节点内。

图结构（P0-P9，3 个人工闸门 interrupt）：

START → intake → triage → investigate → classify ─B→ gate1 ─┐
                                        └─A────────────────┤
                                                            ▼
                       fixaudit → verify → score → lesson ─→ gatecheck ─GO→ gate2 ─approved→ execute
                                            ▲                │NO-GO          └未授权→ finalize
                                            │                ▼
                                            └retry──── nogotry ─abort→ finalize
execute → gate3 ─confirmed→ submit → finalize → END
   └未确认→ finalize

lesson 未闭环（required 且未 passed）→ finalize（BLOCKED）：V6§9 未落规则不视为会话结束。
"""
import os
import sys

from langgraph.graph import END, START, StateGraph

_ENGINES_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _ENGINES_ROOT not in sys.path:
    sys.path.insert(0, _ENGINES_ROOT)

from core.graph_guards import abort_or  # noqa: E402
from . import nodes  # noqa: E402
from .state import PipelineState  # noqa: E402


def after_classify(state):
    return "gate1" if state.get("ab_class") == "B" else "fixaudit"


def after_gate1(state):
    return "fixaudit" if state.get("approvals", {}).get("gate1") else "finalize"


def after_lesson(state):
    les = state.get("lesson", {})
    if les.get("required") and not les.get("passed"):
        return "finalize"          # 未落规则不得继续（finalize 会标记 BLOCKED）
    return "gatecheck"


def after_gatecheck(state):
    return "gate2" if state.get("gate", {}).get("verdict") == "GO" else "nogotry"


def after_nogotry(state):
    return "fixaudit" if not state.get("outcome") else "finalize"


def after_gate2(state):
    return "execute" if state.get("approvals", {}).get("gate2") else "finalize"


def after_gate3(state):
    return "submit" if state.get("gate3_comment") else "finalize"


def build_graph():
    g = StateGraph(PipelineState)
    g.add_node("intake", nodes.intake_node)
    g.add_node("triage", nodes.triage_node)
    g.add_node("investigate", nodes.investigate_node)
    g.add_node("classify", nodes.classify_node)
    g.add_node("gate1", nodes.gate1_node)
    g.add_node("fixaudit", nodes.fixaudit_node)
    g.add_node("verify", nodes.verify_node)
    g.add_node("score", nodes.score_node)
    g.add_node("lesson", nodes.lesson_node)
    g.add_node("gatecheck", nodes.gatecheck_node)
    g.add_node("nogotry", nodes.nogotry_node)
    g.add_node("gate2", nodes.gate2_node)
    g.add_node("execute", nodes.execute_node)
    g.add_node("gate3", nodes.gate3_node)
    g.add_node("submit", nodes.submit_node)
    g.add_node("finalize", nodes.finalize_node)

    g.add_edge(START, "intake")
    g.add_edge("intake", "triage")
    g.add_conditional_edges("triage", *abort_or("investigate", fallback="finalize"))
    g.add_conditional_edges("investigate", *abort_or("classify", fallback="finalize"))
    g.add_conditional_edges("classify", after_classify, {"gate1": "gate1", "fixaudit": "fixaudit"})
    g.add_conditional_edges("gate1", after_gate1, {"fixaudit": "fixaudit", "finalize": "finalize"})
    g.add_edge("fixaudit", "verify")
    g.add_edge("verify", "score")
    g.add_edge("score", "lesson")
    g.add_conditional_edges("lesson", after_lesson, {"gatecheck": "gatecheck", "finalize": "finalize"})
    g.add_conditional_edges("gatecheck", after_gatecheck, {"gate2": "gate2", "nogotry": "nogotry"})
    g.add_conditional_edges("nogotry", after_nogotry, {"fixaudit": "fixaudit", "finalize": "finalize"})
    g.add_conditional_edges("gate2", after_gate2, {"execute": "execute", "finalize": "finalize"})
    g.add_edge("execute", "gate3")
    g.add_conditional_edges("gate3", after_gate3, {"submit": "submit", "finalize": "finalize"})
    g.add_edge("submit", "finalize")
    g.add_edge("finalize", END)
    return g          # 不在此 compile：调用方需挂 checkpointer（见 run.py）
