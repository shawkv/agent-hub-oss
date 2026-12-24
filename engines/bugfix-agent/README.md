# bugfix-agent — Bug 修复门禁的 LangGraph 图化执行器

> 前身：bugfix-pipeline skill（散文编排，靠模型自觉）+ pipeline-scripts（确定性工具）。
> 本项目把 P0-P9 流程升级为 **引擎强制的状态机**：路由全部是代码，LLM 只进分析节点，
> 判定用代码（gate-check.sh），3 个人工闸门用 interrupt，断点续跑用 SqliteSaver。
> 对齐 `docs/ai-automation-pipeline.md`（4.2 修复 Agent / 4.4 门禁汇总器 / 4.7 证据账本）。
> 当前版本 v0.1 = TL0（全部写操作仍需人工闸门授权）。

## 目录

```text
bugfix-agent/
├── src/
│   ├── state.py / graph.py / nodes.py / adb_actions.py / run.py   ← 验证子图（M1，已验收）
│   ├── agentest_client.py / agentest_actions.py   ← agentest 后端（MCP stdio 客户端 + 动作契约）
│   ├── e2e_actions.py               ← e2e 后端（整条旅程执行器：subprocess + report.json 口径）
│   ├── _reference/                  ← 手写练习参考实现（demo 用）
│   └── pipeline/                    ← P0-P9 主图（v0.1）
│       ├── state.py                 PipelineState（状态契约）
│       ├── tools.py                 有界工具层（tapd/gate-check/账本/lesson 校验）
│       ├── llm.py                   GLM 分析节点（OpenAI 兼容，只分析不路由）
│       ├── nodes.py                 P0-P9 节点 + 3 闸门 interrupt
│       ├── graph.py                 主图（条件边全部是代码）
│       └── run.py                   CLI（--ticket/--replay/--resume/--list）
├── replays/1081242.json             回放验收 fixture（2026-08-19 真实工单既录事实）
├── LEARNING.md                      LangGraph 学习大纲（demo 手写练习用）
└── README.md                        本文件
```

## 快速开始

```bash
cd 05_Workflows/bugfix-agent
.venv/bin/python -m src.pipeline.run --replay replays/1081242.json   # 回放验收（已通过）
.venv/bin/python -m src.pipeline.run --ticket <TAPD_ID>              # live 运行
.venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<json>'  # 闸门恢复
.venv/bin/python -m src.pipeline.run --list                          # 可恢复的 run
# 验证子图单独跑：
ANDROID_SERIAL=emulator-5554 .venv/bin/python -m src.run ../pipeline-scripts/journeys/smoke-login.json
```

退出码：`0` 完成 / `30` 等待人工闸门 / `1` 失败。checkpoint 在 `~/.agents/bugfix-agent/checkpoints.sqlite`（thread_id=run_id，跨进程可恢复）。

## 运行前环境准备（凭据提取易踩坑，2026-09-24 实锤）

GLM 分析节点与 TAPD/GitLab 桥接都依赖从 shell profile 提取凭据。**`cut -d= -f2-` 会把行尾注释一起当值**，轻则鉴权失败，重则抛编码类异常并被误读为“服务不可用”：

```bash
# ❌ 错：~/.zshrc 行尾带中文注释时，提取结果长度 108、含 12 个非 ASCII 字符
#        → GLM 调用抛 UnicodeEncodeError: 'ascii' codec can't encode characters
V=$(grep '^export GLM_API_KEY=' ~/.zshrc | tail -1 | cut -d= -f2- | tr -d '"')

# ✅ 对：按引号对精确取值，再剥离注释兜底
V=$(grep '^export GLM_API_KEY=' ~/.zshrc | tail -1 \
    | sed -E 's/.*="([^"]*)".*/\1/' | sed -E 's/[[:space:]]*#.*$//')
```

**30 秒自检**：`echo ${#V}` 与 key 真实长度不符，或检出非 ASCII 字符，即命中本坑。
详见 `private/lessons/2026-09-24-env-var-extraction-carries-inline-comment-breaking-glm.md`。

## 架构图

### 系统总览（四层 + 数据流）

![bugfix-agent 系统总览（四层 + 数据流）](./docs/bugfix_agent_architecture.svg)

### 执行流简图

```
START
  │
  ▼
P0 intake ──► P1 triage ──► P2 investigate ──► P3 classify
(拉单/识别)   (建分支+前缀校验) (GLM根因四态)      (A/B定级)
                                                │
                            ┌───────────────────┤
                          A│类                B│类
                            │                   ▼
                            │         ⏸ 闸门① interrupt（方向确认）
                            │           │approved
                            ▼           ▼
P4 fixaudit(Diff审计) ◄─────┴───────────┘
  │
  ▼
P5 verify（verifier子图：journey→adb→截图→OCR断言）
  │
  ▼
P6 score（五维+封顶） ──► P9 lesson校验 ──未闭环──► BLOCKED ⛔
  │                        │通过
  ▼                        ▼
gate-check.sh v0.3（11条件，代码判定）──NO-GO──► ⏸nogotry ─retry─► 回P4
  │GO                                  └abort─► BLOCKED
  ▼
⏸ 闸门② interrupt（写操作一键授权）──未授权──► BLOCKED
  │approved
  ▼
P8 execute（commit→push→MR→合test→Jenkins）
  │
  ▼
⏸ 闸门③ interrupt（TAPD回填确认）──未确认──► BLOCKED
  │confirmed
  ▼
P9 submit ──► finalize（账本+性能日志收口）──► END ✅

任何 interrupt 挂起后：进程可退出，--resume <run_id> --answer '<json>' 从 checkpoint 续跑
```

三闸门语义（与 skill/设计文档一字不差）：① B 类修复方向确认；② commit+push+MR+合test+Jenkins 一键授权（**唯一写操作挂起点**，未批准时 execute 不可达）；③ TAPD 回填确认。

## 回放验收（2026-08-20，全部通过）

- 1081242 既录事实回放：三闸门按序挂起，每次 resume 均为**新进程**（SqliteSaver 跨进程恢复成立）
- gate-check v0.3 真实执行：11 条件全 PASS → GO；lesson 闭环（条件11）真实校验文件
- NO-GO 路线单独验证：CI 字段缺失 → 条件6 FAIL → nogotry 挂起 → abort → BLOCKED，账本完整
- 验证子图：smoke-login 31 步 PASS，与脚本版结果逐字一致（M1 验收）

## 验证提速（2026-08-20 实测）

| 项 | 前 | 后 | 说明 |
|---|---|---|---|
| OCR 单次 | 2.76s | **1.39s** | ocr.swift 预编译二进制缓存（源更新自动重编，失败回退 swift） |
| UI dump | 2 次 adb 往返 | **1 次** | `exec-out uiautomator dump /dev/tty`，拿不到再回退两步 |
| 盲等 wait | 固定秒数 | **就绪即走** | 新 action `wait_text`/`wait_gone`（轮询 1s，上限 max） |
| 每步耗时 | 不可见 | **报告行尾（x.xs）** | 慢步骤一眼定位 |

31 步 smoke-login 全程 ~122s（含冷启动）。**journey 编写守则：固定 `wait` 只用于无 UI 可判的场景，能等文字出现/消失的一律用 `wait_text`/`wait_gone`**（脚本版与图版均已支持）。剩余大头是 tap_text 滚动搜索（最坏 35s），journey 里应先 `wait_text` 目标可见再点击。

图版与脚本版同改同测（A/B 双跑结果一致），动作原语真源将逐步收敛到 `src/adb_actions.py`。

### Journey 编写守则补充（lesson 2026-09-05，TAPD 1082501）

- **自绘控件禁用 tap_text**：底部 tab 栏、详情页圆形按钮栏等自绘 View 无 a11y text/desc 节点（bounds 面积=0），`tap_text` 精确匹配结构性必败，heal 的 dismiss 恢复救不了——用 `{"action":"tap","x":..,"y":..}` 固定坐标（从截图实量像素并注明分辨率），点击前 `wait` 足够长（依赖接口渲染的控件 ≥12s）。
- **tap_text 前先 dump 核对**：`_find_text_hit` 是精确等值匹配（非子串）且要求 bounds 面积>0；文案不一致（如 `ExampleApp` vs `ExampleAppprod2`）不是弹窗遮挡，先 `uiautomator dump` 核对精确文案。
- **断言双保险防假阳性**：先断「目标页独有锚点文案」（如battery-swap页 `开电池仓`，详情页没有）证明已离开来源页，再断业务值——目标值在多个页面出现时单断言会误判 PASS。
- **force-stop 后 launch 不可靠**：monkey 拉起偶发静默失败（前台停在原页面），journey 全部落空。前置显式 `am start <launcher activity>` 冷启动 + dump 确认落点页后再跑 journey。
- **有 UI 文案抓手的链路排查直接 grep**：明确按钮/输入框文案（如「开电池仓」）直接 grep 仓库秒级定位调用链，不要先派长时 explore 代理（1082501 实测 explore 30 分钟超时零产出，grep 10 秒定位）。

### 交付细节守则（lesson 2026-09-05，TAPD 1082501）

- **TAPD 链接禁手拼**：MR 描述/commit/评论里的 TAPD 链接必须从用户提供的工单页 URL 原样复制（如 `https://tickets.example.com/tapd_fe/10000000/bug/detail/<id>`）；不同租户/新版界面格式不一致，模板拼接会产出打不开的旧格式链接（1082501 实测 `bugtrace/bugs/view` 格式被用户打回）。
- **单据评论并入 P8 批次**：「复现步骤/根因评论到 TAPD 单」是交付物的一部分，与 MR 同批完成，不得留到闸门③之后靠用户提醒补发。

## 设备后端（Android + iOS，2026-08-20）

journey 增加 `"platform"` 字段选择后端，两后端实现同一动作契约（12 种动作 + 恢复原语）：

| 后端 | 实现 | 验证状态 |
|---|---|---|
| `android`（默认） | adb + uiautomator + Vision OCR（原 adb_actions） | smoke 31 步 PASS |
| `ios` | simctl（boot/launch/openurl/截图）+ Vision OCR（断言/条件等待）+ Maestro 单步流（tap/输入/滑动） | **全链路实测通过**（2026-08-20：Safari 冒烟 tap "Learn more" → 跳转 IANA 页 → OCR 断言命中） |
| `agentest`（android 模拟器/授权真机） | agentest MCP（helper 读树 ~80ms + a11y 断言，OCR 兜底；logcat/meta 证据） | 契约/选择矩阵 41 项单测 + 真实握手冒烟通过（2026-09-05）；模拟器 E2E 见下节 |
| `e2e`（android 模拟器/真机） | e2e（tester-army）整条旅程执行器：agent 探索 → 录制 → 零模型回放；原生页确定性断言 / Flutter 页视觉断言 | 17 项单测 + verify_node 真实设备验收 PASS（2026-11-10，见下节） |
| `e2e-pool`（android） | 回归资产池批量回放：按落点文件或资产 ID 选择资产池内旅程 | 33 项单测 + 真实设备池回放验收（2026-11-10，见下节） |

### e2e 后端（2026-11-10，P1 接入）

- **定位**：e2e 的原子单位是"一条完整 `.e2e.ts` 测试文件"，不是单步动作，因此**不进 verifier 步进子图**，由 `verify_node` 按 `journey.backend == "e2e"` 直接分派；判定仍是代码（退出码 + `report.json` 的 `run.status`），不交给模型。
- **journey 形态**：`{"backend": "e2e", "script": "tests-internal/agent-mine.e2e.ts", "config": "e2e.glm.config.ts", "timeout_s": 600}`；`script` 必填、相对工程目录；`config` 缺省读 `E2E_CONFIG` 或 `e2e.config.ts`。
- **环境变量**：`E2E_PROJECT_DIR`（工程目录，默认 `agent-hub/pipeline/e2e-assets/runner`）、`E2E_CONFIG`、`E2E_TIMEOUT_S`（默认 1800）、`E2E_DISABLE=1` 全局关闭；模型密钥由 e2e 工程配置从环境读取（不落仓库、不进日志）。
- **结果口径**：`verdict=PASS/FAIL` + `asserts/fails`（统计 `assertion` 与 `agent` 步），与 verifier 子图兼容；**M4 回填 gate 条件 6、P6 封顶逻辑零改动**。
- **证据**：`out_dir/e2e-<时间戳>/` 落 `report.json`、`summary.json`、`stdout-tail.txt`（及非空 `stderr-tail.txt`）；账本新增 `- 验证后端: e2e`、`- 证据:` 行。
- **失败纪律**：超时 / 工程目录缺失 / 后端不可用 / 退出码非 0 均显性失败（`UNVERIFIED` + 错误入账本），不静默跳过。
- **验收实录**（2026-11-10，emulator-5554 / hub-test 已登录快照）：`verify_node` 直调 e2e journey，`VERIFIED / PASS / 断言 4 / 失败 0 / 30.7s`，回放命中（act 0 模型调用），证据目录与账本齐全。
- **测试**：`tests/test_e2e_backend.py` 17 项 + `tests/test_e2e_assets.py` 33 项（无设备/无网络依赖）；全套 149 项零回归。
- **已知边界**：Flutter 页语义树当前不暴露给无障碍快照——确定性 locator 不可用，Flutter 验证走 `agent.assert` 视觉判定（单次约 1.4k tokens）；原生页优先确定性 `expect`（零模型）。

### e2e 资产池（2026-11-10，P2 接入）

- **资产目录**：`agent-hub/pipeline/e2e-assets/`（`ledger.json` + `runner/tests/*.e2e.ts`），资产不进业务仓库；用法与新增流程见该目录 README。
- **e2e 优先（2026-11-17）**：`verify_node` 在没有显式 journey 时，先按 `diff_audit.files` 在资产池里 `select()`；命中资产就自动以 `e2e-pool` 回放（账本标注「来源: 无显式 journey，按改动文件自动选资产」）。选不到资产 / 资产池异常 / `E2E_DISABLE=1` 时返回 None，回落原有的 adb journey 或人工申报通道——优先 e2e 不会让没建资产的单子卡死。
- **journey 形态**：`{"backend": "e2e-pool", "files": ["<落点文件>", ...]}`；按 `touchpoints` glob（完整路径或 basename）选择 active 资产批量回放。按资产 ID 定向复跑走 CLI/库调用（`--ids`、`replay(ids=[...])`），不由 journey 形态承载。
- **口径**：全部 PASS → `PASS`；任一 FAIL/异常 → `FAIL`；无匹配 → `EMPTY`（无证据，不当作通过）。结果与 `journey_result` 兼容，M4/gate 条件 6/12 原样消费。
- **账本统计**：每次回放自动累加 `runs/passes/failures/last_run/last_verdict`；失活（`stale`/`archived`）由人审决定，脚本不自动改状态。
- **命令**：`cd engines/bugfix-agent && .venv/bin/python -m src.e2e_assets --files <路径> --out <证据目录> [--dry-run]`；按 ID 用 `--ids mine-tab,home-launch`（`--files`/`--ids` 至少给一个，缺失直接报错）。story 侧 S5/S7 自查经 `engines/story-agent/src/story/e2e_verify.py` 子进程调这条 CLI。
- **条件 6 回填**：M4 自动回填时 `regression_source` 标注来源（`e2e-pool PASS（N 条资产 / 断言 X / 失败 Y；证据目录）` / `e2e PASS（…）` / `verifier PASS（…）`）；已有回归证据不覆盖，FAIL 不回填。
- **纪律**：池 PASS 不提升 VERIFIED、不解除封顶；它只是条件 6/12 的证据来源之一。

### AgenTest 后端（2026-09-05）

- **前置**：`npm install -g agentest`（Node ≥18，已装 `/opt/homebrew/bin/agentest`）；默认仅 Android 模拟器（`ANDROID_SERIAL=emulator-*`）；真机默认拒绝，需用户明确授权后由会话设置 `AGENTEST_ALLOW_REALDEVICE=1`（授权前必须告知：首次 connect 会自动安装 2 个 helper APK——helper + instrumentation test，以 shell UID 运行）
- **选择规则**（判定是代码）：journey `backend` 字段显式声明（`agentest`/`adb`）优先；未声明时「模拟器 + CLI 可用」或「真机 + 授权位」自动升级，否则 adb（向后兼容）；`AGENTEST_DISABLE=1` 全局关闭；`AGENTEST_ALLOW_REALDEVICE` 仅认字面 `1`
- **真机授权**：未授权时 `backend=agentest` 遇真机显式 raise（文案含授权方法）；已授权放行并在 `agentest-meta.json` 留痕 `device_serial` + `realdevice_authorized`。线上客户租户真机仍受租户红线约束，授权不豁免
- **快路径**：树读取走 `agentest_get_ui_tree`（helper 内进程 ~80ms，对比 uiautomator dump ~1.5s）；assert 双通道（a11y 树命中即过 → Vision OCR 兜底，截图证据两路都落盘）；坐标点击/输入/滑动仍走 adb（钉死 ANDROID_SERIAL）
- **新证据**：finalize 钩子自动落 `agentest-logcat.txt` + `agentest-meta.json`（框架/后端/设备信息）进 out_dir；报告新增 `验证后端:` / `后端证据:` 行，账本新增 `- 验证后端:` 行
- **测试**：`tests/test_agentest_backend.py` 41 项（含真机授权矩阵，无设备/无服务依赖）；`agentest_client` 对真实 server 的 initialize + tools/list 握手冒烟通过
- **E2E 实录**（2026-09-05，emulator-5554 / Android 13）：`com.android.settings` journey 8 步（launch→allow_permissions→wait_text→tap_text→wait_text→assert_ocr→screenshot→back）经 `build_graph().invoke` 全链路 PASS——自动升级 agentest、helper 安装、树快路径 tap(424,901)、a11y 断言命中、logcat/meta 证据落盘、report.md「验证后端: agentest」。已知留痕：agentest server 内部 monkey 拉起偶发非零退出码（App 实际已拉起），error 如实进 meta 不阻塞

**设备钉死机制**（lesson 2026-08-20）：Maestro 经 `scripts/maestro-ios.sh` 启动器调用——等号形式 `-p=ios --udid=`（picocli 空格形式会被静默忽略导致跑错设备），udid 只从 `journey.udid` 经 `set_target()` UUID 白名单校验进入，未设置时交互动作显式失败（宁停不猜）。多设备环境（测试机+模拟器同时在线）下保证验证跑在目标设备上。

iOS journey 字段：`platform: "ios"`、`bundle_id: <CFBundleIdentifier>`、可选 `udid`（默认 booted，或 `IOS_UDID` 环境变量）。iOS 无系统 back 键，`back` 步骤按 no-op 处理，journey 应显式 tap 页面返回文案。

**⚠️ 适用边界（lesson 2026-08-18）**：Pods 配 `EXCLUDED_ARCHS[iphonesimulator]=arm64` 且框架无模拟器切片的项目（如 share-app iOS）模拟器构建必败——此类项目 iOS 验证仍走 Jenkins TEST 包 + 已注册真机；模拟器后端适用于**可出模拟器构建**的 App。

## 梁山聚义厅（好汉人设层）

执行过程控制台与账本实时显示「谁在干嘛」，修复猛将按**武力阶梯**（用户钦定排名）点将。

### 点将机制

```
开局点将：TIER4 随机（关胜/秦明/呼延灼/董平）——简单 bug 不劳猛将
     ↓ 战败（NO-GO 补证重跑）
  📿 鲁智深（第3档） ↓ 再败  ⚔️ 林冲（第2档） ↓ 再败  🐯 武松（第1档·榜首）
     ↓ 武松亦败
  🚩 宋江升帐点兵，转人工定夺（BLOCKED）
```

本单点过将后续节点自动续用该将名号；每次换将控制台实时擂鼓 + 账本留痕。

### 席位表（11 位好汉 + 燕青预留）

| 席位 | 好汉 | 执掌节点 | 技能 | 出场时机 |
|---|---|---|---|---|
| 总寨主 | 🚩 及时雨·宋江 | 主图调度 + 三闸门 | 聚义令 | 开台点卯、立旗定规、闸门问询、武松败后升帐 |
| 军师 | 🧠 智多星·吴用 | P2 根因 + P3 定级 | 羽扇定策 | 推演根因四态、定 A/B 级 |
| 修复先锋 | 🗡️🔥🐎⚡ TIER4（关胜/秦明/呼延灼/董平）开局随机 | P4 修复 | 青龙偃月·一刀流 / 狼牙霹雳·破阵 / 连环马·双鞭定 / 风流双枪·快攻 | 一刀直取要害 / 专攻硬骨头 / 修一处守全局 / 速战速决 |
| | 📿 花和尚·鲁智深（阶梯第3档） | P4 修复 | 禅杖伏魔·倒拔垂杨 | 倒拔垂杨柳神力，糙活重活一杖扫平 |
| | ⚔️ 豹子头·林冲（阶梯第2档） | P4 修复 | 林家枪法·精准刺 | 八十万禁军教头，单点精准 |
| | 🐯 行者·武松（阶梯第1档·压轴） | P4 修复 | 景阳冈·打虎拳 | 赤手打虎胆气，专治凶猛顽疾，三拳了断 |
| 随军神医 | 🏥 神医·安道全 | M2 自愈诊断 | 妙手回春 | 旅程步骤失手时开恢复之方（白名单内） |
| 探马 | 🏃 神行太保·戴宗 | P5 设备验证 | 神行甲马 | 跑 journey 逐步骤截图取证（就绪即走提速同源） |
| 钱粮头领 | 🧮 神算子·蒋敬 | P6 评分 | 铁算盘 | 五维算分、封顶不贷 |
| 监军 | ⚖️ 铁面孔目·裴宣 | gate-check + NO-GO 处置 | 铁面验关 | 十一条关防逐一勘验，铁面无私 |
| 悟道军师 | 🌫️ 入云龙·公孙胜 | P9 lesson 勘验 | 悟道沉淀 | 勘验锦囊（lesson）是否落规则 |
| 押送头领 | 🛡️ 青面兽·杨志 | P8 写操作执行 | 押送生辰纲 | commit→push→MR→合test→Jenkins 一路护送 |
| 文书 | 🖌️ 圣手书生·萧让 | 闸门③ + TAPD 回填 | 圣手文书 | 提测文书研墨执笔 |
| （预留） | 🤺 浪子·燕青 | P7 Code Review | 相扑拆招 | 对抗式审查（v0.2 上场） |

### 实况展示（一张工单的时间线）

```
🚩 [及时雨·宋江] 「聚义令」升帐点卯：读单识途，锁定山寨（项目与仓库）
🚩 [及时雨·宋江] 「聚义令」立旗定规：分流线上/迭代，勘验分支名号
🧠 [智多星·吴用] 「羽扇定策」摇羽扇推演根因四态，证据不闭环不动兵
🧠 [智多星·吴用] 「羽扇定策」运筹帷幄，定 A/B 之级
🚩 [及时雨·宋江] 「聚义令」聚义堂前，恭候头领示下（B 类方向确认）
⏸ 人工闸门挂起（interrupt）
⚔️ [豹子头·林冲] 「林家枪法·精准刺」点将上阵！林冲正在披挂——
   使「林家枪法·精准刺」，八十万禁军教头出手，单点精准
🏃 [神行太保·戴宗] 步骤12 [tap_text] -> tap(417,1398) '登录'（1.8s）
🏃 [神行太保·戴宗] 步骤13 [assert_ocr] ✓ 包含: ['常用功能']（1.4s）
🏥 [神医·安道全] 「妙手回春」 ↻ 诊断[assert_ocr]: 弹窗遮挡/页面未就绪
   → 恢复=dismiss_wait（点了 0 个弹窗 + 等待 4s）
🏃 [神行太保·戴宗] 步骤13 [assert_ocr]⟲重试1 ✓ 包含: ['常用功能']（2.1s）
🧮 [神算子·蒋敬] 「铁算盘」拨响铁算盘：五维算分，封顶不贷
⚖️ [铁面孔目·裴宣] 「铁面验关」铁面回禀：关防未过，候补证重勘
🐎 [双鞭·呼延灼] 战败！擂鼓——换 📿 [花和尚·鲁智深] 出战，
   使「禅杖伏魔·倒拔垂杨」，倒拔垂杨柳的神力，糙活重活一杖扫平
📿 [花和尚·鲁智深] 续战（本单已点将）
🐯 [行者·武松] 亦战败——🚩 [及时雨·宋江] 升帐点兵，转人工定夺   ← 终局防线
🛡️ [青面兽·杨志] 「押送生辰纲」commit→push→MR→合test→Jenkins，一路护到山寨
🖌️ [圣手书生·萧让] 「圣手文书」研墨执笔：提测文书已成，候回填确认
🚩 [及时雨·宋江] 「聚义令」聚义终局，宣判收兵
```

（战败换将段为 2026-08-20 回放实测原文；武松终局防线为机制输出。）

### 名号出现在三个地方

1. **控制台**：实时逐行，会话里直接看到谁正在干嘛
2. **账本 `stages.md`**：每节开头留好汉名号——证据链自带角色签名，复核时能看出每段是谁执掌
3. **本 README**：席位表存档；**v0.2 多 agent 拆分时每位好汉即一个独立子 agent（人设即架构）**

人设真源：`src/pipeline/heroes.py`（纯数据表+点将/换将逻辑）。换台词、调排名、添好汉只改这一个文件。

## v0.2 路线图：多 Agent 拆分（架构已就绪）

当前每个阶段=主图节点+独立状态切片，拆分只需把节点组封装为子图（graph-as-node），verifier 已示范该模式。规划映射：

| Agent（用户规划） | 现有节点 | 拆分要点 |
|---|---|---|
| ① 读单+读文档 agent | intake / triage | TAPD 拉取、项目档案/ai-entry/复盘检索，产出 ticket+project 状态切片 |
| ② 定位+修复 agent | investigate / classify / fixaudit | GLM diagnose 已就位；闸门①嵌在它与验证之间；产出根因四态+diff审计 |
| ③ 自测+截图 agent | verify（verifier 子图） | 已是独立子图；M2 加 diagnose→retry 自愈 |
| ④ review+回归 agent | review（当前薄）/ journey 回归 | 对抗式审查（P7）+ 场景库 journey 跑老场景回归 |
| ⑤ 交付 agent | execute / submit | commit/MR/合test/Jenkins；闸门②③是它唯一写授权来源 |

主图退化为 **supervisor**：路由+状态聚合+闸门挂起，分析/执行全部下沉子 agent（LangGraph subgraph / Send API 并行）。拆分不改变三条铁律：路由是代码、判定是代码、写操作只在闸门②后可达。

![bugfix-agent v0.2 多 Agent 拆分路线图](./docs/bugfix_agent_v02_multi_agent.svg)

## Live 首单实录（2026-08-20，TAPD 1081400 那海智行）

第一张真实工单端到端跑完（会话独立驱动，无陪跑）：吴用节点把根因从 SUSPECTED 升级到 CONFIRMED（valid_day:0.5 小数天 → Gson 解 Int 抛异常 → 整个资产模型解析失败 → 白板），单文件单行修复 + 真机双场景验证。**图最终诚实 BLOCKED**——暴露三个真实缺口并当场修复：

1. **verify 人工申报通道**（v0.1.1）：无 journey 时不再武断 UNVERIFIED——interrupt 申报真机人工验证证据（方式/账号/截图路径），如实申报即按申报状态计，虚报由 10% 抽样审计兜底
2. **enforce_high_risk 人工放行杆**：数据模型类修复命中 `models/` 高风险正则时，NO-GO 补证 answer 可带 `enforce_high_risk=false + high_risk_reason`（仅闸门处可放行，理由入账本）
3. **gate-check jq 死代码修复**：条件 8 的 `.enforce_high_risk // true` 把 `false` 回退成 `true`（jq `//` 语义），「enforce=false 跳过」自 v0.2 起从未生效；改用 `!= false` 判定

lesson（Gson 小数→Int 陷阱 + OCR 误判）已按 TEMPLATE 标准化入库，条件 11 校验通过。

## 里程碑

- [x] M1 验证子图（2026-08-20 验收：31 步 PASS，与脚本版一致）
- [x] 主图 v0.1 + 三闸门 + checkpointer + 回放验收（本文档）
- [x] M2 验证自愈（2026-08-20：assert/tap 失败 → diagnose 恢复（规则引擎白名单 + GLM 可选建议）→ 重跑本步；每步最多 2 次重试，耗尽才计失败。确定性测试 `tests/test_m2_heal.py` 12/12；真单自然自愈表现随首张工单观察）
- [x] M4 证据直连（2026-08-20：verifier journey PASS 自动回填 gate-input `ci.regression_passed`，带 `regression_source` 可追溯，不虚填）
- [x] iOS 设备后端首版（2026-08-20：simctl+Vision OCR 链路实测通；Maestro 交互引擎接入，装完即用；`tests/test_ios_backend.py` 契约测试）
- [x] M3 多轮 interrupt 细化（2026-08-20：NO-GO 补证材料随 resume 白名单注入 State（diff_audit/ci/precommit/review/verify/score/lesson），只重跑受影响节点；回放验收 `replays/1081242-nogo-first.json` 全序列 DONE。附带修复账本同 stage 重写的邻居吞并 bug）
- [x] Live 首单试跑（2026-08-20：TAPD 1081400 端到端，图诚实 BLOCKED 驱动三修复——verify 申报通道/高风险放行杆/jq 死代码；见上文实录）
- [x] AgenTest 设备后端（2026-09-05：P5 验证第三后端，模拟器自动升级 + 真机授权开关（`AGENTEST_ALLOW_REALDEVICE=1`，须先告知 2 个 helper APK）+ logcat/meta 证据；单测 41/41，握手冒烟通过，模拟器 E2E 见「AgenTest 后端」节）
- [ ] M3 多轮 interrupt 交互细化（no-GO 补证材料直接入 state）
- [ ] v0.2 多 agent 拆分（上表）

## 故障处理

- **GLM 429/余额不足导致 exit 1**：`investigate_node` 的 `llm.available()` 只检查 `GLM_API_KEY` 存在性，不预检余额。处置：禁止原地重试，改用 `env -u GLM_API_KEY .venv/bin/python -m src.pipeline.run --resume <run_id> --answer ...` 走降级 interrupt（如 `root_cause_input`），全程可无 GLM 推进。详见 lesson：`private/lessons/20260827-bugfix-agent-glm429-unset-key-resume.md`。


## 故障处理补充（2026-08-27）
- 宿主仓 git 钩子可能向 stderr 输出非 UTF-8 字节导致 UnicodeDecodeError：tools.sh 已固定 utf-8+replace 解码；复现时用 python 直调 app.invoke 取 traceback。
- execute_node 曾漏执行 `git add -A`（key 匹配只认 commit/push）导致空索引提交 rc=1：已修为 add 随 commit 授权放行；老版本遇到时可手动补 stage 后 resume。
- tapd-api.sh comment 对超长文本可能 422：回填评论走 MCP tapd_create_comments 兜底。
- **tapd-api.sh 过滤参数必须 `--k=v` 形态**（2026-11-01 实测）：位置参数 `k=v` 进 POS 不进 URL 且无报错——`relations`/`stories` 均中招（返回未过滤全量列表，上游误判）。读"缺陷已关联需求"用 `bug-related-stories <bug_id>`（官方专用端点）；需求搜索按关键词并发查询（单次 TAPD 列表 20-110s）。

## 故障处理补充（2026-11-09，bug 1087119 lesson）
- **P1 branch 闸门兜底禁令**：`android_branch_workflow.sh` 等 bridge 脚本缺失时，手动建分支**禁止在用户主工作区 `git checkout -b`**（切走用户分支 + 隐式 upstream 指向 origin/master-android，裸 push 会直推主分支）。INSTEAD：①已中招先 `git branch --unset-upstream`；②`git worktree add host/worktrees/<目录> <分支>` 独立 worktree 建分支并核验 `@{u}` 为 no upstream；③主工作区立即 checkout 回用户原分支并核验脏改动原样保留；④开工/交付双向告知改动所在 worktree。详见 `private/lessons/2026-11-09-pipeline-p1-branch-fallback-worktree-isolation-1087119.md`。
- **worktree 冷构建前核对 flutter 插件清单**：共享 flutter 模块 `.flutter-plugins-dependencies` 可能引用 pub-cache 已删除的包版本（如 jni-1.0.3）致 settings.gradle 配置期失败。先核清单与 pub-cache 一致，不一致经用户授权 `flutter pub get`（镜像缺包时 `PUB_HOSTED_URL=https://pub.dev`）再构建；lock/插件清单均为 gitignore 生成文件，不进 MR。

## 调查纪律与 SLS logstore 速查（2026-09-15，bug 1083074 lesson）
- explore/librarian 委派纪律：目标文件/符号已知的调查直接 grep/read，禁止委派后台 agent；explore 仅用于开放式发现类任务（prompt 带候选文件名）；后台任务超 10 分钟无产出即放弃改直查，不等 30 分钟超时（lesson: private/lessons/20260915-explore-agent-timeout-and-sls-logstore-map-bug1083074.md）。
- ExampleApp/SaaS 业务后端日志查 project `saas-internal-all-log`（endpoint cn-shenzhen）：网关请求/响应全文→`q-ebike-access`；设备详情/指令→`q-ebike-device-paas`；开仓工单/Kafka→`q-ebike-device-consume`；业务方法 aspect→`q-ebike-management`；URL 维度→`ebike-operation-url`。SDK 0.9.47 用 `get_logs()`（禁 `get_total`），窗口 ≤25 分钟。
