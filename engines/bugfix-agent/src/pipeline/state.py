"""PipelineState — bugfix-agent 主图状态契约。

reducer 语义：
  report / ledger_entries / errors 用 operator.add（节点只返回增量）；
  其余字段默认覆盖（阶段推进的单值状态）。
设计对齐 ai-automation-pipeline.md 4.7 证据账本 + RUN 断点续跑约定
（后者由 SqliteSaver checkpointer 取代，thread_id = run_id）。
"""
from typing import Annotated, TypedDict
import operator


class PipelineState(TypedDict, total=False):
    # --- 运行标识 ---
    run_id: str                      # thread_id，断点续跑键
    mode: str                        # live | replay
    replay: dict                     # replay 模式的既录事实 fixture
    ws: str                          # TAPD workspace
    stage: str                       # 当前阶段标记（P0..P9）
    enforce_high_risk: bool          # gate-check 条件8 强制位（默认 True；仅闸门人工放行可置 false）

    # --- P0 读单与项目识别 ---
    ticket: dict                     # {id, short_id, title, platform, url}
    project: dict                    # {name, repo_path, remotes_ok}

    # --- P1 分流与建分支 ---
    bug_type: str                    # online | iteration | UNKNOWN
    branch: dict                     # {name, compliant, created}

    # --- P2 排查与根因 ---
    root_cause: dict                 # {state(四态), summary, evidence_note}
    investigate_material: str        # 人工补充材料（工作台补充信息通道注入；喂 llm.diagnose + 复盘）

    # --- P3 定级 ---
    ab_class: str                    # A | B
    gate1_reason: str                # B 类需要确认的原因说明

    # --- P4 修复与 Diff 审计 ---
    diff_audit: dict                 # {passed, files, summary}

    # --- P5 验证 ---
    verify: dict                     # {status(五态), journey, summary, journey_result}
    verify_strategy: dict            # V6.2 验证分诊 {mode: V1|V2|V3|V4, reason, contract}

    # --- P6 门禁 v0.6.1 扩展（1085183 实测：缺键会被结构性 FAIL） ---
    zero_regression: dict            # 条件12 零回归三查 {semantic_boundary, conservation_evidence, gray_list}
    rag_queries: list                # 条件16 检索留痕（≥1 条）
    mr_audit: dict                   # 条件14 MR四件套 {commits, commits_expected, changes, changes_expected, merge_status, tickets_linked}
    entrypoints: list                # 条件19 入口覆盖矩阵 [{name, covered, note}]

    # --- P6 评分与确定性门禁 ---
    score: dict                      # {total, breakdown}
    gate: dict                       # {verdict, output, nogo_count}

    # --- P7 审查 ---
    review: dict                     # {conclusion, note}
    ci: dict                         # {build_green, regression_passed}（gate-check 条件6）
    precommit: dict                  # {blockers}（gate-check 条件9）

    # --- P8 写操作授权与执行 ---
    approvals: dict                  # {gate2_approved, ops}
    executed: dict                   # {commands, results}

    # --- P9 沉淀与提测 ---
    lesson: dict                     # {required, path, passed}
    gate3_comment: str               # TAPD 回填评论文本
    submission: dict                 # 提测表自动填充 {fields, ws, applied}（闸门③确认后写回）

    # --- 账本与结论 ---
    ledger_path: str
    hero: dict                         # 梁山聚义人设（fix=本单点将的五虎将）
    rework_overrides: dict            # M3：NO-GO 补证注入的字段（白名单 OVERRIDABLE）
    report: Annotated[list, operator.add]     # 最终报告行
    ledger_entries: Annotated[list, operator.add]  # 账本缓冲（节点产出，ledger 节点落盘）
    errors: Annotated[list, operator.add]
    outcome: str                     # DONE | BLOCKED | ABORTED
