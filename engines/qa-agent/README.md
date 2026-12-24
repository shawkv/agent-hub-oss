# qa-agent — QA-Master 测试智能体执行引擎

> 第四个姊妹引擎（与 `story-agent` / `bugfix-agent` / `release-agent` 并列），承接所有测试工作：`bugfix-gate` 验证（P5/P6）、`story-gate` 自查（S5/S7）、日常需求开发自测、冒烟用例、UI 多语言矩阵、钉钉回填与逃逸缺陷沉淀。
>
> 共享内核复用：`<AGENT_HUB_ROOT>/engines/core/`（`verify_contract.py` / `device_adapter.py` / `shadow_eval.py`）  
> 对应技能入口：`hub/skills/qa-master/SKILL.md`

---

## 架构图

![QA-Master Agent 分层架构图](./docs/qa_agent_architecture.svg)

---

## 核心纪律（红线）

1. **Mock 不改 UI 壳**：只允许网络层 / 回调层（`T1`）或 Debug `payload_b64`（`T2`）注入数据，截图必须为原页面真实渲染。
2. **Mock 代码与数据严禁提交到业务仓库**：验证完毕、commit 前必须全部撤回并做 Diff 复核；优先采用仓库外无侵入方式（`mitmproxy` / 外部脚本）。
3. **真人式逐步执行 + 全程觉知**：按用例前置/步骤/预期逐条执行，同步觉知 `logcat` Crash/ANR/ERROR、意外弹窗、相邻字段错位、返回栈异常、中文残留及重复/死循环请求。
4. **防假绿与三权分立**：断言冻结后禁改弱；复用 `engines/core/verify_contract.py`（新鲜度校验、零断言禁绿、成对复现）。
5. **诚实三态与范围剥离**：主动剥离 `NON_APP_CHAIN`（中控/DB/批量覆盖）与 `HUMAN_ONLY`（实体硬件），严禁拿 Mock 冒充全链路通过。
6. **UI 排版标准**：允许合理换行，硬拦截 **遮挡、重叠、溢出、截断**。
7. **钉钉回填事务安全**：快照 → 保留已有 K/L 列 → 清旧图再贴新图 → 刷新后 `canvas[1]` 回读校验。

---

## 目录结构

```text
engines/qa-agent/
├── docs/
│   └── qa_agent_architecture.svg   # 分层架构图（低饱和矢量 SVG）
├── src/
│   ├── __init__.py
│   ├── memory.py                   # qa_memory.db（SQLite FTS5 + LIKE，6 张表）
│   ├── hunters.py                  # O1–O6 静态盲区猎杀算子
│   ├── mock_triage.py              # 自动 Mock 分流器（T0/T1/T2/NON_APP/HUMAN）
│   ├── mitm_addon.py               # 仓库外零侵入 mitmproxy 变异插件（含熔断）
│   ├── evidence.py                 # SHA256 证据清单 + verify_contract 复用 + Mock 残留拦截
│   ├── dingtalk_sheet.py           # 钉钉回填事务守卫（保 K/L 列 / 防双图 / SHA 校验）
│   ├── dingtalk_exec.py            # 钉钉 Chrome 实操执行器（默认 --dry-run / --apply 回读）
│   ├── fix_loop.py                 # Phase 3 QA -> bugfix-agent 确定性闭环路由守卫
│   ├── bridge.py                   # Phase 3 跨引擎子进程桥接（bugfix-agent / story-agent）
│   ├── canary.py                   # 20 个历史真实缺陷 Canary 校准跑分器
│   ├── ios_simulator.py            # iOS 模拟器环境/构建/安装/启动/截图与 agent-device 自动化
│   └── cli.py                      # 统一 CLI（含 ios-* 子命令）
├── tests/
│   └── test_qa_agent.py            # 单元测试与正负对照校验
├── scripts/
│   └── ios-sim.sh                  # iOS 模拟器 CLI 包装脚本
├── docs/
│   └── ios_simulator.md            # iOS 模拟器搭建与自动化说明
└── README.md
```

---

## iOS 模拟器自动化

> 完整说明见 [`docs/ios_simulator.md`](./docs/ios_simulator.md)。

```bash
cd <AGENT_HUB_ROOT>
S=engines/qa-agent/scripts/ios-sim.sh
$S ios-env                       # Xcode/simctl/CocoaPods/Flutter/模拟器体检
$S ios-boot                      # boot XAMapTest
$S ios-build --mode workspace    # 构建 inspections.app（target 模式可绕过 runtime 不匹配）
$S ios-install && $S ios-launch  # 安装并启动
$S ios-screenshot --out data/ios-verify/shots/01-home.png
$S ios-act -- snapshot -i        # agent-device 语义化 UI 操作
$S ios-flow --steps flow.json    # 声明式多步 UI flow + 证据落盘
```

## 常用命令

```bash
cd <AGENT_HUB_ROOT>/engines/qa-agent

# 1. 初始化/幂等灌入种子记忆（默认 <AGENT_HUB_ROOT>/data/qa_memory.db）
python3 -m src.cli seed

# 2. 查看已启用盲区规则
python3 -m src.cli list-rules

# 3. 执行 O1–O6 静态盲区猎杀
python3 -m src.cli audit \
  --route /vehicle_info \
  --field simCardNumber \
  --android <android-src> \
  --ios <ios-model-src> \
  --flutter <flutter-lib> \
  --scan-file <target-page.dart> \
  --check-cjk \
  --cases <cases.xlsx>

# 4. 自动 Mock 分流并生成仓库外 mitmproxy 规则
python3 -m src.cli triage \
  --cases <cases.xlsx> \
  --endpoint /business/paas/device/detail \
  --field data.simCardNumber \
  --out-rules /tmp/mock_rules.json

# 5. 提交前拦截业务仓 Mock 残留（有残留返回退出码 1）
python3 -m src.cli check-clean-diff --repo <biz-repo> --base origin/master-overseas-android

# 6. 生成证据包 SHA256 清单
python3 -m src.cli manifest --dir <evidence-dir> --tapd 1294154 --sha <git-sha> --tier REAL_UI_DATA_MOCK

# 7. 校验钉钉表格回填事务计划（防覆盖 K/L 列、防双图并排、校验 SHA）
python3 -m src.cli sheet-plan --doc <node-id> --sheet 冒烟用例 --ops-json <ops.json> --manifest <evidence_manifest.json>

# 7b. 预览或实操执行钉钉回填（默认 dry-run，加 --apply 才真正写入 Chrome 并回读 canvas[1]）
python3 -m src.cli sheet-apply --plan-json <plan.json> --verify-png /tmp/verify.png

# 7c. Phase 3 缺陷闭环路由裁决（A类放行 / B类/超3文件/断言漂移/Mock残留/超3轮返回退出码 30）
python3 -m src.cli fix-loop --bug-id 1294154 --round 0 --bug-class A --files 1 --frozen-digest <sha> --current-digest <sha>

# 7d. 经门禁裁决后派发 bugfix-agent 子进程（默认 dry-run，加 --apply 真实调起）
python3 -m src.cli dispatch-fix --bug-id 1081242 --round 0 --bug-class A --files 1 --frozen-digest <sha> --current-digest <sha> --replay replays/1081242.json

# 7e. 调用 story-agent S5/S7 统一接缝（EMPTY/UNCOVERED 严禁判通过）
python3 -m src.cli story-verify --files <path> [--platform android|ios|flutter]

# 8. 运行 20 个历史真实缺陷 Canary 校准集（门槛 ≥90%）
python3 -m src.cli canary

# 9. 检索历史坑位 / 路由 / 规则 / 逃逸缺陷
python3 -m src.cli query "vehicle_info"

# 10. 记录真人逃逸 Bug（用于后续晋升 Canary / 规则）
python3 -m src.cli record-escape --tapd 1294154 --app sample-app-overseas \
  --symptom "..." --why "..."
```

---

## 演进路线

| 阶段 | 状态 | 内容 |
| --- | --- | --- |
| **Phase 0** | ✅ 已落地 | `qa_memory.db`（FTS5 + LIKE）+ O1–O6 静态盲区猎杀 CLI + `qa-master` 技能与全局自动路由 |
| **Phase 1** | ✅ 已落地 | 仓库外 `mock_triage` 自动分流器 + `mitm_addon.py` 零侵入拦截脚本 + `evidence_manifest.json` + `check-clean-diff` 洁净门禁 + `verify_contract` 复用 |
| **Phase 2** | ✅ 已落地 | `dingtalk_sheet.py` 事务回填守卫 + `dingtalk_exec.py` Chrome 实操执行器 + 20 个历史真实缺陷 Canary 校准集（门槛 ≥90%） |
| **Phase 3** | ✅ 已落地 | `fix_loop.py` 确定性闭环路由守卫 + `bridge.py` 跨引擎子进程桥接（直连 `bugfix-agent` 与 `story-agent` S5/S7 接缝，透传 `0/30/1` 退出码，零改兄弟引擎） |
| **Phase 4** | ⏳ 按需 | iOS WDA 实机驱动扩张，双端同一 `Test IR` 自动比对 |


## iOS 模拟器（已实测打通）

详细坑位与步骤见 `docs/ios_simulator.md`。核心流程：

```bash
cd <AGENT_HUB_ROOT>
python3 engines/qa-agent/scripts/prepare-ios-sim-sandbox.py   # 沙盒副本 + 设备专有框架转 simulator
HTTP_PROXY=http://127.0.0.1:7897 HTTPS_PROXY=http://127.0.0.1:7897 \
  engines/qa-agent/scripts/ios-sim.sh ios-build --mode workspace --worktree "$PWD/data/ios-verify/ios-build-copy"
engines/qa-agent/scripts/ios-sim.sh ios-install --app "$PWD/data/ios-verify/artifacts/saas.app"
engines/qa-agent/scripts/ios-sim.sh ios-prefs --pref AppLanguage=zh --pref 'AppleLanguages=array:zh-CN,zh-Hans'
engines/qa-agent/scripts/ios-sim.sh ios-launch
engines/qa-agent/scripts/ios-sim.sh ios-screenshot --out data/ios-verify/shots/home.png
```

海外通版必须构建 `saas` scheme/target（bundle `com.example.intl.inspections`，显示 EbikeOps）；
模拟器也必须 ad-hoc 签名（`CODE_SIGNING_ALLOWED=YES CODE_SIGN_IDENTITY=-`），否则 Keychain 崩溃。
