#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
eval-rag.py — RAG Phase 2：金标评测（recall@5 / MRR@5）

评测协议
--------
- 数据：evalset.json（10 条金标查询，每条 expect=应召回案例 id 列表，锚点均经语料核实）。
- 指标：recall@5（期望案例进 Top5 比例，主指标）、MRR@5（首个命中排名倒数，辅助）。
- 门槛：recall@5 ≥ 0.9 达标；< 0.9 输出失准查询明细供调参（chunk 策略/权重/字段加权）。
- 频率：每次改 rag-query.py / 索引后必跑（防回归）；每月全量复评。

用法
----
    python3 eval-rag.py            # 跑评测
    python3 eval-rag.py --detail   # 逐查询明细（调参时用）
"""

import json
import sys
from pathlib import Path

import importlib.util as _ilu

HERE = Path(__file__).resolve().parent
_spec = _ilu.spec_from_file_location("rag_query", HERE / "rag-query.py")
_rq = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_rq)
HybridIndex = _rq.HybridIndex


def load():
    records = [json.loads(l) for l in
               (HERE / "case-index.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    cases = json.loads((HERE / "evalset.json").read_text(encoding="utf-8"))
    return records, cases


def main():
    detail = "--detail" in sys.argv
    records, cases = load()
    idx = HybridIndex(records)
    id2rec = {r["id"]: r for r in records}

    recalls, mrrs, failures = [], [], []
    for c in cases:
        hits = idx.search(c["q"], stage=c.get("stage"), limit=5)
        got = [r["id"] for _, r in hits]
        exp = [e for e in c["expect"] if e in id2rec]  # 容错：锚点文件被归档改名时不计入
        hit_flags = [e in got for e in exp]
        rec = sum(hit_flags) / len(exp) if exp else 1.0
        recalls.append(rec)
        first = next((got.index(e) + 1 for e in exp if e in got), None)
        mrrs.append(1.0 / first if first else 0.0)
        mark = "PASS" if rec == 1.0 else ("PART" if rec > 0 else "MISS")
        if rec < 1.0:
            failures.append((c["q"], exp, got))
        if detail:
            print(f"[{mark}] {c['q']}")
            print(f"    expect: {exp}")
            print(f"    got:    {got}")

    R = sum(recalls) / len(recalls)
    M = sum(mrrs) / len(mrrs)
    print(f"\n=== RAG 金标评测 ===")
    print(f"查询数: {len(cases)} | recall@5: {R:.2f} | MRR@5: {M:.2f}")
    print(f"门槛 recall@5 ≥ 0.9 → {'达标' if R >= 0.9 else '未达标'}")
    if failures:
        print(f"失准 {len(failures)} 条:")
        for q, exp, got in failures:
            print(f"  - {q}")
            print(f"    期望 {exp} | 实得 {[g[:40] for g in got]}")
    sys.exit(0 if R >= 0.9 else 1)


if __name__ == "__main__":
    main()
