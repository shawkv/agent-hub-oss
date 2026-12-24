---
name: bugfix-pipeline
description: 工单 Bug 处理全流程（通版）。用户提供 TAPD 工单链接/ID 或口头 bug 描述时使用。执行引擎是 LangGraph 图 bugfix-agent（engines/bugfix-agent/）：P0-P9 流程由状态机强制执行，3 个人工闸门以 interrupt 挂起、resume 恢复，断点续跑用 SqliteSaver，判定全部是代码（gate-check.sh v0.3）。本 skill 定义入口用法、闸门语义与纪律真源；排查/定级/评分纪律以 bugfix-gate V6 为准。
---

# 工单 Bug 处理全流程（bugfix-pipeline → bugfix-agent 执行）

职责：像真实工程师一样处理工单——先搞清楚问题，再修，修完用证据说话。流程纪律不再靠模型自觉：**P0-P9 已图化为引擎强制的状态机**，本 skill 只做两件事：告诉你怎么驱动它，以及它替你强制了什么。

最高原则（与 bugfix-gate V6 一致，图节点同样强制）：

> 没有证据不得宣称根因已确认；没有验证不得宣称 Bug 已修复；构建通过只代表可编译；模拟器验证不了的一律如实降级，禁止抬分。

## 怎么启动（AI 会话拿到工单后的第一动作）

```bash
cd <WORKSPACE>/AI-KB/05_Workflows/bugfix-agent
.venv/bin/python -m src.pipeline.run --ticket <TAPD_ID> [--ws <workspace>]
```

- 图在人工闸门挂起（退出码 30）：把 interrupt 的 question/expect 原样转述给用户，拿到答复后：
  ```bash
  .venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<按 expect 形状的 JSON>'
  ```
- 重复直到退出码 0（完成）或 1（失败）。`--list` 可列出可恢复的 run。
- 账本自动落 `private/reports/pipeline-runs/<run_id>/stages.md`（没有记录=没有发生）；
  gate-check 输入/输出存同目录 `gate-input.json`。
- 环境要求：Android 验证子图需 `ANDROID_SERIAL` 指定设备；GLM 分析节点读 `GLM_API_KEY`（缺省自动降级为 interrupt 向会话索要，不阻塞）。
- 回放验收：`--replay replays/1081242.json`（不碰网络/git，判定链路真实执行）。

## 三个人工闸门（图上 interrupt，不可跳过）

| 闸门 | 图位置 | 等待内容 | answer 形状 |
|---|---|---|---|
| ① | P3 后（B 类） | B 类修复方向确认 | `{"approved": true, "note": "方向说明"}` |
| ② | P8 前 | commit+push+MR+合 test+Jenkins 一键授权 | `{"approved": true, "ops": ["commit","push","mr","merge_test","jenkins"]}` |
| ③ | P9 | TAPD 回填确认 | `{"confirmed": true, "comment": "回填文案"}` |

闸门②是**唯一写操作挂起点**：未批准时 execute 节点在图上不可达。批准不扩大 Git 写权限（不做闸门外的任何写操作）。

## 图替你强制了什么（节点↔阶段）

- **P0 intake**：项目识别优先级=用户指定>平台字段+标题>停下问（禁止猜）；repo 路径+remote 隔离，分支名不作判据；`confirmed=false` 禁止自动使用。
- **P1 triage**：线上单分支命名 `android-bugfix-<短ID>/...`，创建后立即正则校验（不合规直接 ABORT；gate-check 条件10 双保险）。无法确认是否上线禁止猜。
- **P2 investigate**：根因四态；GLM 只产出结构化分析（四态+证据+缺口），**路由与放行永不交给模型**；GLM 不可用降级 interrupt。
- **P3 classify**：A/B 定级（V6 3.5），B 类→闸门①。
- **P4 fixaudit**：Diff 审计块（计划 vs 实际 vs 计划外 vs 行为守恒）必填，UI 还原直接用生产切图（lesson 2026-08-17）。
- **P5 verify**：verifier 子图（journey 驱动，截图+OCR 断言）；修复前先复现；模拟器验证不了→PARTIALLY_VERIFIED 封顶 94；**租户红线**（未明确指示禁止碰线上客户租户）；journey 强制沉淀场景库（参数化解耦环境/账号/坐标，命名 `<场景>-<短ID>.json`，只增不减）。**无 journey 时走人工申报通道**（interrupt 如实申报真机验证证据：方式/账号/截图路径——真机人工验证是 V6 最强证据，不因没跑 journey 而封顶；虚报由 10% 抽样审计兜底）。
- **P6 score+gatecheck**：五维评分+V6 封顶（图内代码再封一次）；gate-check.sh v0.3 真实执行（11 条件：新增条件10 分支命名、条件11 lesson 闭环）。≥95 且 VERIFIED 才可称"具备提测条件"；NO-GO→补证重跑，连续 2 次转人工。
- **P7 review**：`android-code-review` 8 焦点区自审+对抗复审，0 BLOCKER 才放行（结论进 gate-input 条件5）。
- **P8 execute**：commit（含 TAPD ID，不含评分）→ push → 高质量 MR（`gitlab_mr_automation.py open-mr`）→ 合 test（冲突即停，**严禁反向合回**；保双方功能手动解后重推）→ Jenkins TEST 打包。Jenkins 细节（2026-09-25 折叠屏双单实测）：main-app 的 `SaaS-Android-TEST` 是参数化 job，`jenkins-api.sh build` **不带参不可用**，须 curl `buildWithParameters`；**版本号不自增、跟随最新 tag**（`git tag --list 'v*-android' --sort=-v:refname | head -1` → 如 v5.0.1136-android → versionCode=1136 / versionName=5.0.1136，用户 2026-09-25 明确）；触发前拉 lastBuild consoleText 核验 repo/branch/渠道三要素（lesson 2026-08-27）；该 job 同时编 Android（test-android）+ Flutter（test）双仓，一次触发覆盖双仓修复。

## 梁山聚义（人设层，读个乐）

控制台/账本的好汉名号对应：吴用=根因定位、七员猛将阶梯换将修复（TIER4→鲁智深→林冲→武松，战败擂鼓换强将，武松败则宋江升帐转人工）、安道全=自愈、戴宗=验证、蒋敬=评分、裴宣=gate-check、杨志=交付押送、萧让=提测回填。NO-GO 补证 answer 额外支持：`enforce_high_risk=false` + `high_risk_reason`（高风险正则命中时的人工放行杆，理由入账本）。
- **P9 lesson+submit**：返工/意外→lesson 必须存在且「规则化+落规则」完成才放行（V6§9：未落规则不视为会话结束，gate-check 条件11 机器判定）；提测信息按 `templates/test-submission-info-template.md`；闸门③后 TAPD 回填；度量追加 `private/reports/ai-performance-log.md`。提测后置动作（2026-09-25 折叠屏双单全链路实测已自动化）：字段写入（先拉 custom_fields_settings 按 type 填，值取同类单基线）→ 9 段式提测评论（样式抄最近同类单，**禁 AI 腔**：不写「对齐 XX/评分/VERIFIED」——用户 2026-09-25 明确禁令）→ 流转 `acknowledged` + `current_owner`（reporter∈测试名单转本人）→ 回读校验 → **截图贴单走 GitLab uploads 借道**（PNG→`POST /projects/334/uploads`→评论内嵌 `<img src>`+`<a href>`；TAPD attachments API 403、网页 WAF 拦自动化浏览器，两路已死勿试；详见 `private/lessons/bug-records/2026-09-25-managerapp-cn-foldable-1083233-1083232-success-exemplar.md` §3.3）。

## 必备真源（执行前加载）

1. `standards/project-profiles.json` — 项目档案库
2. `~/.agents/skills/bugfix-gate/SKILL.md` — V6 流程正文（纪律以它为准）
3. 项目 profile 指向的 `private/projects/<project>/ai-entry.md`
4. `engines/bugfix-agent/README.md` — 图结构/回放验收/提速记录/多 agent 路线图

## 兜底：图不可用时（无 venv/无设备）

按本 skill 上述阶段语义人工走流程，P6 手动装配 gate-input.json 跑 `~/.codex/bin/agent-bridge/gate-check.sh`，闸门仍一个不少。

## 明确不做

- 不跳过 V6 任何门禁；不全自动写操作（3 闸门之外不放宽）
- iOS/前端/后端设备级自动验证（能力=false 走人工兜底+评分封顶 94）
- 不在 prod 环境/线上客户租户操作数据
