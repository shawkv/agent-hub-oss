# agent-hub（中文说明）

> Private-first 的 AI 开发操作中枢：**知识中枢 + 四大门禁流水线（Bug 修复 / 需求交付 / 发版控制 / 自动化测试）+ 共享韧性内核（`engines/core/`）+ 多客户端规则技能同步**。

[English](README.md) | 中文

## 这是什么

agent-hub 原名 AI-KB（本地 AI 知识库），在实战中演进为四大核心能力：

- **知识中枢**：项目上下文、领域知识、事故复盘（Lessons）、模板的单一真源，任何 AI 客户端按需加载；
- **四大门禁流水线**（基于统一共享内核 `engines/core/`）：
  - **bugfix-agent**（P0→P9）——Bug 工单从接入到提测：真实根因 → 最小修复 → `e2e-pool` 优先验证（含防残影/防零断言假绿守卫）→ 评分 ≥95 → MR 四件套 → test 同步 → Jenkins；
  - **story-agent**（S0→S3）——需求从 PRD 到开发契约：条款抽取（`anchor` 必须命中原文，未命中机械拒收）→ 评审四清单 → **功能点基线经人确认后才写代码**，并已预留 S5/S7 的 `e2e_verify` 接缝；
  - **release-agent**（R0→R7）——发版自动化门禁：前置校验与新鲜度阻断 → 版本顺延 → 构建四维校验 → 多客户线产物 sha256 互异防串包 & Debug 后门拦截 → 灰度上传与复核；
  - **qa-agent**（T0→T8）——自动化测试执行引擎（QA-Master）：`qa_memory.db`（WAL + FTS5/LIKE 历史记忆）→ O1–O6 静态盲区猎杀（含 O3 缓存同源与 `--fail-on p0` 退出码门禁）→ 仓库外 `mitmproxy` 自动 Mock 分流与洁净门禁 → iOS 模拟器构建/断言/崩溃检测与临时产物定期清理（`ios-cleanup`）→ 钉钉表格事务回填 → `canary` 24 项 100% 校准门槛；
- **共享韧性内核与静态门禁**：
  - `engines/core/` 提供防穿透条件路由（`graph_guards`）、多供应商主备网关自动切换与平衡括号 JSON 解析（`llm_client`）、防假绿验证契约（`verify_contract`）及风险指纹策略（`risk_policy`）；
  - `tools/check_graphs.py` 对三引擎图结构、防穿透边界、LLM 规范、E2E 账本及 Skill 重名执行静态拦截；`tools/verify-hub.sh` 一键跑通全仓回归与 TypeScript 类型校验；
- **One Hub 同步中枢**：规则/技能/MCP/记忆单真源（`hub/`），一条命令同步到 Kimi / Codex / Claude / Cursor 等客户端，带漂移校验。

核心原则：**路由与判定全部是代码，永不交给模型**；LLM 只产出结构化分析；人工闸门是状态机上的 `interrupt()`，不可跳过。

## 快速上手

```bash
# 1. 全仓静态架构门禁 + 共享内核 + 三引擎回归 + TS 类型校验（改后必跑）
bash tools/verify-hub.sh

# 2. Bug 流水线
cd engines/bugfix-agent
.venv/bin/python -m src.pipeline.run --ticket <TAPD_ID>            # 闸门挂起 exit 30
.venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'
.venv/bin/python -m src.pipeline.run --replay replays/1081242.json  # 离线回放验收

# 3. 需求流水线
cd engines/story-agent
.venv/bin/python -m src.pipeline.run --story <需求单号> --repo <仓库> --platform android
.venv/bin/python -m src.pipeline.run --replay replays/story-A-demo.json

# 4. 发版流水线
cd engines/release-agent
.venv/bin/python -m src.pipeline.run --app shareapp-intl --lines ub,eco --type weekly
.venv/bin/python -m src.pipeline.run --replay replays/release-ub-eco-demo.json

# 5. 自动化测试引擎（qa-agent）
cd engines/qa-agent
python3 -m src.cli canary                                          # 24 项历史缺陷 100% 校准门槛
python3 -m src.cli query "vehicle_info"                            # 检索历史坑位/路由/规则
python3 -m unittest tests/test_qa_agent.py -v                      # 18 项 Fail-Closed 单测
# iOS 模拟器临时产物巡检/清理：
scripts/ios-sim.sh ios-cleanup --keep-apps 2 --keep-logs-days 7

# 6. Hub 同步
hub/sync-ai-tools.sh --apply && hub/sync-ai-tools.sh --check
```

## 文档

- [docs/architecture.md](docs/architecture.md) —— 完整机制文档（矢量 SVG 架构图、流水线全链路、信任等级 TL0–TL4、度量闭环、维护与复用指南）
- [engines/qa-agent/README.md](engines/qa-agent/README.md) —— QA-Master 自动化测试引擎（O1–O6 盲区猎杀、Mock 分流、证据链、钉钉事务回填、iOS 模拟器自动化与 `ios-cleanup`）
- [docs/mobile-e2e-debug-protocol.md](docs/mobile-e2e-debug-protocol.md) —— 移动端 E2E Debug 本地 Mock 注入协议（零后端污染，Android `src/debug/` + iOS `#if DEBUG` 物理隔离）

## 路线图

- [x] 四大门禁流水线生产落地（`bugfix-agent` V6.3.6 / `story-agent` V1 / `release-agent` V1 / `qa-agent` Phase 0–3）
- [x] 目录结构整改：编号目录 → 模块化布局（`engines/` / `pipeline/` / `hub/` / `docs/` / `standards/` / `templates/` / `private/`）
- [x] 隐私分离：运营层迁入 gitignore 的 `private/`，`tools/scrub-check.sh` 守卫开源导出门禁
- [x] 共享内核与全仓门禁：`engines/core/` + `tools/check_graphs.py` + `tools/verify-hub.sh`
- [ ] 开源发布：MIT + CI + 带脱敏门禁的导出脚本（全新 git 历史；本仓保持 private）
- [ ] story-gate V2/V3：开发期接管（S4–S10）、影响面自动图谱、影子模式信任升级

## 状态

私有仓库，日常生产使用中；开源版将按导出流程发布（MIT）。
