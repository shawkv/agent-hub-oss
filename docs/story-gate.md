# story-gate 技术方案 V1.1 —— 需求交付全流程 Agent 化

> 版本：V1.1（2026-10-09）· 状态：V1 已实现（story-agent S0-S3 离线回放验收全绿，真实首单验收待单号；见 `engines/story-agent/README.md` 与 CHANGELOG）
> 定位：与 bugfix-gate（修复流）并行的**需求交付流**门禁系统，共享 agent-infra 基建
> 输入现实（已确认）：PRD 可以是完整文档也可以是一句话描述；后端接口文档时有时无；涉及页面改动的需求必有 UI 设计稿（蓝湖）；测试用例时有俱无，**有用例时必须在开发前与 PRD 合并梳理功能点、经用户确认后才开发**

---

## 1. 目标与非目标

**目标**：把「PRD/一句话 + UI 稿 → 评审 → 方案 → 开发 → 自测 → UI 走查 → 用例自查 → 提测」全流程纳入状态机门禁，实现三个机械化保证：

1. **开发前**：功能点清单经用户确认后才写代码（防理解偏差返工）
2. **开发中**：每处代码改动可追溯到功能点条款，无条款对应的改动 = 超范围红线
3. **完成后**：测试用例（或条款清单）逐条自查闭环，无功能遗漏、实现与需求一致才可提测

**非目标**：不做自动写需求代码的全自动开发；不替代产品评审会与技术方案评审；不碰测试环境的用例管理写操作（只读用例 + TAPD 评论回写提测结论）。

## 2. 设计原则（继承 bugfix-gate，红线换位）

| 原则 | bugfix-gate | story-gate |
|---|---|---|
| 证据铁律 | 没有证据不得宣称根因确认 | **没有原文锚点不得存在条款；没有条款级追溯不得宣称开发完成** |
| 核心红线 | 零回归（改 A 影响 B） | **零遗漏 + 零超范围**（无条款对应的代码改动 = 红线；开发公共组件仍触发行为守恒矩阵） |
| 人审闸门 | Plan 审批、B 类方向确认 | **功能点基线确认（开发唯一放行闸门）+ 条款基线确认** |
| 防幻觉机制 | 数据契约核验（§6.8） | 条款位置回验（anchor 必须命中原文）+ 契约待定条款守卫 |
| 提效方式 | 并行车道、不减流程不降准确度 | 同左（车道模型照搬） |

## 3. 输入分诊（S0 的第一件事）

| 档位 | 输入构成 | 条款合成策略 | 锚点来源 |
|---|---|---|---|
| **A 档（全量）** | PRD 文档 + UI 稿 + 接口文档 | 文档抽取条款，蓝湖/接口交叉核对 | PRD 章节+段落 |
| **B 档（轻量）** | 一句话描述 + UI 稿（接口文档可能没有） | **三角合成**：一句话给意图 → 蓝湖稿逐屏逐状态反推行为条款 → 代码现状确认基线 | 蓝湖标注锚点 + 描述原文 |
| **C 档（混合）** | 一句话 + UI 稿 + 部分接口信息 | 同 B，接口依赖条款标 `contract: pending` | 同 B + 联调记录 |

B 档细则：

1. **UI 稿即条款**：蓝湖结构化数据按「屏 → 元素 → 状态（空态/加载/错误/正常）」展开成候选条款，一句话描述限定范围与意图
2. **IM/评论回捞**：产品的口头确认（TAPD 评论/IM 截图）必须回捞成正式条款，来源标记 `oral`（区别于 PRD 原文），锚点 = 评论楼层/截图——扯皮时可溯源
3. **代码现状兜底**：未提及的既有行为保持不变，用代码反查生成「基线条款」，标 `inferred`（不计入覆盖率分母）——防顺手改了没让改的行为
4. **用例前置**：无论哪档，只要 TAPD 存在关联测试用例，S0 一并拉取（见 §5 S0）

## 4. 总体架构

**引擎路线（2026-10-09 定稿）**：bug 流已有生产级 LangGraph 引擎 `engines/bugfix-agent/`（`src/pipeline/`：run 入口/interrupt 闸门/SqliteSaver 断点/gate-check.sh v0.3 判定/账本落盘，验证子图含 adb/ios 动作层）。**story-agent 做它的姊妹引擎**，不新造状态机：

```
05_Workflows/
├── bugfix-agent/               ← 既有 bug 流引擎（参考骨架与复用源）
│   └── src/{pipeline,graph,nodes,state,llm,tools,...}
└── story-agent/                ← 新建：需求流姊妹引擎
    ├── src/pipeline/           ← 照抄 bugfix-agent pipeline 骨架：run.py / graph.py /
    │                             nodes.py / state.py / llm.py / tools.py
    ├── src/story/              ← 需求流特有节点逻辑
    │   ├── prd_parser.py       ← 输入 → 条款清单（A 档抽取 + B 档三角合成 + 位置回验）
    │   ├── review_pack.py      ← 评审四清单
    │   ├── checklist_matrix.py ← 功能点基线 + 追溯矩阵 + 超范围对账
    │   ├── case_audit.py       ← 用例逐条自查（S7）
    │   ├── ui_diff.py          ← 蓝湖标注 vs 实现分层对照
    │   └── score.py            ← 完成度评分
    ├── tests/  replays/  scripts/
    └── .venv                   ← 独立虚拟环境（依赖对齐 bugfix-agent）
story-gate SKILL.md（~/.agents/skills/story-gate/）—— 入口用法/闸门语义/纪律真源，
                                             排查与验证纪律引用 bugfix-gate V6 对应章节
├── 复用：rag-api.sh / testpool.sh / resilient.sh / capture.py / Maestro 车道 / 租约
├── 验证子图：bugfix-agent 的 device_backend / adb_actions / ios_actions 原样 import 共享
├── TAPD MCP：需求单、附件、评论、关联用例、提测评论回写
└── 蓝湖 MCP：设计稿结构化数据 + 切图
```

判定原则同 bugfix 流：**路由与放行永不交给模型**——守卫/评分/对账全部是图上代码，LLM 只产出结构化分析（条款、清单、差异），闸门 interrupt 等人。

## 5. 状态机：十阶段与守卫（跳级机械拒绝，事件流权威）

| 阶段 | 名称 | 核心产物 | 进出守卫（缺产物 = 拒绝推进） |
|---|---|---|---|
| S0 | INTAKE 输入分诊 | 输入清单：需求单全文+附件+评论+**关联测试用例**+蓝湖屏列表；档位判定（A/B/C） | TAPD 单号已确认；用例关联已查（`story_tcase`）；PRD 来源已识别 |
| S1 | CLAUSE_BASELINE 条款解析 | `clauses.json`（含用例交叉核对结果） | **每条款通过位置回验；无锚点条款进待人工区** |
| S2 | REVIEW_PACK 评审包 | 四清单：缺口/歧义/风险/**用例-PRD 不一致** | 用户确认已发出；产品反馈已回填成条款（`oral` 来源） |
| S3 | FEATURE_BASELINE 功能点基线 | 技术方案 + **功能点清单（条款×用例映射矩阵）** + 排期 | **用户确认 OK —— 全流程唯一开发放行闸门** |
| S4 | IMPLEMENTING 开发 | 实际 Diff + 对账记录 | 分支策略守卫（§8）；每次 diff 过超范围检测 |
| S5 | SELF_TEST 条款自测 | 可审计自测表（复用 bugfix §6.4 格式） | 功能点条款每条 ≥ 正常/边界/异常三用例有结论 |
| S6 | UI_CHECK UI 对照 | ui_diff 差异清单 | UI 类条款全部 L1/L2 过检，差异清零或产品豁免 |
| S7 | CASE_AUDIT 用例自查 | 用例自查表（对照 S3 同一份映射闭环） | **用例覆盖 100%：每条有结论有证据；用例-功能点冲突已上抛** |
| S8 | COMPLETION_SCORE 评分 | 评分表 | ≥95 且无封顶条件 |
| S9 | DELIVER 提测 | MR（四件套审计）+ 正向同步 test + TAPD 提测评论 | 四件套全过；`contract: pending` 清零 |

**S3 是本系统的灵魂**：开发前把「功能点清单」（条款 × 测试用例 × 方案落点 × 排期）交用户确认——确认 OK 后这份清单就是开发契约；S7 完成后用**同一份清单**逐条自查——开发前当契约、完成后当验收，同一数据两次消费，天然闭环。

## 6. 核心数据模型

### 6.1 条款（Clause）——系统原子单元

```json
{
  "clause_id": "C-012",
  "text": "站点列表为空时展示空态插画与「去battery-swap」按钮",
  "type": "boundary",              // feature|boundary|ui|tracking|permission|release
  "source": {
    "from": "tapd_description",    // tapd_description|tapd_attachment|tapd_comment|lanhu|oral|inferred
    "locator": "章节3.2·第4段",
    "anchor": "空态插画与去battery-swap按钮"  // 位置回验用，必须能在原文命中
  },
  "priority": "P0",
  "status": "draft|confirmed|implementing|self_tested|ui_checked|case_audited|delivered",
  "design_refs": ["lanhu:screen_03/empty_state"],
  "risk_refs": ["lessons:2026-09-10-shared-popup-host-pollution"],
  "contract": "confirmed",          // confirmed|pending（接口契约状态）
  "test_cases": ["TC-034", "TC-035", "TC-036"]
}
```

### 6.2 功能点清单 / 三向追溯矩阵（S3 确认、S7 自查的唯一证据源）

| 条款 | 用例 | 方案设计点 | 代码落点(文件:行) | 排期 | 状态 |
|---|---|---|---|---|---|
| C-012 | TC-034/035/036 | EmptyView 绑定 | SiteListFragment.kt:120 | D1 | case_audited |

规则：无条款对应的代码改动 = 超范围（S4 对账拦截）；有用例无条款 = 缺失功能点或用例多写（S1 交叉核对上抛）；有条款无用例且测试库无自建用例 → 自测用例补位（标 `self_generated`）。

### 6.3 评审包（ReviewPack）

四清单：缺口（缺口规则表命中）、歧义（两种解读并存）、风险（rag 命中历史教训）、用例-PRD 不一致。每项带：编号、问题、依据、产品/测试答复列（空）。

## 7. 关键模块设计

### 7.1 prd_parser.py（输入 → 条款）

**输入适配层**：

| 来源 | 处理 | 备注 |
|---|---|---|
| tapd_description | HTML 抽文本，保表格结构 | 主嫌疑源 |
| tapd_attachment | word/pdf → python-docx / pdftotext | PRD 常藏附件 |
| tapd_comments | 楼层化 | 补充口径 |
| lanhu design_data | 屏/元素/状态展开（B 档主力） | 结构化数据非图片 |
| external_doc | 语雀/飞书链接 | 接口预留 |

**A 档流水线**：清洗 → 分节 → LLM 条款抽取（prompt 内嵌 schema + 3 few-shot）→ **位置回验** → 打标 → 风险挂载（`rag-api search` 关键词，命中历史教训自动挂 `risk_refs`）→ 产出 clauses.json + 人审视图。

**位置回验（防幻觉机械化）**：每条款 `anchor` 必须在原文中字符串命中（允许空白归一化），失败 = 拒绝进清单、落「待人工确认」区。

**B 档三角合成**：一句话 → LLM 意图解析（输出：涉及页面/动作/预期）∪ 蓝湖稿状态展开（每屏每状态一候选条款）∪ 代码现状反查（`inferred` 基线条款）→ 三方合并去重 → 人审。

**用例交叉核对（S1 内执行）**：`get_entity_relations(story_tcase)` + `get_tcases` 拉关联用例 → 每用例 expectation 与条款比对：PRD 有用例无（测试可能漏）→ 进评审包提示；用例有 PRD 无（PRD 缺口或用例多写）→ 进评审包确认；两侧都有 → 建立 6.2 映射。

### 7.2 review_pack.py（评审四清单）

**缺口规则表**（检查「该有的条款类型是否缺席」）：

| 规则 | 触发逻辑 |
|---|---|
| 空态/异常 | 页面条款存在但无 boundary 条款 |
| 弱网/超时 | 接口调用条款无对应异常条款 |
| 并发/重复操作 | 状态变更条款无幂等条款 |
| 多端差异 | 双仓需求无 iOS/Android/Flutter 一致性标注 |
| 埋点 | 新页面/按钮无 tracking 条款 |
| 灰度回滚 | release 条款缺失 |
| 旧版兼容 | 数据结构/接口字段变更无兼容条款 |
| 接口契约 | 涉及新接口但无接口文档 → 「契约何时给？字段在哪确认？」 |

**歧义检测**：LLM 对每条款生成两种合理解读，自筛牵强项后进清单请产品拍板。
**风险清单**：rag 检索命中 + TAPD 根因分类统计反推（「需求边界遗漏」「设计还原遗漏」高频类 → 检查点）。
**用例不一致清单**：来自 7.1 交叉核对。

### 7.3 checklist_matrix.py

- S3：生成功能点清单骨架（条款 × 用例 × 待填方案/落点/排期）→ **用户确认 = 开发放行**
- S4 超范围对账：diff 改动文件 × 矩阵落点比对，无关联改动 → 警告，补条款或回退
- S5：每条款生成 ≥3 自测用例（正常/边界/异常），填可审计自测表
- S9：矩阵导出为提测说明「功能点-用例对照表」——测试拿到的不是「已自测」三个字，是逐条证据

### 7.4 ui_diff.py（分层对照）

| 层 | 对照内容 | 方式 | 自动化度 |
|---|---|---|---|
| L1 | 文案 | 蓝湖标注文本 vs uiautomator dump | 全自动 |
| L2 | 元素存在性/结构 | design_refs vs 页面 dump | 全自动 |
| L3 | 尺寸/颜色/间距 | 标注值 vs 代码值 | 半自动（待查表） |
| L4 | 视觉观感 | 切图 vs Maestro 截图 | 人眼兜底 + AI 辅助描述 |

S6 守卫只卡 L1/L2；L3/L4 出待查清单由人复核。UI 走查复用 bugfix-gate 的 Maestro 车道 + 测试租约 + 截图预算（≤5 张/会话）+ 轨迹库。

### 7.5 case_audit.py（S7 用例逐条自查——用户明确要求的闭环）

输入：S3 确认的功能点清单（含用例映射）。
流程：逐用例 → 定位关联条款与代码落点 → 实际执行验证（按 bugfix §6.0 验证策略分诊：V1 代码推演 / V2 Mock 等价（`xa-api-replay`）/ V4 Maestro 旅程；禁止无证据打勾）→ 结论+证据写入自查表。
三条款：

1. 用例测的行为找不到条款与落点 = **功能遗漏** → 回 S3 补方案，禁止带病进 S8
2. 用例 expectation 与条款/PRD 冲突 = **不一致** → 上抛产品/测试确认，不得擅自判一边对
3. 无关联测试用例的需求 → 用条款清单 + S5 自生成用例做全量自查（等价闭环），并在提测说明注明「无测试用例，按条款自查」

### 7.6 score.py（完成度评分）

| 维度 | 分值 | 证据来源 |
|---|---:|---|
| 功能点覆盖率 | 25 | 矩阵 implemented+ / confirmed 总数 |
| 边界与异常覆盖 | 20 | boundary 类条款自测结论 |
| UI 还原 | 20 | ui_diff 清零记录 |
| 非功能（埋点/灰度/兼容） | 15 | 对应类型条款闭环 |
| 用例自查完整度 | 20 | S7 自查表 |

封顶：矩阵缺行 79；条款无自测证据 84；UI 未过 L1/L2 89；`contract: pending` 未清零 89。≥95 达提测门槛。评分与测试实际反馈的偏差 = V3 校准数据。

## 8. 分支与 MR 规范（继承 bugfix-gate 判据，完整搬入）

**S4 分支守卫**：

- 需求分支从 **MR 目标主分支（master-android / master-ios）最新 commit** 拉出，命名按项目 AGENTS.md（feature/xxx）
- **禁止从 test 分支拉出**——「在 test 上联调」不是从 test 拉分支的理由（bugfix-gate V6.2.2 基线判据，!623 P0 事故同源坑）
- 建分支前对照 `branch-matrix.team.json`；多 checkout 项目（ManagerApp 国内/海外、双仓）先核对工作区与仓库归属
- 完成后**正向 merge 同步 test 分支**（feature → test 方向）供 TEST 打包；**禁止 test 反向合入 feature/master**（2026-09-18 MR 冲突事故）

**S9 交付守卫**：

- MR 四件套审计（建 MR 后、宣告完成前强制回读）：① commits 数 = 预期；② changes 文件数 = 预期；③ merge_status = can_be_merged；④ 描述中 TAPD 单号全部 Markdown 链接化
- 评分、评审包等过程产物禁入 commit message / MR 标题描述（同 bugfix §7.3 边界）
- commit/push/merge 等用户独立明确授权；流程执行复用 `$SaasManagerBranch`、`$android-jenkins-test-merge`、mr-submission.md 规范

## 9. 执行编排

- **SKILL.md 触发词**：「做需求」「开发 XX 需求」「评审这个 PRD」「需求走查」「对照用例自查」
- **车道模型**（三铁律原样继承）：A 道（构建+自测/走查执行，租约内）/ B 道（只读：蓝湖拉取、用例拉取、RAG 检索、矩阵草稿、UI dump）/ 写操作（git/TAPD/MR）单线程归编排线程；证据带 `laneA|laneB` 道标记
- **预算看门狗**：按阶段设预算——S0-S1 ≤30min、S2 ≤15min、S3 ≤40min、S5-S7 视体量；超预算输出检查点（已花费/卡点/可选路径）等用户拍板
- **降级**：主模型 429 → `degrade --mode readonly`（可解析/对照/写本地草稿，禁一切外部写），lite 模型接轻量节点

## 10. 与 bugfix-gate / bugfix-agent 的关系

- 入口分流：bug 单 → bugfix-gate 纪律 + bugfix-pipeline 驱动 **bugfix-agent 引擎**（LangGraph）；需求单 → story-gate 纪律驱动 **story-agent 引擎**（姊妹引擎）
- 引擎层共享：验证子图（device_backend/adb_actions/ios_actions）、gate-check 模式、interrupt 闸门语义、SqliteSaver 断点、账本落盘模式、replays 回放验收——实现时从 bugfix-agent 源码 import 或按其模式复制，改共享层须最小化并回归 bug 流
- 纪律层共享：rag-api.sh、testpool.sh、resilient.sh、capture.py、Maestro 车道、AI-KB
- 交叉：story 流 S4 开发期改公共组件 → 触发 bugfix 的行为守恒矩阵（零回归红线不豁免）；需求开发引入的 bug 回 bugfix 流，复盘 lesson 反哺 review_pack 风险检索
- TAPD 归口：story 流挂 stories，提测评论格式参照 bugfix §8.1 规范（根因/证据字段换成功能点对照与自查结论）；提测后置动作（字段写入/流转/截图贴单走 GitLab uploads）按 bugfix-agent 已自动化链路对齐

## 11. 外部集成

| 系统 | 用途 | 接口 |
|---|---|---|
| TAPD | 需求单/附件/评论 | `get_stories_or_tasks` / `get_entity_attachments` / `get_comments` |
| TAPD | **关联测试用例** | `get_entity_relations(story_tcase)` → `get_tcases`（steps/precondition/expectation） |
| TAPD | 提测评论回写 | `create_comments`（story） |
| 蓝湖 | 设计稿结构化数据/切图 | `get_lanhu_design_data(project_id)` / `download_design_images` |
| AI-KB | 历史教训检索 | `rag-api.sh search`（09_Lessons 索引） |
| GitLab/Jenkins | MR 与打包 | git 命令 + mr-submission.md + `$android-jenkins-test-merge`（无 MCP，脚本链路） |
| xa-api-replay | 契约核验/Mock 等价 | 复放真实接口响应（`contract: pending` 清零的证据手段） |

注意：`get_stories_or_tasks` 的 description 为 HTML 富文本；附件下载链接有时效（约 300s），拉取后立即本地化。

## 12. 实施计划（每期验收不过不进下期）

| 期 | 范围 | 工作量 | 验收标准 |
|---|---|---|---|
| **V1（第 1 周）** | S0-S3：prd_parser（A 档）+ review_pack + 功能点清单确认 | 2-3 天 | 跑 1 个 A 档真实需求：条款人审修改率 <30%；评审问题被产品确认率 >50%；用例交叉核对跑通 |
| **V1.1（+3 天）** | B 档三角合成（占司内需求大头） | 3 天 | B 档需求功能点清单经产品确认「理解偏差」= 0 次 |
| **V2（第 2-3 周）** | S4-S5：状态机接管 + 矩阵对账 + 超范围检测 + 分支守卫 | 3-4 天 | 一单全流程走完，矩阵覆盖 100%，超范围警告 0 漏报 |
| **V3（第 4-5 周）** | S6-S9：ui_diff + case_audit + score + 交付自动化 | 3-4 天 | 评分与测试反馈偏差可解释；提测说明自动生成 |
| **V4（后续）** | 估时校准（timing 回归）、`private/lessons/requirement-cases/` 沉淀、C 档外部文档适配（语雀/飞书） | 按需 | 估时误差 <20%；需求类案例独立成库与 bug 流对等 |

> 引擎备注：V1 起即按姊妹引擎架构落地（LangGraph + interrupt 闸门），LangGraph「简历版重表达」一说作废——生产实现本身就是 LangGraph 项目，可直接作为转型简历的技术凭证。

## 13. 风险与对策

1. **PRD 质量差 / 一句话需求** → 条款解析会先暴露流程问题；评审包与功能点确认闸门正是向产品要质量的杠杆
2. **AI 条款幻觉** → 位置回验机械拒绝 + S1/S3 双人审闸门
3. **蓝湖标注不全** → L1/L2 降级 dump 对照，L3/L4 退人工清单
4. **无测试用例** → S7 等价闭环（条款 + 自生成用例全量自查），提测说明显式注明
5. **接口文档缺失** → `contract: pending` + xa-api-replay Mock 等价 + S9 清零守卫（逻辑自洽但字段不存在 = Case 28 式假完成，必须契约证据拦截）
6. **过度工程** → V1 无任何基建投入（纯 prompt 脚本）；每期验收数字不过即停
7. **流程习惯风险（最大）** → IM 口径回捞 TAPD、确认后才开发、逐条自查打勾——三件事靠人执行，系统只做强制记录；第一单不走完整流程 = 系统死了一半

## 14. P0 待确认依赖（开工前提）

| # | 依赖 | 状态 |
|---|---|---|
| 1 | TAPD workspace_id | ❓ 待提供 |
| 2 | 蓝湖 project_id（常用项目） | ❓ 待提供 |
| 3 | 一个 A 档真实需求单号（V1 首单样本） | ❓ 待提供 |
| 4 | 一个 B 档真实需求单号（V1.1 样本） | ❓ 待提供 |
| 5 | 评审缺口反馈渠道（评论/会/IM） | ❓ 待确认 |
| 6 | 接口文档载体（Postman/Swagger/无） | ❓ 待确认 |

## 15. 附录

### 15.1 目录结构（完工后）

```
agent-infra/story/
├── prd_parser.py / review_pack.py / checklist_matrix.py
├── case_audit.py / ui_diff.py / score.py
└── out/<run-id>/
    ├── intake.json / clauses.json / review_pack.md
    ├── feature_baseline.md / matrix.csv
    ├── self_test_table.md / ui_diff.md / case_audit_table.md
    ├── score.md / deliver_note.md
    └── events.jsonl（复用状态机事件流）
```

### 15.2 条款抽取 prompt 骨架要点（V1 实现时展开）

- 输入：原文（带章节号）+ schema + 3 个 few-shot（A 档：带边界的功能条款；B 档：蓝湖状态反推；oral：评论回捞）
- 硬指令：① 每条输出必须带 anchor 原文片段；② 禁止合并多个行为为一条；③ 禁止推测 PRD 未写的默认行为（推断放 `inferred` 且单独标注）；④ 输出后自检一轮：逐条回验 anchor 可命中，未命中自行剔除并进「待人工」清单
- 输出：严格 JSON，schema 见 §6.1

### 15.3 自查表格式（S7 产出，对齐可审计自测表）

| 用例 ID | 来源(tapd/self) | 关联条款 | 场景 | 预期 | 实际 | 结论 | 证据 | 验证策略 |
|---|---|---|---|---|---|---|---|---|

> 灵魂拷问（沿用主会话口径）：① 下一个需求来的时候是「先试 V1」还是「这次赶工期下次再用」？不走流程系统就白建；② workspace_id 和 project_id 今天能拿到吗？它们是 V1 唯一硬前提；③ IM 里产品口径上一次落进 TAPD 评论是哪一单？想不起来，先建习惯再建系统。
