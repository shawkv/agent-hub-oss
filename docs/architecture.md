# agent-hub 架构与机制详解（Architecture Deep-Dive）

> 本文是完整的机制文档（中文）。英文概览见根目录 [README.md](../README.md)。
> 结构导航：§1 解决什么问题 · §2 目录结构 · §3 分层加载 · §4 核心机制（含 7 张架构图）· §5-§7 上手/维护/复用 · §8 文档索引。

---

## 0. 项目定位（2026-10 更名说明）

本仓库原名 **AI-KB**（本地 AI 知识库）。随实战迭代，它已演进出三大模块：

1. **知识中枢**——项目上下文、领域知识、经验教训（Lessons）的单一真源；
2. **双门禁流水线**——bugfix-gate（Bug 工单 P0→P9）与 story-gate（需求交付 S0→S9）两条 LangGraph/状态机引擎驱动的门禁流水线；
3. **One Hub 同步中枢**——规则/技能/MCP/记忆单真源，一键同步到各 AI 客户端（Kimi/Codex/Claude/Cursor 等）。

仓库正在按「机制层公开 + 运营层私有」的单仓分层方案整改（目标布局见 [README Roadmap](../README.md)）。下文目录结构仍为整改前编号命名，以实际仓库为准。

---

# AI-KB — 可复用的 AI 协作知识库与自动化流水线

> 平台无关。任何 AI 客户端（DSH / Codex / Claude / Cursor / Qoder 等）读取本目录即可获得：项目上下文、质量门禁、经验教训、以及一套从 bug 工单到灰度/正式发布的自动化流水线机制。
> 设计目标：**机制沉淀一次，多项目复用；闸门放开靠数据，不靠感觉。**
> 项目目的（一句话）：**让日常开发变得轻松起来，解放开发者的双手**——同时作为大模型应用开发的实战练手项目（陪跑教学模式）。
> **核心功能地图：`workspace/capability-map.md`**（多工具同步 / Bug 修复流水线 / 需求开发流水线 / Agent+大模型练手路线）。

---

## 1. 解决什么问题

| 问题 | 本库的机制 |
|---|---|
| 换 AI 客户端就要重新教一遍项目背景 | 分层知识加载（见 §4 图1） |
| AI 幻觉/夹带改坏代码 | V6 Bug 门禁 + 门禁汇总器（确定性判定） |
| 修复"看起来对了"实则没验证 | 五种验证状态 + 对抗式审查 + 证据账本 |
| 经验教训随会话消失 | Lesson 模板 + 规则化回流（见 §4 图3） |
| 自动化越放越多却不敢信 | 信任等级 TL0–TL4，闸门放开必须引用度量数据（见 §4 图4） |
| 提测填表/发版汇总纯手工 | 提测回填器（V6 副产物自动映射） |
| 经验沉睡了但关键时刻想不起来 | RAG 案例检索（`hub/rag/`，金标 recall@5=0.80 并持续爬升） |
| 模拟器自测早期低效/找不到入口 | 模拟器能力账本（套路复用 + 失败防二犯 + 信任级爬升） |

---

## 2. 目录结构

```text
AI-KB/
├── START_HERE.md                 ← 新 AI 首先读取（规则总纲+加载顺序+权限模型）
├── README.md                     ← 本文件（机制总览+维护+复用指南）
├── DIRECTORY.md                  ← 文件索引（增删文件必须同步更新）
├── CHANGELOG.md                  ← 变更记录
│
├── private/profile/                    ← 用户画像 / 编码风格 / 安全边界（跨项目通用）
├── workspace/                 ← 工作区与项目索引 + capability-map.md（核心功能地图）
├── private/projects/<项目>/           ← 每项目知识入口 ai-entry.md（项目专属）
├── standards/                       ← 分支矩阵 / 合并规则 / 命名规范 / project-profiles.json（流水线项目档案）
├── skills/                    ← 结构化技能（release SOP 等）
├── 05_Workflows/                 ← 工作流与流水线（本库核心）
│   ├── ai-automation-pipeline.md ← 流水线总体设计（含信任等级/路线图/风险矩阵）
│   ├── bugfix-gate-v6.md         ← Bug 修复门禁 V6 使用手册
│   ├── bugfix-agent/             ← Bug 流 LangGraph 引擎（P0-P9 · interrupt 闸门 · 验证子图）
│   ├── story-agent/              ← 需求流姊妹引擎（S0-S3 条款基线→评审→开发契约，见 §4.7）
│   ├── story-gate-v1.md          ← 需求交付门禁方案 SOT（十阶段/数据模型/分期）
│   ├── module-path-map.md        ← 文件路径 → 模块/呈现端/角色 映射表
│   ├── monthly-review.md         ← 月度回顾机制（度量驱动的闸门校准）
│   ├── p0-pilot-runbook.md       ← P0 试点剧本（首单端到端）
│   └── pipeline-scripts/         ← 可执行脚本（门禁汇总器/工单接入器/桥接源码）
├── knowledge/                 ← 领域知识（地图/蓝牙/埋点/MCP 等）
├── prompts/                   ← 委托模板 / 审查 Agent 提示词
├── adapters/           ← 各客户端适配
├── private/lessons/                   ← 经验库（TEMPLATE.md 统一模板 + 逐条 lesson + emulator-capability-ledger.md 模拟器账本）
├── templates/                 ← RUN 任务/批次、证据账本、提测信息包、项目档案模板
├── hub/                       ← One Hub：规则/技能/MCP/记忆 单真源，多 AI 工具自动同步（git hook）
│   └── rag/                      ← RAG 案例检索（build-case-index / rag-query / eval-rag + 金标集）
├── private/reports/                   ← 度量日志 + 流水线账本 + daily/ 每日工作日志（运行时数据）
└── private/unresolved/                ← 未确认事项
```

> **可执行工具链不在本库内**：`<APP_WORKSPACE>/agent-infra/`
> （独立本地 git 仓 · 分支 `main` · 39 个代码文件；含状态机 / 门禁契约 / 交付链 / 验证工具 / 桥接 / 度量 / 对抗评测）。
> 本库只保存 `gate-check.sh` 镜像副本与全部机制文档；两者的对应关系与漂移防线见 **§4.8**。

---

## 3. 分层加载机制（新 AI 客户端如何接手）

![分层加载机制](./diagrams/layered_loading.svg)

**铁律**：先读索引，再按任务加载。禁止一次性加载所有文件（上下文成本与规则冲突风险）。

---

## 4. 核心机制

### 4.1 Bug 流水线全链路（解单 → 发版）

![Bug 流水线全链路（解单 → 发版）](./diagrams/bug_pipeline_e2e.svg)

> 图注（细节在此，防渲染裁切）：修复 Agent 含强制检索 → 根因四态 → 入口穷举 → 最小修复 → 验证策略 V1–V4 → 评分；gate-check v0.6.1 的门禁条件为**确定性判定，不交给模型**；交付链 = commit → push → MR → 四件套回读 → test 正向同步 → Jenkins 多端并行打包；闸门③为提测预览批准（哈希绑定）；OSS 灰度三档 prod / gray / gray2，观察窗口达标转正式发布、异常回滚；证据账本与时效度量（timing）每步留痕，度量日志驱动月度回顾校准闸门。

组件与文件对应（2026-09-30 校订：门禁 9 → **19** 条件；合并/发布执行器已落地为 `deliver.py`）：

| 组件 | 实现 | 状态 |
|---|---|---|
| 工单接入器 | `pipeline/ticket-intake.sh`（部署于 `~/.codex/bin/agent-bridge/`） | ✅ 已部署实测 |
| 流水线状态机 | `agent-infra/pipeline/state_machine.py`：P0→P9 守卫 + `timing` 时效度量 + `handover` 跨机交接 | ✅ 自建（**明确不用 LangGraph**，理由见 `agent-infra/pipeline/README.md`） |
| 验证策略契约 | `agent-infra/pipeline/strategy_contract.{json,py}`：V1–V4 必备留痕 + 质量下限 + 常设豁免通道，状态机与门禁共用同一评估器 | ✅ 唯一真源 |
| 验证执行后端（Android） | `engines/bugfix-agent/src/{adb_actions,agentest_actions,e2e_actions,e2e_assets}.py`：adb 步进 / agentest 无障碍树 / **e2e 整条旅程（探索一次→零模型回放）** / **e2e-pool 回归资产池（按落点文件或资产 ID 批量回放）**；需求侧经 `engines/story-agent/src/story/e2e_verify.py` 子进程复用（S5/S7 接缝）；判定全部代码化 | ✅ 2026-11-10 实测（3 资产池回放 PASS） |
| 门禁汇总器 | `gate-check.sh` **v0.6.1 / 19 条件**（真源 `~/.codex/bin/agent-bridge/`，本库 `pipeline/` 为镜像副本，`tool_index.py sync-check` 校验） | ✅ 对抗评测 22/22 拦截 |
| 防线自检 | `agent-infra/eval/adversarial.sh`：16 攻击面 + 2 附加 + 2 正例对照 | ✅ 0 失守 |
| 审查 Agent | `prompts/review-agent-prompt.md` | ✅ 已实战多单 |
| 交付链执行器 | `agent-infra/pipeline/deliver.py`（默认 dry-run · 幂等 · 写后回读）+ `selftest_deliver.sh`（33 项断言） | ✅ 等价模拟通过；**尚未在真实单跑过** |
| 提测回填 | `deliver.py` 的 `tapd_fields/comment/status` 步骤 + `verify/format_check.py`、`verify/tapd_field_check.py` 自检 | ✅ 已代码化 |
| 桥接层 | **真源 `agent-infra/bridge/`** → 部署 `~/.codex/bin/agent-bridge/`（tapd / gitlab 含 `mr-audit` / jenkins 含 `build-param` / rag / testpool） | ✅ 只读+受控写（写操作必须 `--yes`） |
| 发布（灰度/正式） | `skills/release/release-checklist.md` + OSS 上传 skill | 📐 人工执行为主 |

### 4.2 度量闭环（教训 → 规则 → 闸门）

![度量闭环（教训 → 规则 → 闸门）](./diagrams/metrics_flywheel.svg)

**回流铁律**：每次返工 ≥ 1 次或出现意外情况必须写一条 lesson，且完成「规则化」并落回规则文件，否则不视为会话结束。

### 4.3 信任等级 TL0–TL4（闸门放开机制）
![信任等级阶梯 TL0–TL4](./diagrams/trust_levels_tl0_tl4.svg)

- 每个闸门从"禁止自动"变"允许自动"，必须引用度量数据并在账本留痕。
- 人永远保留两件事：**异常处理** + **10% 抽样审计**（防门禁腐化）。

### 4.4 现状运行架构（V6.3.6 · 契约单一真源 + 双轨判定 + 知识飞轮，2026-09-30 校订）

![现状运行架构（V6.3.6）](./diagrams/runtime_architecture_v636.svg)

读图要点：

- **红线不托付给概率**：P0 级防线（分支基线 / MR 四件套 / 零回归三查 / 二犯 / 验证策略一致性 / 入口覆盖）全部在确定性卡点层，机器判定 100% 刚性；RAG 只做经验注入（提效），不承担红线职责。
- **同一规则只写一份**：「验证策略 → 必备留痕」由 `strategy_contract` 单点定义，状态机守卫与门禁条件18 调同一评估器。此前两层各抄一份 → V3 字段名打架（同一单走状态机 PASS、走门禁 NO-GO）。**契约缺失一律 FAIL，禁止 SKIP**（静默跳过门禁＝假绿）。
- **只校验"非空"等于没有门禁**：实测 `exempt_basis="四条闭环"` 曾直接 GO，故所有留痕字段带质量下限（长度 + 要点覆盖数 + 来源词）；`:covered` 一类文本判定必须锚定边界，防"字面合规、实质敷衍"。
- **验证策略前置**：V1–V4 在实施前（P4）选定、进验证前（P5）机械校验配套留痕，不再"边试边定"——实测同一目标真机路径 163.5min vs 代码级定案 6.6min，**25 倍差距来自策略选择而非执行效率**。
- **知识飞轮**：单据结束 → 复盘草稿 / 验证数据 / timing → 人工审批入库 → 重编译索引 → 下一单检索更准。金标评测集（recall@5）是飞轮的健康度仪表。
- **三层信任爬升有量化门槛**（模拟器账本数据），不靠感觉放权。

### 4.5 RAG 案例检索（`hub/rag/`）

| 组件 | 说明 |
|---|---|
| `build-case-index.py` | 语料编译器：09_Lessons → case-index.jsonl（分块 12k/1k 重叠，派生元数据：类型/单号/规则行/流水线阶段） |
| `rag-query.py` | 零依赖混合检索：BM25(0.6) + 字符二元组 TF-IDF(0.4) + 标题加权；支持 stage/type/ticket 过滤 |
| `evalset.json` + `eval-rag.py` | 金标评测（10 查询，recall@5=0.80 / 门槛 0.9 防回归；已暴露并修复 1 个语料缺口） |
| 桥接 | 项目工作区 `agent-infra/bridge/rag-api.sh`（search / ticket / rebuild） |

流水线 4 个强制检索点（V6.3.0 阶段 1）：P0 读单后查相似单 · P2 根因分析前查同类模式 · P4 动公共代码前查影响面案例 · 模拟器验证前查能力账本。**未检索先动手 = 二犯红线前置违规。**

### 4.6 系统分层总架构（2026-09-30 · 与代码仓实际状态对齐）

![agent-hub 系统分层总架构（六层）](./diagrams/six_layer_system_architecture.svg)

图注（六层各自的关键组件，防渲染裁切）：

| 层 | 关键组件与职责 |
|---|---|
| 🧭 编排层（`agent-infra/pipeline`，本地 git main） | `state_machine.py`：P0→P9 守卫 · `timing` 时效度量（墙钟/hold/活跃 + 阶段排行）· `handover` 跨机交接 · `degrade` 限流降级；`strategy_contract`：验证策略 → 必备留痕 + 质量下限 + 常设豁免（唯一评估器）；`deliver.py`：P8/P9 交付链，默认 dry-run、幂等、写后回读；`events.jsonl` 权威 → `state.json` 派生 → AI-KB `state.md` 交接快照 |
| 🛡 判定与门禁层 | `gate-check` v0.6.1 / **19 条件** GO / NO-GO；`eval/adversarial.sh` 16 攻击面 + 2 附加 + 2 正例自检；提交前自检 `format_check` · `tapd_field_check` · `pkg_identity` · `sh-fullwidth-scan` |
| 🔬 验证能力层（`verify/`） | `input_capability` 30 秒只读探测定策略；`pixel_probe` · `resize_seq` · `nav_launch` · `common`（adb 封装）；`testpool` 租约 + 池锁（模拟器 / 真机） |
| 🔌 外部能力层（`bridge/` → 部署 `~/.codex/bin/agent-bridge`） | `tapd-api`（读单 · 字段 · 评论 · 流转）· `gitlab-api`（create-mr · mr-audit 四件套）· `jenkins-api`（build · build-param · last）· `rag-api`（search · nav · rebuild）· `preview.py` 哈希绑定 + `lib/` resilient · kb-commit · tool_index |
| 📈 度量层 | `trace.py` + `timing --all`；`retro/draft` 复盘草稿 + `trajectory/capture` 导航边；`ai-performance-log` 度量行 + `perf-log-extract` 校验 |
| 📚 知识与规则真源（AI-KB，GitHub origin/main） | `hub/rules · skills` → `sync-ai-tools.sh` 生成各客户端入口；`09_Lessons` 案例 + tool-registry + bug-fix-protocol；`hub/rag` 索引（recall@5 金标 · knowledge-roi · sweep）；`standards/project-profiles` 分支矩阵（confirmed 才可交付） |

**六层职责一句话**：编排层管"步骤不可跳过"，门禁层管"红线不托付给概率"，验证层管"证据不是嘴上说的"，桥接层管"外部系统只经一个受控入口"，度量层管"优化有没有效靠数字"，知识层管"同一坑不踩第二次"。

### 4.7 需求交付流水线（story-agent 姊妹引擎 · V1 已落地）

Bug 流之外的另一半：**PRD → 条款 → 评审 → 开发契约**。引擎是 bugfix-agent 的姊妹（`engines/story-agent/`，LangGraph + interrupt 闸门 + SqliteSaver 断点续跑）；与 bug 流的自研 state_machine 是两条独立技术线，纪律真源共享（验证策略分诊/评分封顶/MR 四件套直接引用 bugfix-gate V6）。

![需求交付流水线（story-agent）](./diagrams/story_agent_pipeline.svg)

图注（与上图逐节点对应，防渲染截断看不到正文）：

| 节点 | 内容要点 |
|---|---|
| S0 输入分诊 | 拉需求单 · 附件下载本地化并解析 docx/txt/md/pdf · 评论 · 关联测试用例；档位判定（A 文档 / B 一句话+UI 稿 / C 信息不足）；**端/仓库归属确认**（禁猜 repo） |
| S1 条款解析 | GLM 抽条款（anchor 必带/禁合并/禁推测）；**位置回验**——锚点空白归一化后须命中原文，未命中拒收进待人工区；缺口规则 10 条；用例交叉核对（中文二元组词面映射） |
| 闸门① | 条款基线人审（可 drop / edit / adopt，采纳项按口头确认溯源） |
| S2 评审包 | 四清单：缺口 / 歧义 / 风险 / 用例-PRD 不一致，每项带空答复列等产品回填 |
| 评审确认 | 产品口径回捞成 `oral` 条款（锚点=反馈原话，扯皮可溯源），未齐可反复挂起 |
| S3 功能点基线 | 条款×用例×方案落点×排期×仓库矩阵；骨架强制两条：UI 切图纪律、状态展示链路追踪 |
| 闸门② | 功能点基线确认 = 全流程唯一开发放行；批准即开发契约生效 |
| 开发契约 | 无条款对应的代码改动 = 超范围红线；S4 对账、S7 自查消费同一份矩阵 |
| 台账 | `private/reports/pipeline-runs/<run_id>/`：clauses.json · review_pack.md · matrix.csv · 契约快照 |

读图要点：

- **判定全部是代码**：档位规则、位置回验（anchor 空白归一化命中原文）、缺口规则表 10 条、用例词面映射——GLM 只产结构化条款/歧义 JSON，不可用降级 interrupt 向会话索要，**路由与放行永不交给模型**。
- **S3 是灵魂**：开发前功能点清单经用户确认才写代码；确认后同一份矩阵在 S4 当超范围对账依据、S7 当用例自查验收——同一数据两次消费，天然闭环。
- **双引擎入口分流**：bug 单 → bugfix-agent；需求单 → story-agent（入口 skill `story-gate`，触发词「做需求/评审这个 PRD/需求走查」）。
- **当前状态**：V1（S0-S3）离线回放验收全绿（70 断言 + CLI 跨进程断点续跑）；V1.1 前置增强（端归属确认/附件解析/UI 切图纪律/状态展示门禁）已并入；真实首单验收与 S4-S9（V2/V3）待推进。

### 4.8 副本与版本控制边界（漂移是重复造轮子的头号诱因）

| 资产 | 真源 | 副本 | 一致性机制 | 版本控制 |
|---|---|---|---|---|
| `gate-check.sh` | `~/.codex/bin/agent-bridge/`（部署版） | 本库 `pipeline/` | `tool_index.py sync-check` 挂 mirror | ✅ 本库（GitHub） |
| `gitlab / jenkins / tapd-api.sh` | `agent-infra/bridge/` | `~/.codex/bin/agent-bridge/` | `sync-check` 挂 mirror | ✅ agent-infra 本地仓；部署副本无仓 |
| 同上三个脚本 | — | ⚠️ 本库 `pipeline/bridge/`（**第三份历史副本**） | **无人校验** | ❌ 已漂移（缺 `mr-audit` / `build-param` / `bug-update`），待纳入 mirror 或按授权清理 |
| V6 门禁纪律 `SKILL.md` | 本库 `hub/skills/bugfix-gate/` | `~/.agents/skills/bugfix-gate/` | `sync-ai-tools.sh --apply / --check` | ✅ 本库 |
| 全局规则 `AGENTS.md` | 本库 `hub/rules/` | `~/.agents/` · `~/.kimi-code/` 等各客户端入口 | `sync-ai-tools.sh` | ✅ 本库 |
| 流水线工具链（39 文件） | `main-app/agent-infra/` | 无 | — | ⚠️ 本地仓 `main`，**尚无远端** |
| 业务代码 | `main-app/host/` → GitLab `frontend/app-repo` | `worktrees/` | 分支矩阵 | ✅ 业务仓（另有远端） |

**纪律**：改桥接/门禁一律改**真源**，再 `cp` 部署，然后跑 `sync-check`；发现漂移先确认哪份是权威（含新命令的那份）再统一，**禁止照旧副本判断"功能不存在"**（曾因此重造过 `create-mr`）。

---

## 5. 快速上手（新客户端 3 步）

1. 读 `START_HERE.md`（规则 + 权限模型 + 加载顺序）
2. 按任务加载对应项目 `private/projects/<项目>/ai-entry.md`
3. 解 Bug 走 `bugfix-gate-v6.md`；做需求走 `story-gate` skill（引擎 `engines/story-agent/`，见 §4.7）；发版走 `skills/release/release-checklist.md`；流水线试点走 `p0-pilot-runbook.md`

---

## 6. 维护指南

| 事项 | 纪律 |
|---|---|
| **Git 提交** | 由人执行，AI 只准备材料；提交前检查 diff，确认无 AI 未声明改动、无敏感信息 |
| **踩坑回流** | 按 `private/lessons/TEMPLATE.md` 写 lesson，规则化两节必填，未落规则不闭环 |
| **文件增删** | 同步更新 `DIRECTORY.md` 索引 |
| **桥接层变更** | 改**真源** `agent-infra/bridge/` → 人工审查 → `cp` 部署到 `~/.codex/bin/agent-bridge/` → 跑 `tool_index.py sync-check` 校验一致。本库 `pipeline-scripts/bridge/` 是待清理的历史第三副本，**不要照它判断功能有无** |
| **门禁脚本变更** | 顺序固定：**改 → 对抗自查（`eval/adversarial.sh`，把自己当攻击者打一遍）→ 自测（GO / NO-GO / 非法输入 + `selftest*.sh`）→ 才送人工审查**（自举纪律）。新增必填字段必须同时配**质量下限**——只校验"非空"等于没有门禁（`exempt_basis="四条闭环"` 曾直接 GO） |
| **规则 / 技能变更** | 只改真源 `hub/rules/`、`hub/skills/` → `sync-ai-tools.sh --apply` → `--check` 全绿 → 人工 commit（勿手改各客户端入口文件） |
| **新增工具** | 先 `tool_index.py find "<意图>"` 查现成的（防重造）；新工具必须登记 `lib/tool_index.py` + `private/lessons/tool-registry.md`，否则等于不存在 |
| **shell 脚本变更** | 提交前跑 `agent-infra/tests/sh-fullwidth-scan.sh`（变量后紧跟全角字符 → `set -u` 下崩，已四犯） |
| **度量口径** | 时效以 `state_machine.py timing` 的**活跃耗时**为准（墙钟含 hold 等待）；`trace.py summary` 的墙钟＝末事件−首事件，不是"距现在" |
| **月度回顾** | 按 `monthly-review.md` 出 `private/reports/REVIEW-YYYYMM.md`，闸门决议必须引用指标数值 |
| **度量日志** | 每个 Bug 修复会话结束追加一行；连续两次回顾无新数据 → 先修度量再谈自动化 |

**安全红线**（详情见 `private/profile/safety-boundaries.md`）：本库不含任何密码/Token/密钥；发现敏感内容立即移除并标 `<REDACTED>`；脚本内禁止 `rm -rf`/`rm -f`，需要清理时用时间戳目录规避。

---

## 7. 跨项目复用指南

### 7.1 分层：通用机制 vs 项目适配

| 层 | 文件 | 复用方式 |
|---|---|---|
| **机制层**（跨项目通用） | `bugfix-gate-v6.md`、`gate-check.sh`、`review-agent-prompt.md`、`pipeline-run-ledger-template.md`、`ai-performance-log.md`、`private/lessons/TEMPLATE.md`、`monthly-review.md`、`RUN-task/batch-template.md`、`test-submission-info-template.md`、`p0-pilot-runbook.md`、`ai-automation-pipeline.md` | **原样复制**，不改机制 |
| **基建层** | `pipeline-scripts/bridge/`（tapd/gitlab/jenkins-api） | 直接复用；凭据走各机器自己的 env/Keychain，绝不入库 |
| **适配层**（每项目校准） | `module-path-map.md`、`standards/branch-matrix.team.json`、分支矩阵 | 按项目重新勘察生成 |
| **项目层** | `private/projects/<项目>/ai-entry.md`、项目内 `AGENTS.md` | 每个项目新建 |

### 7.2 新项目复用步骤（Checklist）

1. 复制机制层文件（或共享同一 AI-KB，只新增项目目录）
2. 写新项目 `ai-entry.md`：仓库/分支矩阵/技术栈/业务模块清单/关键约束
3. 生成 `module-path-map.md`：从实际包结构勘察路径→模块映射
4. 在项目 `AGENTS.md` 挂载：V6 门禁指针 + 删除红线 + git guardrails + 公共影响评估规则
5. 部署 `bridge/` + `gate-check.sh` + `ticket-intake.sh`，配置凭据（TAPD_WORKSPACE_ID 等）
6. 从 P0 开始：攒 30+ 条度量基线，月度回顾驱动，按 TL 等级逐级放开闸门
7. 每个项目的 lessons 留在各自 AI-KB 的 `private/lessons/`；发现机制层 bug 时回流到共享机制

### 7.3 机制层 bug 的回流方向

```
项目 A 踩坑 → 写 lesson（项目内）→ 判定是机制缺陷？
  ├─ 是 → 修改共享机制层文件（gate-check 条件/审查清单/模板）+ 通知其他项目
  └─ 否 → 留在项目内 lesson，不改机制
```

---

## 8. 关联文档索引

| 想了解 | 读 |
|---|---|
| 规则总纲与权限模型 | `START_HERE.md` |
| 流水线完整设计（组件/路线图/风险/待确认） | `docs/ai-automation-pipeline.md` |
| Bug 门禁怎么走 | `docs/bugfix-gate.md` |
| 需求交付门禁怎么走（story-agent） | `docs/story-gate.md`（方案）· `engines/story-agent/README.md`（引擎） |
| 首单试点怎么跑 | `docs/p0-pilot-runbook.md` |
| 度量怎么算、闸门怎么决议 | `docs/monthly-review.md` |
| 桥接命令速查 | `knowledge/agent-bridge/README.md` |
| 委托给 AI 的提示词 | `prompts/delegation-templates.md` |
