#!/usr/bin/env python3
"""静态架构门禁对抗自测（证明 check_graphs 不是纸糊的假门禁）。

构造 5 类真实坏样本 + 1 类健康样本，验证 check_graphs 100% 精准拦截违例且不误报。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_graphs as CG  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool) -> None:
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


def _make_engine(base: Path, name: str, graph_src: str, nodes_src: str, llm_src: str = "") -> Path:
    ed = base / name
    p = ed / "src" / "pipeline"
    p.mkdir(parents=True, exist_ok=True)
    (p / "graph.py").write_text(graph_src, encoding="utf-8")
    (p / "nodes.py").write_text(nodes_src, encoding="utf-8")
    if llm_src:
        (p / "llm.py").write_text(llm_src, encoding="utf-8")
    return ed


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # 1. 悬空目标节点必须拦截
        e1 = _make_engine(
            tmp, "dangling-eng",
            """
def build_graph():
    g.add_node("a", nodes.a_node)
    g.add_node("report", nodes.report_node)
    g.add_conditional_edges("a", fn, {"ok": "report", "bad": "finalize"})
""",
            "def a_node(s): return {}\ndef report_node(s): return {}\n",
        )
        errs1 = CG.check_engine_graph(e1)
        check("对抗 1：悬空目标节点 `finalize` → 拦截", any("悬空节点" in e for e in errs1))

        # 2. 条件边缺 path_map 必须拦截
        e2 = _make_engine(
            tmp, "no-pathmap-eng",
            """
def build_graph():
    g.add_node("a", nodes.a_node)
    g.add_node("b", nodes.b_node)
    g.add_conditional_edges("a", fn)
""",
            "def a_node(s): return {}\ndef b_node(s): return {}\n",
        )
        errs2 = CG.check_engine_graph(e2)
        check("对抗 2：条件边缺显式 path_map → 拦截", any("缺少显式 path_map" in e for e in errs2))

        # 3. _abort() 节点无条件直连下游副作用节点 → 拦截穿透
        e3 = _make_engine(
            tmp, "abort-penetration",
            """
def build_graph():
    g.add_node("precheck", nodes.precheck_node)
    g.add_node("version", nodes.version_node)
    g.add_node("report", nodes.report_node)
    g.add_edge("precheck", "version")
    g.add_edge("version", "report")
""",
            """
def precheck_node(s):
    return _abort(s, "R1", "failed")
def version_node(s): return {}
def report_node(s): return {}
""",
        )
        errs3 = CG.check_engine_graph(e3)
        check("对抗 3：_abort() 节点无条件穿透下游 → 拦截", any("穿透高危" in e for e in errs3))

        # 4. 写 outcome=BLOCKED 无条件穿透 → 拦截
        e4 = _make_engine(
            tmp, "outcome-penetration",
            """
def build_graph():
    g.add_node("triage", nodes.triage_node)
    g.add_node("investigate", nodes.investigate_node)
    g.add_node("finalize", nodes.finalize_node)
    g.add_edge("triage", "investigate")
""",
            """
def triage_node(s):
    return {"outcome": "BLOCKED"}
def investigate_node(s): return {}
def finalize_node(s): return {}
""",
        )
        errs4 = CG.check_engine_graph(e4)
        check("对抗 4：outcome=BLOCKED 无条件穿透 → 拦截", any("穿透高危" in e for e in errs4))

        # 5. 健康图（abort_or + 显式 path_map）→ 0 违规
        e5 = _make_engine(
            tmp, "healthy-eng",
            """
def build_graph():
    g.add_node("precheck", nodes.precheck_node)
    g.add_node("version", nodes.version_node)
    g.add_node("report", nodes.report_node)
    g.add_conditional_edges("precheck", *abort_or("version", fallback="report"))
    g.add_edge("version", "report")
    g.add_edge("report", END)
""",
            """
def precheck_node(s):
    return _abort(s, "R1", "failed")
def version_node(s): return {}
def report_node(s): return {}
""",
            llm_src="from core.llm_client import chat_with_failover\n",
        )
        errs5 = CG.check_engine_graph(e5)
        check("正例 5：带 abort_or 短路的健康图 → 0 违规", len(errs5) == 0)

        # 6. 脆弱正则 LLM 客户端 → 拦截
        _make_engine(
            tmp, "bad-llm",
            "def build_graph(): pass\n",
            "",
            llm_src='import re\ndef f(x): return re.search(r"\\{.*\\}", x, re.S)\n',
        )
        llm_errs = CG.check_llm_clients(tmp)
        check("对抗 6：未用 core.llm_client 且含贪婪正则 → 双项拦截",
              any("未接入共享内核" in e for e in llm_errs) and any("脆弱贪婪正则" in e for e in llm_errs))

        # 7. 重复 Skill name → 拦截
        sroot = tmp / "skills"
        (sroot / "a").mkdir(parents=True)
        (sroot / "b").mkdir(parents=True)
        (sroot / "a" / "SKILL.md").write_text("---\nname: dup-skill\ndescription: x\n---\n", encoding="utf-8")
        (sroot / "b" / "SKILL.md").write_text("---\nname: dup-skill\ndescription: y\n---\n", encoding="utf-8")
        serrs, _ = CG.check_skills_frontmatter(sroot)
        check("对抗 7：重复 Skill name → 拦截", any("重复 Skill name" in e for e in serrs))

        # 8. State TypedDict 漏声明字段 → 拦截（防 LangGraph 静默丢键）
        s_eng = _make_engine(
            tmp, "missing-state-key",
            "def build_graph(): pass\n",
            "def intake_node(state):\n    return {'undeclared_field': 123, 'stage': 'S0'}\n",
        )
        (s_eng / "src" / "pipeline" / "state.py").write_text(
            "from typing import TypedDict\nclass MyState(TypedDict, total=False):\n    stage: str\n",
            encoding="utf-8",
        )
        st_errs = CG.check_state_keys(tmp)
        check("对抗 8：节点返回未在 State TypedDict 声明的键 → 拦截",
              any("undeclared_field" in e for e in st_errs))

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
