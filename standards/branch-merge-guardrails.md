# 分支合并 Guardrails

> 不可违反的硬性规则。来源：历史事故 + 用户确认。

## 单向合并原则

只允许：
```
feature/bugfix 分支 → test 测试分支 → main/master 主分支
```

### 允许的操作

- feature/bugfix → test（提测流程）
- feature/bugfix → main（发版 MR，经过 Review）
- 在 test 分支上 merge feature 解决提测冲突
- **同一 feature/bugfix 分支先经 test 验证、再由其 MR 进 main/master**（两阶段发版；见下方「边界澄清」）

### 边界澄清（2026-09-24 补充）

本规则要拦的是「**把测试分支的历史主动引入 feature/主分支**」，
**不是**「feature 先经 test 验证、再进 main/master」。

| 情形 | 判定 | 判据 |
|---|---|---|
| `git merge test-*` / `rebase` / `cherry-pick` 到 feature 或 main | **严禁** | merge 的第二父**包含** test 内容（`is-ancestor test-* p2` 为真） |
| 同一 feature 分支**先合 test 验证、再合 main 上线** | **允许** | 第二父只是 test 的**祖先**（`is-ancestor p2 test-*` 为真），并非把 test 历史搬过来 |
| test → main 的整分支合并 | **严禁** | 等于把测试内容带入主分支 |

**核查口径**（供钩子/人工判定）：对 merge commit 取其第二父 `p2`——

```bash
# ❌ 违规：第二父包含 test 内容（把 test 历史合了进来）
git merge-base --is-ancestor origin/test-android "$p2" && reject

# ✅ 正常：第二父只是"在 test 里"（两阶段发版的必然形态），放行
git merge-base --is-ancestor "$p2" origin/test-android && allow
```

> 背景：本地 `pre-push` 钩子原判据用了后者（"第二父在 test 里即拒"），
> 会把**所有从 main/master 拉出的新分支全部误拦**（实测 `origin/master-android` 近 60 个 merge 全部命中），
> 已于 2026-09-24 按上述口径修正。详见 `private/lessons/historical-incidents.md` Case 31 与
> `main-app/分支方向钩子判据修正建议_20260924.md`。

### 严禁的操作

- test merge 到 feature/bugfix
- test rebase 到 feature/bugfix
- test cherry-pick 到 feature/bugfix
- 在 feature 分支执行 `git merge test-*`
- Agent 自动 merge 主分支
- 从当前 checkout 分支猜测产品线
- 从 MR 标题猜测客户线

## 冲突解决

当 feature → test MR 冲突时，正确方向：

```bash
git checkout <test-branch>
git pull origin <test-branch>
git merge <feature-branch>
# 解决冲突
git push origin <test-branch>
```

**不得在 feature 分支上 merge test。**

## 操作前检查

执行以下操作前，必须先查询 `branch-matrix.team.json`：

- 创建 MR
- 更新测试分支
- 合并分支
- 打包 / 上传 / 发版
- TAPD 状态回写

不得以当前本地 checkout 代替分支矩阵。

当 `confirmed=false` 时，必须停止相关自动化操作并询问用户。
