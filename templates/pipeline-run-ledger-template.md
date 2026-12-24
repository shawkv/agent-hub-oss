# Pipeline Run 账本模板（证据账本）

> 用途：证据账本（设计文档 4.7）。每次流水线运行分配一个 run-id。
> 铁律：**每个阶段一条记录；没有记录 = 没有发生；放行决策必须引用账本记录**。
> 版本控制：`private/reports/pipeline-runs/` 已被 .gitignore 排除——运行时数据可再生且可能含业务信息，不进 git；审计靠账本文件自身，不靠版本库。

---

## 文件布局

```text
private/reports/pipeline-runs/<run-id>/          # run-id = YYYYMMDD-<工单短ID>
├── stages.md          # 阶段流水（本模板）
├── artifacts.sha256   # 制品哈希清单（run 结束后生成，改制品必须重生成）
└── artifacts/         # 各阶段制品
    ├── ticket.json          # 工单接入器输出
    ├── triage.json          # 分流定级建议
    ├── fix-report.json      # 修复报告（V6 产物）
    ├── diff.patch           # 实际改动
    ├── review.json          # 审查结论
    ├── gate-snapshot.json   # 门禁快照（9 项逐项）
    ├── mr.json              # MR 信息
    └── submit-info.md       # 提测信息包（草稿与人工确认版并存）
```

---

## stages.md 模板

```markdown
# Run <run-id> — TAPD <id> <title>

启动: <ISO 时间> | 触发方式: <晨报轮询 / 过夜批处理 / 手动>
结束: <ISO 时间> | 结果: <PASS / BLOCK / 人工介入>

| # | 阶段 | 输入引用 | 输出引用 | 决策 | 证据 | 时间 | 执行者 |
|---|------|---------|---------|------|------|------|--------|
| 1 | 工单接入 | TAPD #id | ticket.json | 进入修复 / 退回人工 | 字段完整性检查 | | 接入器 |
| 2 | 分流定级 | ticket.json | triage.json | A类 / B类 | 分流规则命中项 | | 接入器 |
| 3 | 修复 | ticket.json + Plan | fix-report.json + diff.patch | 提交审查 / 重做 | V6 五维评分 | | 修复Agent |
| 4 | 审查 | 工单+Plan+diff+证据 | review.json | PASS / BLOCK | 9 项清单逐项 | | 审查Agent |
| 5 | 门禁汇总 | 上述全部制品 | gate-snapshot.json | GO / NO-GO | 9 项放行条件逐项 | | 汇总器(脚本) |
| 6 | 合并/提测回填 | GO 快照 | mr.json / submit-info.md | 执行 / 等待人工 | MR 号 / 字段快照 | | 执行器 |
| 7 | 构建/发布 | tag | 构建号 / 灰度URL | 继续 / 回滚 | Jenkins/OSS 验证记录 | | 执行器 |
| 8 | 人工介入 | — | — | 批准 / 拒绝 | 谁在哪个点做了什么 | | 人工 |

## 关键决策记录（每个 GO / NO-GO 一段）

- 决策: 阶段5 GO
- 依据: 9 项条件全绿，逐项见 artifacts/gate-snapshot.json
- 闸门引用: 本次放行对应信任等级 TL<x> 与放开依据 <引用度量数据>
```

---

## 回写纪律

1. 每阶段完成**立即**写记录，不等整轮结束（防止上下文衰减丢账）。
2. 决策引用必须落到制品文件名，禁止口头引用。
3. 人工介入单独一条记录，含批准/拒绝的具体内容。
4. run 结束后生成 `artifacts.sha256`；后续任何制品被改，须重生成并注释原因。
5. 账本不记录任何敏感凭据（密钥/Token/个人信息以外必要字段）。

## 审计用途

- 事故回溯：回答"当时凭什么放行"（拉阶段 5 决策记录 + 闸门引用）。
- 月度回顾：从账本统计各阶段耗时、BLOCK 分布、人工介入点，喂给 `ai-performance-log.md`。
