# 三大场景委托提示词模板

> 用法:复制对应模板,替换 `<占位符>`,丢给任意 AI 客户端。这些模板已内置 AGENTS.md 全部 guardrail,agent 会自动在门禁点停下。
> 桥接命令默认部署在 `~/.codex/bin/agent-bridge/`。

---

## 模板 1:日常工单(Bug 修复 → 提测)

```text
按 bugfix-gate 处理 TAPD 工单 <工单ID>。

【上下文】
- 现象: <一句话现象,或"用 tapd-api.sh bug <id> 拉详情和评论">
- 日志: <logcat/本地日志路径,没有就写"无">
- 复现: <复现步骤或工单截图>
- 分支: 先读 host/Android/ManagerApp/分支矩阵.md 与 standardization/branch-matrix.json 确定分支

【要求】
1. 全程按 bugfix-gate V6:线上/迭代分流 → 触发点→调用链→数据/时序 证据链 → 根因确认
2. B 类/公共组件/跨端/并发/地图等 → 先输出 Plan 等我确认,不得直接改
3. 最小修复(默认 ≤3 文件),改公共代码要全列调用方和行为守恒矩阵
4. 编译 + 能等价模拟必须模拟;验证后做 Diff 审计,无关改动/临时 Mock 不得进入提交
5. 产出:根因报告、修复清单、V6 可信度评分(≥95 且 VERIFIED 才达提测门槛)、提测说明
6. commit/push/merge/评论回填 全部停下等我授权

【交付物】
- RUN-工单<id>.md(按 templates/RUN-task-template.md)
- 提测说明(只交付给我,不写入 commit/MR)
```

## 模板 2:需求开发(分析 → 方案 → 编码 → 提测 → 闭环 → MR)

```text
处理需求 <TAPD需求ID>,分四个阶段推进,每阶段结束停下汇报,等我确认再进下一阶段。

【阶段1 分析】(无门禁,可直接跑)
用 tapd-api.sh story <id> 拉需求,读相关代码,产出:
- 澄清问题清单(丢回产品的问题)
- 影响面分析(Android/Flutter 双仓?国内/海外版?公共组件调用方?)
- 技术方案 2~3 个对比(风险/工作量/取舍)

【阶段2 方案】(门禁:我拍板方案)
确认方案后,输出分步实施清单 + 自测用例设计。

【阶段3 编码+自测】(门禁:编码前先给我过实施清单)
按方案实现。跨端规则:新增路由同时改 FlutterPageRoute.kt 和 inspection_router.dart;
新增 Channel 先查 ChannelName.kt。编译 + 自测(至少回归一个共用路径老场景)。
Diff 审计:临时 Mock/测试代码不得进入提交。完成后停下,等我说"提交"。

【阶段4 提测+闭环】(门禁:提测评论回填、建 MR)
生成提测说明 → 我确认后 tapd-api.sh comment story <id> "<提测说明>" --yes。
测试 bug 回流时,每个 bug 单独走模板 1 流程。
全部闭环后,用 mr-helper/mr_context.py 生成 MR 上下文,
gitlab-api.sh create-mr frontend/app-repo <src> <tgt> "<标题>" desc.md --yes 等我授权创建。
```

## 模板 3:发版(Review → 合并 → tag → 构建验证)

```text
按 release-checklist(skills/release/release-checklist.md)执行 <版本号> 发版准备。
先读分支矩阵确定目标分支,全程只读+出计划,合并/打tag/构建全部停下等我授权。
```

## 模板 4:过夜批处理(无人值守,零门禁)

```text
读取 RUN-工单批处理.md 里的 <N> 个 TAPD 工单号,对每个:
1. tapd-api.sh bug <id> 拉详情+评论
2. 读相关代码/日志,产出:现象归因 + 证据链 + 根因假设(标注置信度) + 修复方向草案 + 影响面
只读代码,不改任何文件,不执行任何写操作。全部结果写回 RUN-工单批处理.md。
```

## 模板 5:P0 试点(首单端到端)

```text
按 docs/p0-pilot-runbook.md 执行 TAPD 工单 <工单ID> 的端到端试点。
六阶段:接入 → V6 修复 → 对抗审查 → gate-check 门禁 → 提测信息包草稿 → 账本+度量。
试点期所有写操作(改代码/commit/MR/TAPD 评论)停下等授权;账本每阶段即时回写。
```

---

## 使用要点

1. **上下文给全,效率翻倍**:工单号/日志路径/分支/复现步骤,缺的让 agent 自己拉(模板里已写明拉取命令)。
2. **门禁是提示词的一部分,不是事后补救**:模板里明确"停下等我",agent 不会越界。
3. **每阶段交付 RUN 文件**,方便断点续跑和跨客户端切换。
4. 写操作双保险:提示词要求停下 + 桥接脚本 `--yes` 强制确认。
