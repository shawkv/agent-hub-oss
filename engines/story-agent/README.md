# story-agent —— 需求交付流 V1 引擎（bugfix-agent 姊妹引擎）

> 版本：V1（S0-S3）· 方案 SOT：`../story-gate-v1.md` · 入口 skill：`~/.agents/skills/story-gate/SKILL.md`
> 状态：**离线回放验收全绿（57 断言 + CLI 跨进程断点续跑 DONE）；真实 A 档单验收已完成（1270036 实战，S0 有效/S1 起人工兜底）**
> **V2 规划：`V2_PLAN.md`（2026-10-15，基于 1270036 首次实战复盘；P0=提测后迭代环 S10 + 条款输入源扩展）**

## 定位

把「PRD → 条款 → 评审 → 功能点确认」从散文编排 skill 升级为引擎强制的 LangGraph 状态机：
路由全部是代码、LLM（GLM）只进分析节点、2 个人工闸门用 `interrupt()`、断点续跑用 SqliteSaver。
闸门②（功能点基线）批准即开发契约生效——V1 在此处以 DONE 收敛，S4-S9 由 V2/V3 接管。

## 图结构

```
START → intake(S0 输入分诊+用例拉取) → clause(S1 条款解析+位置回验+交叉核对)
      → gate1【闸门① 条款基线】─未批准→ finalize(ABORTED)
      → reviewpack(S2 四清单) → reviewconfirm【interrupt 循环：评审反馈回填 oral 条款】
      → feature(S3 功能点矩阵) → gate2【闸门② 开发放行】→ finalize → END
```

- 判定全代码：档位规则、位置回验（anchor 空白归一化命中）、缺口规则表 9 条、中文二元组词面映射
- 降级：GLM 缺 key/失败 → interrupt 向会话索要条款（不 exit）；replay 模式不碰网络/GLM

## 用法

```bash
.venv/bin/python -m src.pipeline.run --story <TAPD需求单号> [--ws 10000000] [--design-tool lanhu|figma]
.venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'    # 退出码 30 后恢复
.venv/bin/python -m src.pipeline.run --replay replays/story-A-demo.json     # 离线回放验收
.venv/bin/python -m src.pipeline.run --story <TAPD需求单号> --prd-url '<钉钉/飞书/语雀链接>'   # 直接用在线 PRD
.venv/bin/python tests/test_prd_parser.py && .venv/bin/python tests/test_review_pack.py && .venv/bin/python tests/test_pipeline.py && .venv/bin/python tests/test_webdoc.py
```

### 在线 PRD（--prd-url）

TAPD 正文只是外链模板时，不用再手工导出：

- `--prd-url <链接>`：显式指定，S0 抓成本地 Markdown 并当 `--prd-file` 用
- 正文里只有一条文档链接（去掉 URL 后正文 <50 字）且无附件：S0 **自动识别并抓取**
- 支持的域名：钉钉文档、飞书/Lark、语雀、Notion、腾讯文档、Google Docs、Confluence、石墨/WPS、公众号
- 抓取产物落 `private/reports/pipeline-runs/<run_id>/prd_web/`（article.md + images/）
- 失败即中止并写明原因（未登录/权限不足/正文过短），**不会降级成空正文**
- 登录态复用 `~/.agents/skills/web-doc-reader` 的浏览器 profile；首次需扫码一次
  （`node ~/.agents/skills/web-doc-reader/scripts/read-doc.mjs '<链接>' --wait-login 180`）

退出码：0 完成 / 30 人工闸门挂起 / 1 失败。账本与产物落 `private/reports/pipeline-runs/<run_id>/`；
checkpoint 独立分库 `~/.agents/story-agent/checkpoints.sqlite`（与 bugfix-agent 互不干扰）。

## 验收记录

- 2026-10-09 离线回放：`tests/` 三份 57 断言全绿；CLI `--replay` 首跑挂起闸门①（exit 30）→
  4 次跨进程 resume（闸门①批准 → 评审 sent=false 再挂起 → 反馈回填 → 闸门②批准）→ DONE（exit 0）。
  位置回验真实拒收 1 条幻觉条款；用例交叉核对真实映射 1 条 + 不一致 1 条。
- 2026-10-10 V1.1 前置增强（对应历史事故）：①S0 端/仓库归属确认（--repo 或 interrupt，禁止猜 repo——
  Case 6/7 同源坑）；②附件下载立即本地化 + docx/txt/md/pdf 解析（300s 时效坑位）；③方案骨架强制
  UI 切图纪律（lesson 2026-08-17）；④状态展示链路追踪小节 + GAP-10（development.md 门禁）。
  回放验收：70 断言全绿，CLI 全链路 DONE，附件条款跨文本锚点命中入清单（C-006 tapd_attachment），
  矩阵含 repo 列。python-docx 已入 venv；pdf 依赖 pdftotext（poppler，缺失时显性报错）。
- 待办：真实 A 档需求单跑通 S0-S3（验收标准：条款人审修改率 <30%、评审问题产品确认率 >50%）。
- 2026-10-16 首个定制 A 档实战（1274294 关堆，S0-S3 全程 DONE）：暴露并修复 StoryState 漏声明
  `targets/design_tool/prd_file/clauses_manual` 四字段——LangGraph 按 schema 建 channel，
  输入 state 未知键被静默丢弃，`--prd-file` 从未进入回验文本导致 16 条条款全部误判未命中。
  修复后 tests/ 70 断言全绿。lesson：`private/lessons/2026-10-16-langgraph-typeddict-state-schema-drops-input-keys.md`。
  同单实证：relations 端点 403（待联调）、GLM 抽取两次失败（超时/思考耗尽）均降级人工条款兜底成功。

## 端点验证状态（诚实标注，禁止当已验证使用）

| 调用 | 载体 | 状态 |
|---|---|---|
| story / comments 查询 | `~/.codex/bin/agent-bridge/tapd-api.sh` | ✅ 生产已验证（bugfix 流同款） |
| attachments / relations(story_tcase) / tcases | `scripts/tapd-story.sh` | ⚠️ 按 TAPD OpenAPI v2 推定，**首个真实单联调时校验**；失败如实记账本 |
| 风险检索 rag-api | — | ❌ 未落地 → 已降级为 grep 09_Lessons 关键词匹配（tools.lesson_search） |
| 蓝湖/Figma | 会话层 MCP | V1 引擎不直连，S0 记录来源（--design-tool） |

## 与 bugfix-agent 的关系

引擎骨架照抄（run/graph/nodes/state/llm/tools 模式逐文件对齐）；共享层零改动——
本目录不 import bugfix-agent 源码（验证子图 S6 才需要，届时按 handoff §3 复用并回归 bug 流）。
S4-S9 纪律（分支守卫/自测表/UI 对照/用例自查/评分/MR 四件套/提测回填）直接引用 bugfix-gate V6 对应章节。

## S5/S7 e2e 执行接缝（V2/V3 前置）

**自测验证统一口径（2026-11-17 确立）：自测/回归验证优先走 e2e 资产池，跑不了才显式降级。**

S5（条款自测）与 S7（用例自查）当前**未实现**（V1 = S0-S3，S4-S9 在 `src/pipeline/graph.py`
里无节点）。`src/story/e2e_verify.py` 是这两阶段落地时的唯一执行入口——先把"怎么跑"
固定下来，避免届时另造一套：

```python
from src.story import e2e_verify

# 策略入口（优先 e2e，自带降级判定）
res = e2e_verify.prefer(files=[".../MineFragment.kt"], out_dir="/tmp/s5-ev")
# res: {status: VERIFIED|FAILED|UNCOVERED|DEGRADED, ok, verdict, source, degraded,
#       reason, asserts, fails, assets, out_dir}

# 只关心原始 verdict 时仍可用底层 run()
if e2e_verify.available():
    raw = e2e_verify.run(ids=["mine-tab", "home-launch"], out_dir="/tmp/s5-ev")
```

命令行（供节点/脚本/人工自测共用，退出码 0 仅 VERIFIED）：

```bash
cd engines/story-agent
.venv/bin/python -m src.story.e2e_verify --files <落点文件> --out <证据目录>
.venv/bin/python -m src.story.e2e_verify --ids mine-tab,home-launch --out <证据目录>
```

状态位口径（与 bugfix-gate V6 一致，不做第二套）：

| status | 来源 | 含义 |
|---|---|---|
| `VERIFIED` | 全 PASS | 唯一可写「自测通过」 |
| `FAILED` | 任一 FAIL | 有资产失败，附证据目录 |
| `UNCOVERED` | EMPTY | 无资产覆盖落点，**不算通过**，需补资产或降级人工/真机 |
| `DEGRADED` | 不可用/异常 | 框架跑不了，`reason` 说明，同样不算通过 |

- **按资产 ID 只跑相关用例**：S7 的用例与资产天然按 ID 对齐，不必按源码落点反查；
  需要按落点选时改用 `files=[...]`，两者可同时给（账本顺序、去重）。
- **子进程而非 import**：两个引擎都有名为 `src` 的包，直接 import 会撞包名；因此调
  `bugfix-agent` 的 `python -m src.e2e_assets`，只依赖其 stdout JSON 契约。
- **不在这里判通过**：模块只回传状态位/证据目录；`EMPTY`（无匹配资产）不等于零回归，
  `ok` 只在 `VERIFIED` 时为真，是否放行由阶段节点决定。
- 前置：`GLM_API_KEY` 可用 + 单台模拟器（`emulator-5554`）+ 目标 App 已安装；
  `available()` 只检查引擎模块与 `pipeline/e2e-assets/runner` 是否存在，不探设备。
- 环境变量：`BUGFIX_AGENT_DIR`（被调引擎目录）、`E2E_PROJECT_DIR`（执行目录）。
