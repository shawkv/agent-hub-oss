# release-gate 技术方案 V1 —— 用户端发版全流程 Agent 化

> 版本：V1.2 草案（2026-10-12）· 状态：**方案评审中，未开工**
> 定位：第三条门禁流水线，与 bugfix-gate（修 Bug）、story-gate（做需求）并列的 **release-gate（发版）**
> **范围（用户确认）：当前只做海外用户端——通版 + UB/Eco 两条客户线的双仓（Android+Flutter）发版**；滴滴、国内线及其他新应用的发版后续以配置方式接入；merchant-app（ManagerApp）不在范围。
> 目标一句话：**把「查版本 → 顺延 → 构建验证 → 上传灰度 → 复核报告」从 SOP+人工盯梢变成引擎强制的状态机，人只在闸门签字。**

---

## 1. 为什么是它（优先级论证）

- **高频**：UB/Eco 周版本每周一次 + 通版多租户发版，是日常工程活动中「单次风险最高」的一类；
- **资产最全**：UB/Eco 周版本脚本（`release_ub_eco.py`）已实现约 80% 自动化（版本顺延/MR/构建/四维校验/Play 直传全有代码），Google Play 上传、多租户批量打包各有成熟 skill；
- **事故密集**：completed 不可逆误传、陈旧 AAB 上传、分支拉错、版本号被占用、通版/独立客户线图标串染——lessons 里发版类坑位密度最高，最需要机械防线。

## 2. 应用与客户线模型（核心设计：应用 × 客户线 双维配置驱动，一套状态机）

引擎按「**应用 → 客户线**」两级配置驱动（真源 `standards/project-profiles.json` + `branch-matrix.team.json`）：

- **应用维**：当前只接入海外用户端（ShareApp 海外）；后续新应用（滴滴、国内线等）= 在项目档案与分支矩阵各加一份配置，**不改引擎代码**；
- **客户线维**：同一应用下每条客户线（通版 / UB / Eco）有独立主分支/测试分支/上传轨道配置，`confirmed` 字段 = 该线发版的物理开关。

| 客户线（海外用户端） | 发版特征 | 期数 |
|---|---|---|
| **UB / Eco** | 周版本例行，双 client 各自独立主线，流程最成熟（ub-eco 脚本） | V1 |
| **通版** | 多租户主题切换打包，图标防串是重点 | V1.1 |

**引擎设计原则**：状态机只有一套；R1/R2/R3 的分支、构建入口、上传轨道全部从配置读取。新增客户线 = branch-matrix 加一行 `confirmed=true`；新增应用 = 项目档案加一份 profile——都不改引擎。`confirmed=false` 的线机械拒绝发版。

## 3. 输入分诊（R0 的第一件事）

| 档位 | 场景 | 流程差异 | 期数 |
|---|---|---|---|
| **A 周版本例行** | UB / Eco 周版本 | 完整走 R0-R7；Play 首传即灰度；流程最成熟（V1 首切） | V1 |
| **B 通版发版** | 通版多租户版本 | 同状态机，多租户循环构建 + 图标防串守卫加重 | V1.1 |
| **C 多租户批量** | 多 client 打包 + 蒲公英 + 可选 Play | 逐 client 循环 R2-R5；首租户失败即停批 | V1.1 |
| **D 热修复核** | 线上 Bug 紧急版本 | 复用 bugfix-gate P8 交付链，release-gate 只做 R5-R6 复核 | V2 |
| **E 新应用接入** | 滴滴 / 国内线 / 其他新应用 | 纯配置接入（profile + branch-matrix），状态机零改动 | 按需 |

分诊依据：项目档案 `build`/`gates` 字段 + 客户线配置 + 用户意图；**禁止从本地当前分支猜项目/客户线**（Case 2 纪律继承）。

## 3. 状态机：R0-R7 与守卫

| 阶段 | 名称 | 核心产物 | 进出守卫（缺产物 = 机械拒绝） |
|---|---|---|---|
| R0 | INTAKE 发版分诊 | 发版单（类型/项目/客户线/范围） | 分支矩阵 `confirmed=true`；项目档案存在；闸门①签发 |
| R1 | PRECHECK 前置校验 | 双仓 fetch 校验报告 | 双仓 HEAD==origin；主分支白名单命中；MR 新鲜度（≤7 天，超期阻断） |
| R2 | VERSION 版本管理 | 版本号顺延 commit + MR 已合 | **基数 = max(Play 线上最大, 本地)+1**（先查线上，禁自证占用）；单分支单 commit；env gradle 双字段联动 |
| R3 | BUILD 构建验证 | AAB/APK + 四维校验报告 | 签名有效；arm64 ELF 16K 对齐；themeIcon↔AAB 像素级一致；双包 launcher 互异 |
| R4 | ARTIFACT 产物闸门 | 产物清单 + sha256 | 产物版本号 == tag/预期；归档隔离旧包；闸门②签发 |
| R5 | UPLOAD 上传 | 上传回执 | **Play 首传必须 inProgress+灰度比例（completed 不可逆，绝不首传 completed）**；OSS 必须先 dry-run 人工核对；禁 feature/test/detached 分支产物 |
| R6 | VERIFY 上传复核 | tracks 终态报告 | track 终态与预期一致；双语 notes 非空且人审定；灰度比例正确 |
| R7 | REPORT 报告登记 | 三段式报告 + 度量行 | 产物 sha256 存档；账本完整；无返工则无需 lesson |

**闸门设计（人只签三次字）**：
- **闸门① 发版权限总闸**（R0 后）：发什么/发到哪/什么版本——单一「未授权不发版」总闸，等价现全局规则；
- **闸门② 上传放行闸**（R4 后）：production 语义显式确认、灰度比例、双语 notes 审定、OSS dry-run 映射核对——**唯一对外不可逆操作的挂起点**；
- **闸门③ 紧急放行杆**（按需）：新鲜度 `--force`、跳过阻断类高危开关，单独记录理由入账本。

## 4. 判定条件清单（release-check 模式，对齐 gate-check.sh 设计经验）

分支矩阵 confirmed / 双仓 HEAD==origin / 主分支白名单 / 线上 versionCode 占用已查 / MR 新鲜度 / 单向合并方向 / 产物版本号一致性 / 四维产物校验 / 首传灰度状态（inProgress+fraction，禁 completed）/ sha256 防串 / 双语 notes 非空 / 上传授权在册。

设计继承三条经验：① 条件收口单一真源（release_contract.{json,py}，gate 与引擎同源评估）；② 契约缺失一律 FAIL 禁止 SKIP；③ 锚定匹配+最小长度堵敷衍填写。

## 5. 复用资产映射（不重写，图化已有代码）

| 引擎阶段 | 直接复用 |
|---|---|
| R1 校验 | ub-eco 脚本阶段 0（双仓 fetch + MR 新鲜度）、google-play-upload 内置分支阻断 |
| R2 版本 | ub-eco 脚本阶段 1-2（查线上 + 顺延 + MR），客户线参数化后覆盖通版 |
| R3 构建 | ub-eco 脚本阶段 3（构建 + 四维校验 + 图标基线还原）、saas-switch（图标防串，通版/多租户重点） |
| R5 上传 | google-play-upload（Play 直传 + dry-run 强制）、batch-packaging（多租户循环 + 蒲公英） |
| 判定层 | gate-check.sh 模式 + strategy_contract 单一真源经验 |
| 客户线配置 | branch-matrix.team.json 的 client_lines 维度（confirmed = 物理开关） |
| 纪律 | global-rules 发版安全三条（未授权不发版/主分支打出/HEAD==origin） |

## 6. 实施分期（每期验收不过不进下期）

| 期 | 范围 | 验收标准 |
|---|---|---|
| **V1** | release-agent 引擎骨架（R0-R7 图）+ A 档 UB/Eco 周版本全流程 | 下一次真实周版本走完整流程：0 次人工盯梢步骤被遗漏；四维校验/首传灰度全部机械拦截；回放可用 |
| **V1.1** | B/C 档通版发版 + 多租户批量（验证「一套状态机多客户线」设计） | 通版真实发版走通；图标防串守卫全绿；客户线配置错误被机械拦截 |
| **V2** | C/D 档通版发版 + 多租户批量 | 图标防串守卫全绿；首租户失败即停批；summary.tsv 自动归档 |
| **V3** | E 档热修复核 + 回滚决策辅助（指标观察窗口联动） | 灰度异常时输出回滚建议报告 |

## 7. P0 待确认依赖

1. 首个验收样本：**下一次 UB/Eco 周版本的具体日期**（真实单驱动，与 story-gate 首单同等纪律）
2. 海外通版 + UB/Eco 的客户线配置现状核对（branch-matrix 中 confirmed 状态与主分支名）
3. 版本号规范是否需要独立文档（当前散落 3 处：ub-eco SKILL / RAG 案例 / google-play-upload）
4. Play SA / Jenkins 会话 / 蒲公英凭据的就绪状态确认（不打印内容，只确认可用性）

## 8. UB/Eco 既有细节保留清单（V1 硬性验收项——一条不许丢）

V1 的实现方式是**图化既有代码，不是重写**。下表逐条来自 `hub/skills/shareapp-ub-eco-weekly-release/SKILL.md` 与 `release_ub_eco.py` 已验证细节，全部转为引擎的机械守卫或判定条件；V1 验收 = 下表逐项核对通过，**任何简化 = 验收不通过**：

| # | 既有细节 | 引擎落点 |
|---|---|---|
| 1 | 先查 Play 线上最大 versionCode 再顺延（基数 = max(线上, 本地)+1），禁自证占用 | R2 守卫 |
| 2 | versionCode/versionName 联动 patch+1，单分支单 commit 改两个 env gradle，走 MR 合主线 | R2 守卫 |
| 3 | 双仓 fetch 后 HEAD == origin 才开工 | R1 守卫 |
| 4 | MR 新鲜度闸门（两主线最近业务 merge ≤7 天，超期阻断） | R1 守卫 |
| 5 | 构建前还原图标基线 → 删 `.last_synced_theme_client` 强制同步 | R3 前置 |
| 6 | **四维产物校验**：jarsigner 签名 / arm64 ELF PT_LOAD≥0x10000 + ZIP 16K 对齐 / themeIcon↔AAB 像素级一致（aapt2 重压缩，必须解码比对，目标目录 mipmap-xxhdpi-v4）/ 双包 launcher 互异 | R3 守卫（资源防串核心） |
| 7 | v7a 的 6 个 .so 4K 对齐是已知历史问题，只强校验 arm64（规则保留，不误伤） | R3 校验器注册表 |
| 8 | 归档隔离旧包 + 构建后还原基线 | R3/R4 守卫 |
| 9 | **Play 首传永远 inProgress@0.9 灰度**；completed 是不可逆终态，绝不首传 completed | R5 红线守卫 |
| 10 | 双语（蒙英）更新文案非空且人审定 | 闸门② |
| 11 | 上传后 tracks 终态复核 + 三段式报告 | R6 守卫 |
| 12 | sha256 防串（包内容与预期一致） | R4 守卫 |
| 13 | SA 403 = 需 Play 后台邀请（凭据类阻断如实上报，不重试硬闯） | R5 降级 |
| 14 | `.last_client` 只能写 client 名（历史写错教训） | R3 前置守卫 |
| 15 | 凭据零落日志 | 全局 |
| 16 | 断点续跑（等价 `--from-phase`，按阶段幂等） | 引擎 SqliteSaver 天然具备 |
| 17 | `--force` 跳过新鲜度阻断必须显式且理由入账本 | 闸门③ |

> 维护规则：ub-eco SKILL 后续新增的细节，必须同步登记进本表并落引擎守卫——SKILL 与引擎细节漂移按二犯红线处理。

## 9. 扩展预留设计（后面还有其他发版——架构原则）

后续会新增更多发版场景（其他应用、国内线、新上传渠道、新校验项），引擎按四个插件点预留，**全部通过注册/配置接入，不改状态机**：

| 插件点 | 机制 | 接入方式 |
|---|---|---|
| **应用注册** | 项目档案（profile）一份 = 一个应用 | 新应用：加 profile + branch-matrix 配置行 |
| **客户线注册** | branch-matrix client_lines 行 + `confirmed` 开关 | 新客户线：加一行配置 |
| **校验器注册表** | R3/R4 的校验项是注册式 validator 列表（编号、函数、适用范围），非硬编码 if | 新校验项：注册一个 validator |
| **上传渠道适配器** | R5 按配置选择渠道适配器（Play / 蒲公英 / 未来市场），统一 dry-run→execute→复核协议 | 新渠道：实现一个适配器 |

配套纪律：① 分诊档位（§3）也是注册表，新场景 = 新档位条目；② 任何扩展先加配置后动代码，动代码须回归既有档位回放；③ 本文档 §8 的保留清单机制同样适用于新场景的既有细节。

## 10. 红线

1. **未授权不发版**：闸门①是总闸，任何阶段不得自动推进到上传
2. **completed 不可逆**：Play 首传永远 inProgress+灰度，绝不首传 completed
3. **禁非主分支产物上传**：feature/test/detached/陈旧分支产物一律阻断；客户线 `confirmed=false` 机械拒绝发版
4. **图标防串**：通版/多租户场景 themeIcon 基线还原 + 像素级校验不过不得上传（A 租户包混入 B 租户 = 历史事故）
5. 评分/内部信息禁入 tag 与 commit（继承 bugfix-gate 边界）
6. 凭据零落日志（SA 私钥、Jenkins cookie、蒲公英配置）
7. 引擎骨架照抄 story-agent 姊妹模式，共享层改动须回归双引擎

## 11. 与现有体系的关系

- 引擎骨架复用 story-agent 模式（interrupt 闸门/账本/回放）→ 落 `engines/release-agent/`
- 分支与 MR 纪律真源在 `hub/rules/global-rules.md`（发版安全三条），本文不重复定义
- 客户线配置真源在 `standards/branch-matrix.team.json`，引擎只读不改；`confirmed=false` = 该线发版物理关闭
- 发版班车（tapd-release-train）的 MR 扫描/合并可作为 R1 的上游资产后续并入
- merchant-app（ManagerApp）OSS 三通道灰度为潜在扩展档，待用户端三档稳定后独立评估
- 度量行统一追加 `private/reports/ai-performance-log.md`，为 insight-gate（门禁校准）喂数据
