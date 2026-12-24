# release-agent —— 用户端发版流水线引擎（第三条门禁，姊妹引擎）

> V1 范围：海外用户端 UB/Eco 周版本 · 方案 SOT：`../../docs/release-gate.md`
> 入口 skill：`hub/skills/release-gate/SKILL.md`

## 定位

把「查版本 → 顺延 → 构建验证 → 上传灰度 → 复核报告」变成引擎强制的状态机。
**设计原则：图化既有代码，不重写**——发版动作由既有 `hub/skills/shareapp-ub-eco-weekly-release/scripts/release_ub_eco.py`
经有界子进程按阶段执行（P0 前置校验 / P1-P2 版本 / P3 构建四维校验 / P4 上传复核），
引擎负责状态机、3 个人工闸门、守卫条件注册表（checks.py，对应方案 §8 的 17 项保留清单）、账本。

```
START → intake(R0+闸门①发版总闸) → precheck(R1←P0, 新鲜度阻断→闸门③)
      → version(R2←P1-P2) → build(R3←P3 四维校验) → artifact(R4 sha256 防串)
      → gate2【上传放行：双语 notes/production 语义/dry-run 语义】
      → upload(R5←P4, 首传灰度守卫) → verify(R6) → report(R7) → END
```

应用 × 客户线双维配置驱动：新应用 = 项目档案一份 profile；新客户线 = branch-matrix 一行 `confirmed=true`；零代码改动。

## 用法

```bash
.venv/bin/python -m src.pipeline.run --app shareapp-intl --lines ub,eco --type weekly
.venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'   # 退出码 30 后恢复
.venv/bin/python -m src.pipeline.run --replay replays/release-ub-eco-demo.json
.venv/bin/python tests/test_checks.py && .venv/bin/python tests/test_pipeline.py
```

退出码 0 完成 / 30 闸门挂起 / 1 失败。账本落 `private/reports/pipeline-runs/<run_id>/`；
checkpoint 独立分库 `~/.agents/release-agent/checkpoints.sqlite`。

## 验收记录

- 2026-10-12 离线回放：checks 15 断言 + 管线 10 断言全绿（闸门①②③、缺 notes 拦截、
  首传 completed 红线拦截、否决路径）；CLI 跨进程回放：闸门①→闸门②→DONE。
- 待办：首次真实周版本验收（解析器按实际输出校准）；通版 V1.1；滴滴/新应用配置接入。

## 红线（详见方案 §10）

未授权不发版 · Play 首传永远 inProgress 灰度 · 禁非主分支产物 · 图标防串 · 凭据零落日志
