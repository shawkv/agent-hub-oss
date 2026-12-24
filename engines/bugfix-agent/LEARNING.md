# LangGraph 学习大纲（理论 → 实践）

> 用法：先按第一部分补理论（自查问题能答出即过关），回来后从 M1 开跑。每一步都有可验证的产出，不许"看懂了"就算完。
> 配套：种子文档 `README.md`（图设计草案）、验收资产 `../pipeline-scripts/`。

## 第一部分：理论清单（按学习顺序）

### 1. 核心心智（半天）
- [ ] LLM 应用 = 循环状态机，不是一次性调用（对比 chain 与 graph）
- [ ] Agent 循环三要素：感知（读状态）→ 决策（路由）→ 行动（调工具）→ 更新状态
- [ ] **自查**：为什么说"路由逻辑必须是代码，不能交给模型即兴"？（提示：确定性护栏）

### 2. StateGraph 与 State（半天）
- [ ] State 是什么：共享数据对象；TypedDict/Pydantic 定义 schema
- [ ] reducer：节点返回的增量如何合并进 State（默认覆盖 vs `add_messages` 追加）
- [ ] **自查**：我们的 run 账本（ticket/triage/stages）如果映射成 State，哪些字段该追加、哪些该覆盖？
- 资料：官方 tutorials/introduction + low-level 概念页 State 章节

### 3. 节点与边（半天）
- [ ] 节点函数签名：`f(state) -> partial_state`
- [ ] 普通边 vs 条件边（`add_conditional_edges`，路由函数返回节点名/END）
- [ ] 入口点、终点（`START`/`END`）
- [ ] **自查**：根因四态（CONFIRMED/PARTIALLY/SUSPECTED/UNKNOWN）如果是路由函数，返回值该长什么样？

### 4. interrupt 与 checkpointer（一天，重点）
- [ ] interrupt 的机制：图在指定点挂起，State 冻结，`Command(resume=...)` 恢复
- [ ] checkpointer：`MemorySaver`（玩）vs `SqliteSaver`（真用）；thread_id 是什么
- [ ] 断点续跑：进程重启后如何恢复同一张图
- [ ] **自查**：我们的 3 个人工闸门各自应该用 interrupt 还是条件边终止？为什么？
- 资料：官方 human-in-the-loop 与 persistence 两篇 how-to

### 5. 工具节点模式（半天）
- [ ] 节点里调外部能力（脚本/OCR/LLM）：输入从 State 取，输出写回 State
- [ ] LLM 节点的正确位置：诊断、生成、理解类工作放节点里；放行决策不放
- [ ] **自查**：diagnose_node 该让 LLM 输出什么结构，才能让 retry_node 用代码消费？

### 6. 进阶（用到再学，先混个眼熟）
- [ ] 子图（subgraph）：图作为节点——验证器图将来嵌入 pipeline 大图
- [ ] 并行分支（Send API）：多工单并行的基础
- [ ] 流式输出（stream）：看图的执行过程，调试利器

### 不必学（省时间）
- LangChain 的 chain/prompt 模板大全家、create_react_agent 等预置封装（先手写图，理解后再说）

## 第二部分：实践里程碑（回来后照做）

| 里程碑 | 内容 | 验收 | 练到的概念 |
|---|---|---|---|
| **M1** | venv 装 langgraph；smoke-login.json 图化（无自愈） | 31 步 PASS，与脚本版一致 | State/Node/边 |
| **M2** | 人为造一个断言失败 → diagnose→retry→PASS | 无人工自愈成功 | 条件边、诊断节点（LLM 入图） |
| **M3** | 重试耗尽 → interrupt → 人工给新动作 → 续跑 | checkpoint 恢复不重来 | interrupt/checkpointer |
| **M4** | 图产出证据接回 gate-check（条件6） | verify-fix.sh 证据链闭合 | 系统集成 |

手写纪律（陪跑约定）：**State schema 和路由函数你亲手写**，节点函数 AI 生成你审。每个里程碑结束回答一个问题：这段代码错了会在什么输入下错？

## 第三部分：回来开工的口令

> "继续 M1" —— 新会话读 `private/reports/daily/2026-08-17.md` + 本文件即可接着跑。

## 进度（2026-08-20）

- M1 已验收：smoke-login 31 步 PASS，与脚本版结果一致。state.py / route() 由 AI 直接实现（2026-08-20 用户授权）；**手写练习改为在 demo 中自行重做**——本文件第一部分理论清单照旧，自查问题不变，练习时把 `src/_reference/` 当对照答案。
- M2 已落地（图机制层）：diagnose 节点 = 规则引擎白名单 + GLM 建议（采纳前必须过白名单）——正是第 5 节「LLM 节点的正确位置」的实操：模型建议、代码执行。确定性测试 `tests/test_m2_heal.py`。练习自查：为什么 GLM 的恢复建议必须过白名单才能执行？

## 推荐资料（少而精）

1. 官方入门：https://langchain-ai.github.io/langgraph/tutorials/introduction/
2. 官方概念页（State/Reducers/Human-in-the-loop/Persistence 四节）
3. 中文实战课：https://agent.csdn.net/6a4e0c0f662f9a54cb8b14d2.html
