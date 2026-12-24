# agent-hub 目录结构与模块说明

> 更新：2026-10-10（结构整改后）。本文描述仓库的模块化布局与各模块职责；
> 机制原理见 [architecture.md](architecture.md)，快速上手见根目录 [README](../README.md)。

## 总览

```
agent-hub/
├── README.md / README.zh-CN.md   项目门面（英文主 + 中文副）
├── CHANGELOG.md                  全部变更登记（按日期倒序）
├── CONTRIBUTING.md               贡献纪律（判定用代码、闸门不可跳过等）
├── SECURITY.md                   安全策略（凭据红线 + 内容门禁说明）
├── LICENSE                       MIT（随开源导出生效）
├── DIRECTORY.md / START_HERE.md / MANIFEST.json   索引 / 入口 / 清单
│
├── docs/                         机制文档层
├── engines/                      可执行引擎（bugfix-agent / story-agent）
├── pipeline/                     门禁与验证脚本层
├── hub/                          One Hub 同步中枢
├── standards/                    工程规范层
├── skills/                       SOP 文档层
├── prompts/                      提示词层
├── adapters/                     AI 客户端适配层
├── templates/                    模板层
├── knowledge/                    领域知识层
├── workspace/                    导航索引层
├── archive/                      归档
├── tools/                        工具层（内容门禁 / 开源导出 / 索引生成）
└── private/                      运营层（gitignore，永不入库、永不公开）
```

分层一句话：**docs 讲机制、engines 跑流程、pipeline 把关卡、hub 管同步、
standards/skills/templates 沉淀规范与经验、tools 守出口、private 装运营数据。**

## 各模块明细

### docs/ — 机制文档层

| 文件 | 内容 |
|---|---|
| `architecture.md` | ★ 全套机制详解：分层加载、双流水线全链路（7 张架构图）、信任等级 TL0-TL4、度量闭环、维护与跨项目复用指南 |
| `bugfix-gate.md` | Bug 修复门禁使用手册（真实根因/验证策略分诊/评分封顶/零回归三查） |
| `story-gate.md` | 需求交付门禁方案 SOT（十阶段/条款模型/分期计划） |
| `ai-automation-pipeline.md` | 流水线总体设计（组件/路线图/风险矩阵） |
| `development.md` | 开发任务通用流程（先读再动 / 最小改动 / 影响评估） |
| `code-review-checklist.md` / `mr-submission.md` / `monthly-review.md` | 审查清单 / 提交规范 / 月度回顾机制 |
| `module-path-map.md` | 文件路径 → 模块/呈现端映射表 |
| `p0-pilot-runbook.md` | 首单端到端试点剧本 |
| `workflows-index.md` / `_consolidated-workflows.md` / `long-running-tasks.md` | 工作流索引与合并版 |
| `archive/` | 过时版本归档（旧版门禁、已完结交接文档等） |

### engines/ — 可执行引擎

**bugfix-agent/**（Bug 工单流水线，LangGraph P0→P9）

- `src/pipeline/`：状态机主图（run/graph/nodes/state/llm/tools）+ 3 个人工闸门（interrupt）+ SqliteSaver 断点续跑
- `src/`：验证子图（adb / iOS / agentest 三后端 + 路径净化）
- `replays/`：离线回放验收样例（不碰网络/git，判定链路真实执行）
- `tests/`：自研断言测试

**story-agent/**（需求交付流水线，姊妹引擎 S0→S3）

- `src/pipeline/`：图/节点/CLI/GLM 客户端/有界工具层
- `src/story/`：条款解析与位置回验 · 评审四清单 · 功能点基线矩阵
- `scripts/tapd-story.sh`：TAPD 附件/关联用例/用例详情拉取
- `replays/` · `tests/`

### pipeline/ — 门禁与验证脚本层

- `gate-check.sh`：★ 门禁汇总器，19 条件确定性判定（GO / NO-GO），判定用代码不用模型
- `ticket-intake.sh`：工单接入器（批次 + 骨架）
- `device-verify.py` / `verify-fix.sh` / `ocr.swift` / `start-emulator.sh`：设备验证工具链
- `e2e-assets/`：e2e 回归资产池（`ledger.json` + `runner/tests/*.e2e.ts`），按落点文件或资产 ID 批量回放；引擎侧 journey backend=`e2e` / `e2e-pool`，需求侧经 `engines/story-agent/src/story/e2e_verify.py`
- `bridge/`：tapd / gitlab / jenkins-api 桥接脚本源
- `journeys/`：UI 验证旅程定义（JSON）
- `runs/`：验证截图产物（运行时数据，不入库）

### hub/ — One Hub 同步中枢

- `sync-ai-tools.sh`：★ 一键同步规则/技能/记忆到各 AI 客户端 + `--check` 漂移校验
- `rules/`：全局规则真源（`global-rules.md` + 各客户端附加规则）
- `skills/`：60+ 技能真源（双门禁入口、安卓工作流、发版 SOP、调试方法论、通用方法论等）
- `memory/`：长期记忆真源（MEMORY.md 主文件）
- `rag/`：案例检索（索引构建 / 混合检索 / 金标评测 / 应用导航图 / 检索埋点）
- `mcp/` · `agents/` · `archive/` · `manifest.tsv` · `kb-directory-gen.py`（目录索引生成器）

### standards/ — 工程规范层

- `branch-matrix.team.json` / `project-profiles.json`：分支矩阵与项目档案（**运营层专属，开源导出前替换为通用模板样例**）
- `branch-naming.md` / `merge-policy.md` / `conflict-resolution.md` / `branch-merge-guardrails.md` / `mr-review-checklist.md`

### 其余模块

| 模块 | 职责 |
|---|---|
| `skills/` | SOP 文档（发版清单、安卓/Flutter 开发、复盘方法论） |
| `prompts/` | 委托模板 + 审查 Agent 提示词 |
| `adapters/` | 各 AI 客户端适配说明（Claude / Codex / Cursor / DeepSeek / Qoder） |
| `templates/` | RUN 任务/批次、账本、提测信息包、项目档案模板 |
| `knowledge/` | 领域知识（android / flutter / maps / bluetooth / 埋点 / MCP 配置等） |
| `workspace/` | 导航索引（capability-map / directory-map / project-index） |
| `archive/` | 归档（学习项目、过时文档去向登记） |
| `tools/` | `scrub-check.sh` 内容门禁 · `export-oss.sh` 开源导出 · `ci.yml` CI 定义 |

### private/ — 运营层（gitignore，永不入库、永不公开）

| 子目录 | 内容 | 原编号目录 |
|---|---|---|
| `profile/` | 用户画像 / 安全边界 / 系统提示词 | 00_System |
| `projects/` | 各项目 AI 档案（ai-entry） | 02_Projects |
| `lessons/` | ★ 事故复盘经验库（TEMPLATE 模板 + 规则化回流） | 09_Lessons |
| `reports/` | 度量日志 + 流水线账本（运行时证据） | 98_Reports |
| `unresolved/` | 未确认事项 | 99_Unresolved |

## 旧编号目录对照（兼容符号链接，本地可用、不入库）

| 旧名 | 新位置 | 旧名 | 新位置 |
|---|---|---|---|
| 00_System | private/profile | 07_Prompts | prompts |
| 01_Workspace | workspace | 08_Client_Adapters | adapters |
| 02_Projects | private/projects | 09_Lessons | private/lessons |
| 03_Git | standards | 10_Templates | templates |
| 04_Skills | skills | 11_Hub | hub |
| 05_Workflows | engines + pipeline + docs（拆分） | 98_Reports / 99_Unresolved | private/reports · private/unresolved |
| 06_Knowledge | knowledge | | |

> 兼容链接仅为本机过渡期保留（gitignore）；两周观察期后可删除。
