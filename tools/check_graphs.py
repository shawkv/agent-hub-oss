#!/usr/bin/env python3
"""agent-hub 静态架构门禁（红牌 1 + 资产完整性校验，零第三方依赖）。

检查项（任一失败退出码 1，防历史事故二犯）：
1. 图节点与边完整性：
   - 扫描 engines/*/src/pipeline/graph.py
   - 所有 add_conditional_edges 必须显式传 path_map（或调用 abort_or/approval_or 解包），杜绝 unknown channel
   - 所有 add_edge / add_conditional_edges 的源/目标节点必须已通过 add_node 注册（或为 START/END）
2. 状态机防穿透守卫：
   - 扫描同目录 nodes.py 中返回 `_abort(...)` 或设置 `"outcome"` 的阶段节点
   - 若该节点存在无条件 add_edge 直连到非终态节点（非 finalize/report/END），立即拦截报错
3. E2E 回归资产池账本一致性：
   - pipeline/e2e-assets/ledger.json 无重复 id
   - active 资产的 script / config 文件在 runner/ 下真实存在，且 touchpoints 非空
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERMINAL_NODES = {"finalize", "report", "END"}


def _const_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in ("START", "END"):
        return node.id
    return None


def _nodes_writing_abort(nodes_file: Path) -> set[str]:
    """AST 找出 nodes.py 中可能写入 ABORTED/BLOCKED outcome 的节点函数名。"""
    if not nodes_file.is_file():
        return set()
    tree = ast.parse(nodes_file.read_text(encoding="utf-8"), filename=str(nodes_file))
    aborts: set[str] = set()
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or not fn.name.endswith("_node"):
            continue
        writes_abort = False
        for sub in ast.walk(fn):
            # 直接调用 _abort(...)
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "_abort":
                writes_abort = True
                break
            # 返回 dict 字面量含 "outcome": "ABORTED" / "BLOCKED"
            if isinstance(sub, ast.Dict):
                for k, v in zip(sub.keys, sub.values):
                    if (
                        k is not None
                        and _const_str(k) == "outcome"
                        and _const_str(v) in ("ABORTED", "BLOCKED", "FAILED")
                    ):
                        writes_abort = True
                        break
        if writes_abort:
            aborts.add(fn.name)
    return aborts


def check_engine_graph(engine_dir: Path) -> list[str]:
    errors: list[str] = []
    graph_file = engine_dir / "src" / "pipeline" / "graph.py"
    nodes_file = engine_dir / "src" / "pipeline" / "nodes.py"
    if not graph_file.is_file():
        return errors

    tree = ast.parse(graph_file.read_text(encoding="utf-8"), filename=str(graph_file))
    node_to_func: dict[str, str] = {}
    registered: set[str] = set()
    unconditional_edges: list[tuple[str, str, int]] = []
    conditional_edges: list[tuple[str, list[str], int]] = []

    for sub in ast.walk(tree):
        if not isinstance(sub, ast.Call) or not isinstance(sub.func, ast.Attribute):
            continue
        method = sub.func.attr
        if method == "add_node" and len(sub.args) >= 2:
            name = _const_str(sub.args[0])
            if name:
                registered.add(name)
                fn_arg = sub.args[1]
                if isinstance(fn_arg, ast.Attribute):
                    node_to_func[name] = fn_arg.attr
                elif isinstance(fn_arg, ast.Name):
                    node_to_func[name] = fn_arg.id
        elif method == "add_edge" and len(sub.args) >= 2:
            u, v = _const_str(sub.args[0]), _const_str(sub.args[1])
            if u and v:
                unconditional_edges.append((u, v, sub.lineno))
        elif method == "add_conditional_edges" and len(sub.args) >= 2:
            src = _const_str(sub.args[0])
            if not src:
                continue
            targets: list[str] = []
            # 形态 1：add_conditional_edges("x", fn, {"a": "a", "b": "b"})
            if len(sub.args) >= 3 and isinstance(sub.args[2], ast.Dict):
                for v in sub.args[2].values:
                    t = _const_str(v)
                    if t:
                        targets.append(t)
            # 形态 2：add_conditional_edges("x", *abort_or("next", fallback="report"))
            elif len(sub.args) == 2 and isinstance(sub.args[1], ast.Starred):
                call = sub.args[1].value
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                    if call.func.id == "abort_or" and call.args:
                        nxt = _const_str(call.args[0])
                        fb = "report"
                        for kw in call.keywords:
                            if kw.arg == "fallback" and _const_str(kw.value):
                                fb = _const_str(kw.value) or fb
                        if nxt:
                            targets.extend([nxt, fb])
                    elif call.func.id == "approval_or" and len(call.args) >= 2:
                        nxt = _const_str(call.args[1])
                        fb = "finalize"
                        for kw in call.keywords:
                            if kw.arg == "fallback" and _const_str(kw.value):
                                fb = _const_str(kw.value) or fb
                        if nxt:
                            targets.extend([nxt, fb])
            else:
                errors.append(
                    f"[{engine_dir.name}] graph.py:{sub.lineno} 条件边 `{src}` 缺少显式 path_map（防 unknown channel 静默丢弃）"
                )
            conditional_edges.append((src, targets, sub.lineno))

    valid_nodes = registered | {"START", "END"}
    for u, v, lineno in unconditional_edges:
        if u not in valid_nodes:
            errors.append(f"[{engine_dir.name}] graph.py:{lineno} add_edge 源节点 `{u}` 未注册")
        if v not in valid_nodes:
            errors.append(f"[{engine_dir.name}] graph.py:{lineno} add_edge 目标节点 `{v}` 未注册")

    for src, targets, lineno in conditional_edges:
        if src not in registered:
            errors.append(f"[{engine_dir.name}] graph.py:{lineno} 条件边源节点 `{src}` 未注册")
        for t in targets:
            if t not in valid_nodes:
                errors.append(
                    f"[{engine_dir.name}] graph.py:{lineno} 条件边 `{src}` -> `{t}` 目标未注册（悬空节点）"
                )

    abort_funcs = _nodes_writing_abort(nodes_file)
    for u, v, lineno in unconditional_edges:
        if u in TERMINAL_NODES or v in TERMINAL_NODES:
            continue
        fn_name = node_to_func.get(u, "")
        if fn_name in abort_funcs:
            errors.append(
                f"[{engine_dir.name}] graph.py:{lineno} 穿透高危：节点 `{u}`({fn_name}) 可写 ABORTED/BLOCKED，"
                f"但用无条件边直连下游 `{v}`；必须改用 abort_or('{v}', fallback=...) 短路守卫"
            )

    return errors


def check_e2e_ledger() -> list[str]:
    errors: list[str] = []
    ledger_file = ROOT / "pipeline" / "e2e-assets" / "ledger.json"
    runner_dir = ROOT / "pipeline" / "e2e-assets" / "runner"
    if not ledger_file.is_file():
        return [f"缺少 E2E 资产账本: {ledger_file}"]
    try:
        data = json.loads(ledger_file.read_text(encoding="utf-8"))
    except ValueError as exc:
        return [f"ledger.json 不是合法 JSON: {exc}"]

    seen: set[str] = set()
    for idx, asset in enumerate(data.get("assets") or []):
        aid = str(asset.get("id") or "").strip()
        if not aid:
            errors.append(f"[e2e-ledger] 第 {idx} 条资产缺少 id")
            continue
        if aid in seen:
            errors.append(f"[e2e-ledger] 重复资产 id: {aid}")
        seen.add(aid)
        if asset.get("status", "active") != "active":
            continue
        script = str(asset.get("script") or "").strip()
        config = str(asset.get("config") or "").strip()
        if not script or not (runner_dir / script).is_file():
            errors.append(f"[e2e-ledger] active 资产 `{aid}` 脚本不存在: {script}")
        if config and not (runner_dir / config).is_file():
            errors.append(f"[e2e-ledger] active 资产 `{aid}` 配置不存在: {config}")
        if not (asset.get("touchpoints") or []):
            errors.append(f"[e2e-ledger] active 资产 `{aid}` 缺少 touchpoints（零回归无法命中）")
    return errors


def check_llm_clients(engines_root: Path) -> list[str]:
    """Check 4: 所有引擎 llm.py 必须复用 core.llm_client 且禁止脆弱的贪婪正则 JSON 提取。"""
    errors: list[str] = []
    for llm_file in sorted(engines_root.glob("*/src/pipeline/llm.py")):
        eng = llm_file.parents[2].name
        text = llm_file.read_text(encoding="utf-8")
        if "core.llm_client" not in text:
            errors.append(f"[{eng}] llm.py 未接入共享内核 core.llm_client（禁止各引擎重复造网关轮子）")
        if r're.search(r"\{.*\}"' in text or r"re.search(r'\{.*\}'" in text:
            errors.append(f"[{eng}] llm.py 仍含脆弱贪婪正则 JSON 提取，必须改用 extract_json_value")
    return errors


def check_skills_frontmatter(skills_root: Path) -> tuple[list[str], list[str]]:
    """Check 5: 校验 hub/skills/*/SKILL.md 的 frontmatter 完整性与重名冲突。"""
    errors: list[str] = []
    warnings: list[str] = []
    if not skills_root.is_dir():
        return errors, warnings
    seen_names: dict[str, str] = {}
    for skill_md in sorted(skills_root.glob("*/SKILL.md")):
        folder = skill_md.parent.name
        if folder.startswith("_"):
            continue
        lines = skill_md.read_text(encoding="utf-8", errors="replace").splitlines()
        if not lines or lines[0].strip() != "---":
            warnings.append(f"[skills/{folder}] 缺少 YAML frontmatter 头部")
            continue
        name = ""
        desc = ""
        for line in lines[1:40]:
            if line.strip() == "---":
                break
            if line.startswith("name:"):
                name = line.split(":", 1)[1].strip().strip("\"'")
            elif line.startswith("description:"):
                desc = line.split(":", 1)[1].strip().strip("\"'")
        if not name:
            errors.append(f"[skills/{folder}] SKILL.md frontmatter 缺少 name")
        else:
            key = name.lower()
            if key in seen_names:
                errors.append(f"[skills/{folder}] 与 skills/{seen_names[key]} 存在重复 Skill name: `{name}`")
            else:
                seen_names[key] = folder
        if not desc:
            warnings.append(f"[skills/{folder}] SKILL.md frontmatter 缺少 description")
    return errors, warnings


def check_state_keys(engines_root: Path) -> list[str]:
    """Check 6: LangGraph TypedDict 防丢键静检（防 2026-10-16 漏声明字段被静默丢弃事故）。

    扫描每个引擎 `src/pipeline/state.py` 中 TypedDict 声明的字段集合，
    核对 `src/pipeline/nodes.py` 中所有 `*_node` 函数 return 字典字面量的字符串键，
    若返回了未在 State TypedDict 声明的 key，立即静态拦截报错。
    """
    errors: list[str] = []
    for state_file in sorted(engines_root.glob("*/src/pipeline/state.py")):
        eng = state_file.parents[2].name
        nodes_file = state_file.parent / "nodes.py"
        if not nodes_file.is_file():
            continue

        state_tree = ast.parse(state_file.read_text(encoding="utf-8"), filename=str(state_file))
        declared_keys: set[str] = set()
        for cls in state_tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            is_td = any(
                (isinstance(b, ast.Name) and b.id == "TypedDict")
                or (isinstance(b, ast.Attribute) and b.attr == "TypedDict")
                for b in cls.bases
            )
            if not is_td:
                continue
            for stmt in cls.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    declared_keys.add(stmt.target.id)

        if not declared_keys:
            continue

        nodes_tree = ast.parse(nodes_file.read_text(encoding="utf-8"), filename=str(nodes_file))
        for fn in nodes_tree.body:
            if not isinstance(fn, ast.FunctionDef) or not fn.name.endswith("_node"):
                continue
            for sub in ast.walk(fn):
                if isinstance(sub, ast.Return) and isinstance(sub.value, ast.Dict):
                    for k in sub.value.keys:
                        key_name = _const_str(k) if k is not None else None
                        if key_name and key_name not in declared_keys:
                            errors.append(
                                f"[{eng}] nodes.py:{sub.lineno} `{fn.name}` 返回未在 State TypedDict 声明的键 `{key_name}`（会被 LangGraph 静默丢弃）"
                            )
    return errors


def main() -> int:
    all_errors: list[str] = []
    engines_root = ROOT / "engines"
    engine_dirs = sorted(
        p for p in engines_root.iterdir()
        if p.is_dir() and (p / "src" / "pipeline" / "graph.py").is_file()
    )
    print(f"=== 静态架构门禁 check_graphs ({len(engine_dirs)} 引擎 + LLM + E2E 账本 + Skills) ===")
    for ed in engine_dirs:
        errs = check_engine_graph(ed)
        if errs:
            print(f"  ✗ {ed.name}: {len(errs)} 项违规")
            all_errors.extend(errs)
        else:
            print(f"  ✓ {ed.name}: 图结构与防穿透检查通过")

    llm_errs = check_llm_clients(engines_root)
    if llm_errs:
        print(f"  ✗ llm-clients: {len(llm_errs)} 项违规")
        all_errors.extend(llm_errs)
    else:
        print("  ✓ llm-clients: 共享网关与严格 JSON 解析规范通过")

    ledger_errs = check_e2e_ledger()
    if ledger_errs:
        print(f"  ✗ e2e-ledger: {len(ledger_errs)} 项违规")
        all_errors.extend(ledger_errs)
    else:
        print("  ✓ e2e-ledger: 资产引用与 touchpoints 完整性通过")

    skill_errs, skill_warns = check_skills_frontmatter(ROOT / "hub" / "skills")
    if skill_errs:
        print(f"  ✗ hub/skills: {len(skill_errs)} 项违规")
        all_errors.extend(skill_errs)
    else:
        print(f"  ✓ hub/skills: 无重名与缺 name 违规（提示 {len(skill_warns)} 条）")

    state_errs = check_state_keys(engines_root)
    if state_errs:
        print(f"  ✗ state-keys: {len(state_errs)} 项违规")
        all_errors.extend(state_errs)
    else:
        print("  ✓ state-keys: 三引擎 TypedDict 字段声明与节点返回一致")

    if all_errors:
        print("\n违规明细：")
        for e in all_errors:
            print(f"  - {e}")
        return 1
    print("\n结论: PASS (0 违规)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
