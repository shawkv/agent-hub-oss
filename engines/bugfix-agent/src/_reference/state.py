"""M1 State 定义 — 与你确认的草案一致。
reducer 三个决策：
  report/fails/asserts 用 operator.add（节点只返回增量）
  其余字段默认覆盖
M2 自愈将在此扩展 retry_count/last_failure（刻意不放，观察 State 演进）。
"""
from typing import TypedDict, Annotated
import operator


class VerifierState(TypedDict, total=False):
    journey: dict                              # 整个 journey JSON（只读输入）
    idx: int                                   # 当前执行到第几步（覆盖）
    out_dir: str                               # 证据输出目录（覆盖）
    pkg: str                                   # 包名（覆盖）
    fails: Annotated[int, operator.add]        # 失败计数（累加）
    asserts: Annotated[int, operator.add]      # 断言计数（累加）
    report: Annotated[list, operator.add]      # 报告行（追加）
    verdict: str                               # PASS/FAIL（覆盖）
