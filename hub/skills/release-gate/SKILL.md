---
name: release-gate
description: 用户端发版全流程门禁（V1：海外用户端 UB/Eco 周版本）。用户说「发版」「周版本」「UB/Eco 发版」「通版发版」时使用。执行引擎是 LangGraph 姊妹引擎 release-agent（engines/release-agent/）：R0-R7 由状态机强制执行（分诊→前置校验→版本顺延→构建四维验证→产物闸门→上传→复核→报告），3 个人工闸门以 interrupt 挂起（①发版总闸 ②上传放行 ③紧急放行杆），断点续跑用 SqliteSaver，发版动作由既有 release_ub_eco.py 经有界子进程执行（图化不重写）。
---

# 发版全流程（release-gate → release-agent 执行）

最高原则：**未授权不发版**——闸门①是总闸；Play 首传永远 inProgress 灰度（completed 不可逆终态）；UB/Eco 既有细节 17 项保留清单是 V1 硬性验收项（见 `docs/release-gate.md` §8）。

## 怎么启动

```bash
cd <AGENT_HUB_ROOT>/engines/release-agent
.venv/bin/python -m src.pipeline.run --app shareapp-intl --lines ub,eco --type weekly
# 闸门挂起（exit 30）后：
.venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'
# 回放验收（不触网/不执行真实脚本）：
.venv/bin/python -m src.pipeline.run --replay replays/release-ub-eco-demo.json
```

## 人工闸门（interrupt，不可跳过）

| 闸门 | 位置 | answer 形状 |
|---|---|---|
| ① 发版总闸 | R0 后 | `{"approved": true, "lines": ["ub","eco"], "note": "发版范围"}` |
| ② 上传放行 | R4 后（唯一不可逆挂起点） | `{"approved": true, "mode": "upload"|"dry-run", "notes": {"mn-MN": "...", "en-US": "..."}, "note": ""}` |
| ③ 紧急放行杆 | 新鲜度阻断时 | `{"approved": bool, "reason": "为何必须发"}`（理由入账本） |

## 引擎替你强制了什么

- **R1**：双仓 HEAD==origin、主分支白名单、MR 新鲜度 ≤7 天（阻断→闸门③）
- **R2**：先查 Play 线上最大 versionCode 再顺延（禁自证占用）；单分支单 commit；env gradle 双字段联动；MR 合主线
- **R3**：构建 + 四维校验（签名 / arm64 16K 对齐 / themeIcon 像素一致 / launcher 互异）；图标基线还原
- **R4**：产物 sha256 防串 + 清单落盘
- **R5**：上传守卫——闸门②必须已签发、双语 notes 齐备、首传禁 completed
- 执行体 = `hub/skills/shareapp-ub-eco-weekly-release/scripts/release_ub_eco.py`（有界子进程，图化不重写）

## 必备真源

1. `docs/release-gate.md` — 方案 SOT（R0-R7/闸门/保留清单 §8/扩展预留 §9）
2. `hub/rules/global-rules.md` — 发版安全三条 + 提交信息纪律
3. `standards/branch-matrix.team.json` — 客户线配置（confirmed = 物理开关）
4. `hub/skills/shareapp-ub-eco-weekly-release/SKILL.md` — 发版细节真源（与引擎同步维护，漂移=二犯）

## 已知限制（诚实标注）

- V1 脚本输出解析以退出码 + 标记为主，**首次真实周版本后需按实际输出校准解析器**
- live 模式客户线 confirmed 校验读真源 branch-matrix（字段命名映射首单校准）；校验失败=拒绝（fail-closed）
- 范围：当前仅海外用户端（UB/Eco + 通版）；滴滴/国内线/新应用走配置接入（方案 §9 插件点）
