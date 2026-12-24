"""VerifierState — 验证子图的状态定义。

reducer 语义（M1 定稿，2026-08-20 实现）：
  report / fails / asserts 用 operator.add —— 节点只返回增量，框架累加/追加；
  其余字段默认覆盖 —— 单值状态（idx 前进、verdict 终判）。
M2 自愈将在此扩展 retry_count / last_failure（刻意不放，观察 State 演进）。
"""
from typing import Annotated, TypedDict
import operator


class VerifierState(TypedDict, total=False):
    journey: dict                              # 整个 journey JSON（只读输入）
    idx: int                                   # 当前执行到第几步（覆盖）
    out_dir: str                               # 证据输出目录（覆盖）
    pkg: str                                   # 包名（覆盖）
    fails: Annotated[int, operator.add]        # 失败计数（累加；重试耗尽才计入）
    asserts: Annotated[int, operator.add]      # 断言计数（累加）
    report: Annotated[list, operator.add]      # 报告行（追加）
    verdict: str                               # PASS/FAIL（覆盖）
    # --- M2 自愈循环 ---
    retry_pending: bool                        # 当前步失败待诊断（覆盖）
    retry_count: int                           # 当前步已重试次数（覆盖）
    last_failure: dict                         # {step_idx, action, detail}（覆盖）
