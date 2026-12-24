# pipeline-scripts — 门禁汇总器

> 对应设计文档 `docs/ai-automation-pipeline.md` 4.4。
> 原则：**分析用模型，判定用代码**。放行决策绝不交给 LLM 判断。

## 文件

| 文件 | 说明 |
|---|---|
| `gate-check.sh` | 门禁汇总器主体：11 项放行条件确定性判定（v0.3） |
| `gate-input-example-GO.json` | 全绿样例（应输出 GO，退出码 0） |
| `gate-input-example-NOGO.json` | 多项不满足样例（应输出 NO-GO，退出码 1） |
| `gate-input-example-NOGO-branch.json` | 分支前缀不合规样例（条件10 FAIL，退出码 1） |
| `gate-input-example-NOGO-lesson.json` | 返工未沉淀 lesson 样例（条件11 FAIL，退出码 1） |
| `ticket-intake.sh` | 工单接入器 v0.2：拉 open/in_progress/resolved → batch.md + 每单骨架 JSON；默认空间 10000001，`--ws` 覆盖；每次运行独立时间戳批次目录（`private/reports/pipeline-runs/intake-<时间戳>/`） |
| `bridge/` | 桥接层脚本的**源码副本**（tapd/gitlab/jenkins-api.sh）。改动先改这里，人工审查后 `cp` 部署到 `~/.codex/bin/agent-bridge/`；tapd-api.sh 已含 `--ws` 参数 |
| `e2e-assets/` | e2e 回归资产池：`ledger.json`（资产登记/统计）+ `runner/tests/*.e2e.ts`（可回放旅程）；按落点文件批量回放，详见 `e2e-assets/README.md` |
| `e2e-selftest.sh` | 一条命令自测：自动起**无界面**模拟器 → 回放资产 → 收集截图 → 默认关机（`--keep` 保留） |

## 用法

```bash
gate-check.sh gate-input-example-GO.json     # echo $? → 0
gate-check.sh gate-input-example-NOGO.json   # echo $? → 1
```

## 一条命令自测（e2e-selftest.sh）

无界面模拟器 + 资产回放 + 截图收集，默认跑完关掉模拟器。

```bash
./pipeline/e2e-selftest.sh --ids map-toolbar-guide-1247682          # 按资产 ID
./pipeline/e2e-selftest.sh --files HomeMapControlView.kt             # 按落点文件自动选资产
./pipeline/e2e-selftest.sh --ids map-toolbar-guide-1247682 --keep    # 保留模拟器
```

- 复用已在线的 `emulator-<port>`，否则以 `-no-window` 后台启动并等 `sys.boot_completed=1`（默认 AVD `hub-test`、端口 `5556`，可用 `--avd/--port` 覆盖）。
- 启动后校验系统语言，非中文会警告——资产断言依赖中文文案，英文系统会导致断言失败。
- 截图落在 `e2e-assets/runner/.e2e/evidence/`，脚本结束会列出本次新增 PNG 的绝对路径。
- 退出码：0 = PASS；非 0 = FAIL / 无匹配资产（EMPTY 不当作通过）。

## e2e 回归资产池（e2e-assets/）

- `ledger.json`：资产登记与统计（`touchpoints` 落点 glob、runs/passes/failures/last_verdict）。
- `runner/tests/*.e2e.ts`：可回放旅程（原生页确定性断言 / Flutter 页视觉断言）。
- 回放：按落点文件或资产 ID 选择 active 资产批量执行，口径为**全部 PASS→PASS / 任一失败→FAIL / 无匹配→EMPTY（无证据，不当作通过）**。
- 命令：`cd engines/bugfix-agent && .venv/bin/python -m src.e2e_assets --files <路径> --out <证据目录> [--dry-run]`；按 ID 定向复跑用 `--ids mine-tab,home-launch`（`--files`/`--ids` 至少给一个）。
- 引擎侧：`verify_node` 的 journey 形态 `{"backend": "e2e-pool", "files": [...]}`；池 PASS 不提升 VERIFIED、不解除封顶。
- e2e 优先：无显式 journey 时按 `diff_audit.files` 自动 `select()` 资产，命中即以 e2e-pool 回放；无匹配/异常/`E2E_DISABLE=1` 回落 adb journey 或人工申报。
- 需求侧接缝：`engines/story-agent/src/story/e2e_verify.py`（S5/S7 落地时的执行入口，子进程调上面的 CLI）。
- 新增资产与红线见 `e2e-assets/README.md`。

## 输入契约（gate-input.json）

| 字段 | 类型 | 来源 |
|---|---|---|
| `run_id` | string | 账本 run-id（`YYYYMMDD-<工单短ID>`） |
| `ticket.id` / `ticket.title` | string | 工单接入器 |
| `root_cause` | string | 修复报告（V6 阶段2，四态之一） |
| `verify_status` | string | 修复报告（V6 五种验证状态之一） |
| `score` | number | 修复报告（V6 五维评分，含封顶后） |
| `diff_audit.passed` / `findings` | bool / array | Diff 审计报告 |
| `review.conclusion` | string | 审查 Agent（`PASS` / `PASS(疑虑)` / `BLOCK`） |
| `ci.build_green` / `ci.regression_passed` | bool | Jenkins 构建 + 回归结果 |
| `ci.regression_source` | string | 引擎 M4 回填来源标注（`verifier` / `e2e` / `e2e-pool` + 资产/断言数；e2e-pool 含证据目录）；仅作来源留痕，不参与条件判定 |
| `files_changed` | array | git diff 文件清单（相对仓库根） |
| `precommit.blockers` | number | `.agnes/workflows/pre-commit-check.sh` 输出 |
| `enforce_high_risk` | bool | P1–P2 固定 `true`；NO-GO 补证（bugfix-agent M3）可人工放行：answer 携带 `enforce_high_risk=false` + `high_risk_reason`（理由入账本；2026-08-20 修复 jq `//` 把 false 回退 true 的死代码，改 `!= false` 判定） |
| `trust_level` | string | 当前信任等级（TL0–TL4），只进输出文案 |
| `branch.name` / `branch.bug_type` | string | v0.3 新增。线上单（`bug_type=online`）分支必须匹配 `^android-bugfix-<短ID>/`；字段缺失或非线上单 SKIP |
| `lesson.required` / `lesson.passed` / `lesson.path` | bool / bool / string | v0.3 新增。返工/意外单（`required=true`）必须 `passed=true` 才放行；无返工 SKIP |

## 11 项放行条件（与设计文档 4.4 一致，v0.3）

1. `root_cause == ROOT_CAUSE_CONFIRMED`
2. `verify_status == VERIFIED`
3. `score >= 95`
4. `diff_audit.passed == true`
5. `review.conclusion ∈ {PASS, PASS(疑虑)}`
6. CI 构建绿 且 回归通过
7. 文件数 1–3（超出需人工确认）
8. 无文件命中高风险白名单（正则清单见脚本，与 `module-path-map.md` 对齐；`enforce_high_risk=false` 时 SKIP）
9. `precommit.blockers == 0`
10. 分支命名合规（线上单 `android-bugfix-<短ID>/` 前缀；堵 2026-08-19 `android-fix-` 返工）
11. lesson 沉淀闭环（返工/意外单必须完成规则化；V6 §9 代码化）

## 输出

- 逐项 PASS/FAIL/SKIP + 证据；`判定: GO / NO-GO`；退出码 0/1。
- GO 输出含"闸门引用"行——放行依据须引用 `private/reports/ai-performance-log.md` 度量数据。
- 输出必须写回 `private/reports/pipeline-runs/<run_id>/stages.md` 阶段 5。

## 部署与变更纪律

- 部署：`cp gate-check.sh ~/.codex/bin/agent-bridge/`（与 tapd-api.sh 同层，各客户端共用）。
- 变更：脚本修改一律人工审查后提交（自举原则，见设计文档风险矩阵）；改完跑全部样例自检（GO→0 / NOGO→1 / NOGO-branch→1 / NOGO-lesson→1 / 非法输入→2）。
