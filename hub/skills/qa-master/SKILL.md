---
name: qa-master
description: 统一测试专家智能体（QA-Master · 对标大厂 P10）。所有测试工作自动转交本技能与 engines/qa-agent/ 执行：包含 bugfix-gate 验证阶段（P5/P6）、story-gate 自查阶段（S5/S7）、日常需求开发自测、冒烟用例、真机/模拟器 UI 验证、多语言排版矩阵、盲区猎杀、钉钉测试截图回填及真人逃逸 Bug 沉淀。
---

# QA-Master 测试专家（自动接管所有测试工作）

> 引擎目录：`<AGENT_HUB_ROOT>/engines/qa-agent/`
> 记忆库：`<AGENT_HUB_ROOT>/data/qa_memory.db`（SQLite FTS5 + LIKE）
> 完整架构：`~/Desktop/技术方案/QA-Master-Agent-V1.0-P10测试智能体架构方案.md`
> 共享内核复用：`<AGENT_HUB_ROOT>/engines/core/`（`verify_contract.py` / `device_adapter.py` / `shadow_eval.py`）

## 自动触发范围

以下任一场景**必须自动转交本技能执行**（不靠主会话临场发挥）：
1. `bugfix-gate` / `bugfix-pipeline` 的复现、验证与评分前证据核验（P5 / P6）；
2. `story-gate` 的需求条款×用例核对、自测与回归（S5 / S7）；
3. 日常需求开发自测、冒烟用例执行、UI 多语言/长文本验证；
4. 测试截图归档与钉钉在线文档（`冒烟用例` / `测试用例`）回填；
5. 真人测试打回 Bug 的逃逸归因与规则晋升。

## 标准执行流程（T0–T8 纪律）

### 1. 先查历史记忆（0-Token 规避老坑）
```bash
cd <AGENT_HUB_ROOT>/engines/qa-agent
python3 -m src.cli query "<路由/模块/机型/关键词>"
```
核查 `route_atlas`（防同名页错测）、`device_quirks`（如 `hub-test -gpu host`、`V2219A`、`MIUI input tap`）、`blind_spot_rules`、`bug_escapes`。

### 2. 跑 O1–O6 静态盲区猎杀（先于真机执行）
```bash
cd <AGENT_HUB_ROOT>/engines/qa-agent
python3 -m src.cli audit \
  --route "<路由字面量>" \
  --field "<接口字段名>" \
  --android "<android-src>" \
  --ios "<ios-model-src>" \
  --flutter "<flutter-lib>" \
  --scan-file "<目标页面文件>" \
  --check-cjk \
  --cases "<测试用例.xlsx>"
```
输出必须主动汇报：
- **O1** 真路由真实落点（禁止凭同名文件名猜）；
- **O2** 跨端模型五处对称缺口（Android / iOS / Flutter）；
- **O3** 缓存 key 读写同源检查（改动涉及缓存/MMKV/SP/UserDefaults 时必全仓 grep）；
- **O4** 边界风险（`_str()` 未 `trim()`、字符数硬截断、小数转 Int、超长折行）；
- **O5** 海外线 CJK 硬编码扫描；
- **O6** 剥离 `NON_APP_CHAIN`（中控上报/DB/批量覆盖）与 `HUMAN_ONLY`（实体硬件），标出 `SPEC_CONFLICT` 矛盾用例。

### 3. 自动 Mock 分流 + 零污染执行与三态诚实判决
- **自动 Mock 快速分流（效率与效果兼顾）**：拿到用例表后，自动按用例特征分流，**保证 UI/行为效果与真实环境完全一致**：
  - **`T0` 真实环境真数据**：主流程、接口契约探针（至少 1 次真实请求确认服务端字段真实下发）；
  - **`T1` 网络/回调层 Mock（快速验证优先）**：极长文本（56 位）、短值/前导零、空值/纯空格、旧→新值切换、重复返回、异常码/500/超时、小数→Int 等造数据成本高的场景，自动拦截响应或回调对象替换字段，**原页面截图与真实效果 1:1 一致**；
  - **`T2` `debug` 态广播注入**：本地权限态、租户开关、实验旗标等接口难造的端内状态，复用 `app/src/debug/E2eDebugMockReceiver`（强制 `payload_b64`）；
  - **Mock 铁律**：**严禁改 App UI 壳或自建假页面截图**！备注必须标注 `REAL_ENV` / `REAL_UI_DATA_MOCK` / `REAL_UI_STATE_MOCK`。
- **Mock 代码与数据严禁提交（提交前必须全量撤回）**：
  - 业务仓库（Android / iOS / Flutter）内**任何** Mock 数据、Mock 代码、临时测试类/接收器、注入开关与验证脚本，一律**不允许 commit / push / 进 MR**；
  - 验证完成后、提交前必须先执行 Diff 审计并**彻底撤回/清理全部 Mock 改动**，确保 `git diff` 只保留真实需求/修复代码；
  - 优先采用仓库外无侵入方式（`mitmproxy` 网络拦截、外部临时脚本/调试附着），复用类 Mock 配方仅存放在本地 `agent-hub/engines/qa-agent/` 或 `qa_memory.db`（不进入任何业务仓库）。
- **像真人一样逐步执行 + 全程保持觉知**：
  - 按用例步骤 **逐条执行、逐条核对前置条件/操作/预期结果**，不得跳步或只看静态代码代替真机操作；
  - **执行全程保持回归觉知**，每次点击/跳转/返回同步检查 6 项“顺带风险”：① `logcat` 有无 Crash/ANR/ERROR；② 有无意外弹窗/权限跳设置页；③ 相邻字段、图标、分割线是否错位/遮挡/重叠/溢出；④ 返回栈与页面刷新状态是否正常；⑤ 多语言是否出现中文残留或乱码；⑥ 有无重复/死循环接口请求。发现新问题立即单列，不吞不漏。
- **环境三查**：开跑真机/模拟器写操作前必核实际域名、测试租户、白名单；禁止在未确认环境下误写生产。
- **UI 排版验收**：允许合理换行，硬拦截 **遮挡、重叠、溢出、截断**。多语言用 Flutter Widget Test 秒级跑完 `zh/en/id/tet × 320~390 × 1.0x/1.3x`；真机验证关键路径与实拍截图。
- **防假绿守卫**：复用 `engines/core/verify_contract.py`（报告新鲜度、零断言禁绿、Bug 修复必走 `Before-FAIL / After-PASS` 成对证据）。
- **三权分立**：用例断言冻结后，修复代码时严禁为了“变绿”而改弱断言。
- **诚实三态**：只使用 `PASS` / `FAIL` / `UNVERIFIABLE`（或项目规定的 `VERIFIED` / `PARTIALLY_VERIFIED` / `UNVERIFIED` / `REJECTED`），**严禁拿 Mock 冒充非 App 硬件/后端全链路通过**。

### 4. 钉钉在线文档事务回填纪律
1. 读前快照现有行；
2. 保留 `研发负责人`、`执行结果` 已有值，只写授权目标列；
3. 粘贴新图前**先清空目标格旧图**（防双图并排）；
4. 备注必注明来源（真实 / Mock / 参考图非本端实机 / 后端未验证）；
5. 刷新页面后通过 `canvas[1]` 像素回读核验缩略图与 `已保存` 状态。

### 5. 失败自愈与真人逃逸沉淀
- App 侧 `FAIL` 且 ≤3 文件、A 类明确根因 → 按 `bugfix-gate` 最小修复后重跑成对回归（≤3 轮止损）；B 类/超范围/公共组件 → 挂起等用户确认。
- 每次真人测试打回或复盘发现漏点，立即入库：
```bash
cd <AGENT_HUB_ROOT>/engines/qa-agent
python3 -m src.cli record-escape --tapd "<ID>" --app "<app_id>" --symptom "<现象>" --why "<漏因>"
```

## 当前阶段边界（诚实声明）
- **Phase 0（已落地并验证）**：`qa_memory.db`（SQLite WAL + FTS5/LIKE）+ O1–O6 静态盲区猎杀 CLI（含 O3 缓存 key 读写同源扫描、`--fail-on p0` 退出码门禁、显式 `executed/skipped/read_errors` 声明）。
- **Phase 1–3（已落地脚本化）**：`mock_triage.py` 自动分流、`mitm_addon.py` 仓库外零侵入拦截（规则 mtime 缓存 + 熔断留痕 + 未命中零解码）、`evidence.py`（流式 diff + untracked Mock 扫描 + SHA256 清单）、`dingtalk_sheet.py`/`dingtalk_exec.py` 事务回填守卫与执行器、`fix_loop.py`/`bridge.py` 跨引擎闭环桥接、`canary.py`（24 项 100% 校准门槛）及 `ios_simulator.py`（流式构建日志 + 限核禁索引 + 断言/崩溃检测 + `ios-cleanup` 临时文件安全巡检清理）。
