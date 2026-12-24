# 合并策略（Merge Policy）

## 单向合并

```
feature/bugfix → test → main/master
```

## 冲突解决方向

冲突时，在 test 分支上 merge feature：

```bash
git checkout <test-branch>
git pull origin <test-branch>
git merge <feature-branch>
# 解决冲突
git push origin <test-branch>
```

**严禁在 feature 分支上 merge test。**

## ⚠️ 禁用 GitLab 网页「解决冲突」按钮（2026-08-27 事故）

GitLab 网页端「解决冲突」的底层实现是：**服务端把目标分支 merge 进源分支**，生成合并提交（committer=点击者，message 目标带引号）并推回源分支。

- 当 MR 是 `feature → test` 时，该操作 = 把整条 test 历史反向合入 feature 分支，违反单向合并规范
- 污染识别：`git log --merges <feature>` 出现 `Merge branch '<test>' into '<feature>'` 即为命中；修复方式见 `private/lessons/branch-incidents/2026-08-27-gitlab-web-conflict-resolve-reverse-merge.md`
- 正确做法：本地在 test 分支上 merge 需求分支解决冲突后推 test（见上文「冲突解决方向」）

## 发版合并

1. feature → main 创建发版 MR，经过 Review
2. 不自动 merge，只创建 MR
3. 用户明确说"合并"后才执行

## 测试分支同步

1. feature → test 作为提测流程
2. 在 test 上 merge feature 解决冲突
3. 推送 test 供测试验证
