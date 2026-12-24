# 分支命名规范

> 来源：用户确认 + 分支矩阵 `branch-matrix.team.json`

## TAPD 短 ID

取完整 TAPD ID 最后 7 位。

## 命名格式

| 类型 | 格式 |
|------|------|
| Android 需求 | `android-fe-短ID/英文描述-yyyyMMdd` |
| Android 缺陷 | `android-fix-短ID/英文描述-yyyyMMdd` |
| Flutter 需求 | `flutter-fe-短ID/英文描述-yyyyMMdd` |
| Flutter 缺陷 | `flutter-fix-短ID/英文描述-yyyyMMdd` |

## 规则

- 日期使用 `yyyyMMdd`
- 描述使用英文 kebab-case
- 禁止中文分支名
- Commit 和 MR 中必须包含 TAPD ID
- 有链接时应包含 TAPD 链接

## 示例

```
android-fe-1234567/add-new-feature-20260714
android-fix-1234567/fix-crash-on-startup-20260714
flutter-fe-1234567/implement-payment-flow-20260714
flutter-fix-1234567/fix-map-display-issue-20260714
```
