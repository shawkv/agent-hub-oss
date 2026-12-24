"""story-agent 状态切片（V1 = S0-S3；S4+ 字段为 V2/V3 预留，V1 不写入）。"""
from typing import Annotated, TypedDict
import operator


class StoryState(TypedDict, total=False):
    # --- 运行标识 ---
    run_id: str                      # thread_id，断点续跑键
    mode: str                        # live | replay
    replay: dict                     # replay 模式的既录事实 fixture
    ws: str                          # TAPD workspace
    stage: str                       # 当前阶段标记（S0..S3）

    # --- S0 输入分诊 ---
    ticket: dict                     # {id, title, url, description_html}
    intake: dict                     # {grade: A|B|C, sources, design_tool, attachments,
                                     #  comments, tcases, tcases_fetched, grade_reason}
    targets: list                    # 目标仓库/端（--repo 预设或闸门确认）：[{repo, platform}]
    design_tool: str                 # 设计稿来源（lanhu|figma），S0 记录
    prd_file: str                    # 本地 PRD 文件路径（TAPD 正文为外链模板时的条款输入源）
    prd_url: str                     # 在线 PRD 链接（钉钉/飞书等），S0 抓成本地 Markdown 后写入 prd_file

    # --- S1 条款基线 ---
    clauses: list                    # Clause dict 列表（schema 见 story-gate-v1.md §6.1）
    pending_manual: list             # 位置回验未命中的条款（待人工确认区，禁止入清单）
    crosscheck: dict                 # {mapping: {tc_id: [clause_id]}, prd_only, case_only}
    clauses_input_needed: bool       # GLM 不可用降级：向会话索要条款
    clauses_manual: list             # GLM 失败降级：人工按 schema 提供的条款数组

    # --- S2 评审包 ---
    review_pack: dict                # {path, gaps, ambiguities, risks, case_inconsistencies, sent, feedback}

    # --- S3 功能点基线 ---
    feature_baseline: dict           # {path, matrix_path, rows, plan_skeleton, schedule}
    contract_effective: bool         # 闸门②批准 = 开发契约生效

    # --- 人工闸门 ---
    approvals: dict                  # {gate1: bool, gate2: bool}

    # --- 账本与结论 ---
    ledger_path: str
    report: Annotated[list, operator.add]
    ledger_entries: Annotated[list, operator.add]
    errors: Annotated[list, operator.add]
    outcome: str                     # DONE | BLOCKED | ABORTED
