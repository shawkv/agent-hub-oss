"""release-agent 状态切片（V1 = R0-R7，UB/Eco 周版本）。

姊妹引擎模式照抄 story-agent；发版执行体是既有 release_ub_eco.py（图化不重写），
引擎负责状态机/闸门/守卫/账本。
"""
from typing import Annotated, TypedDict
import operator


class ReleaseState(TypedDict, total=False):
    # --- 运行标识 ---
    run_id: str
    mode: str                        # live | replay
    replay: dict
    stage: str                       # R0..R7

    # --- R0 发版分诊 ---
    release: dict                    # {app, lines: [ub|eco], type: weekly|generic|batch|hotfix, note}

    # --- 阶段执行结果（release_ub_eco.py P0-P4 的结构化封装） ---
    phase_results: dict              # {p0: {rc, output_tail}, p12: {...}, p3: {...}, p4: {...}}
    freshness_blocked: bool          # P0 新鲜度阻断（触发闸门③）
    force_approved: bool             # 闸门③批准的紧急放行

    # --- R4 产物 ---
    artifacts: list                  # [{path, sha256, size}]
    build_report: str                # P3 输出留存路径

    # --- 闸门② 上传 ---
    upload: dict                     # {mode: upload|dry-run, notes: {mn-MN, en-US}, receipt, note}

    # --- 闸门 ---
    approvals: dict                  # {gate1, gate2}

    # --- 账本与结论 ---
    ledger_path: str
    report: Annotated[list, operator.add]
    ledger_entries: Annotated[list, operator.add]
    errors: Annotated[list, operator.add]
    outcome: str                     # DONE | BLOCKED | ABORTED
