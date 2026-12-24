# 冲突解决指南

## 核心原则

冲突解决方向永远是 test merge feature，不是 feature merge test。

## 标准流程

```bash
# 1. 切到 test 分支
git checkout <test-branch>
git pull origin <test-branch>

# 2. merge feature 分支
git merge <feature-branch>

# 3. 解决冲突文件
# 手动编辑冲突文件，保留双方有效代码

# 4. 提交并推送
git add .
git commit -m "merge: resolve conflicts from <feature-branch>"
git push origin <test-branch>
```

## 严禁操作

- 在 feature 分支上 `git merge test-*`
- 在 feature 分支上 `git rebase test-*`
- 用 `git checkout --theirs` 丢弃 test 分支上其他需求的代码

## 注意事项

- 解决冲突时确保不丢失任何需求代码
- 解决后必须编译验证
- 推送后通知相关开发确认
