# MR Review Checklist

## 提交前自检

- [ ] 编译通过，无 lint/detekt/ktlint 警告
- [ ] 检查数据模型、解析、缓存、UI 链路完整性
- [ ] 公共组件修改已检查所有调用方
- [ ] 只包含本次需求/修复相关文件
- [ ] 无无关脏改动、生成产物、安装包、证书
- [ ] 无本机绝对路径
- [ ] 无 AI 署名（Co-authored-by 等）

## MR 描述结构

- [ ] 背景/需求来源
- [ ] 改动点说明
- [ ] 根因分析（Bug 修复时）
- [ ] 验证方式
- [ ] 影响范围
- [ ] 风险评估
- [ ] 回滚方案
- [ ] Checklist

## 分支检查

- [ ] 分支命名符合规范
- [ ] 目标分支正确（参考 branch-matrix.team.json）
- [ ] 不包含其他需求的代码
- [ ] Commit 使用 conventional commit 格式
- [ ] Commit 包含 TAPD ID
