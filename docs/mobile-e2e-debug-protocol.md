# 移动端 E2E Debug 本地 Mock 注入协议（V1）

> 目的：将权限组合矩阵、引导态、灰度开关等状态验证从「修改远程测试环境（串行、易污染、耗时 30s+/次）」演进为「本地秒级确定性注入」，同时以**物理编译隔离 + 发版产物门禁**守住安全红线。

---

## 1. 为什么需要本地注入协议

| 维度 | 远程接口改权限（`lib/perm.ts`） | 本地 Debug 注入（`lib/debug_mock.ts`） |
|---|---|---|
| 并发安全性 | 共享测试角色，必须加文件锁串行 | 仅作用于当前设备进程，天然并发隔离 |
| 反馈耗时 | 改接口 + 冷启动重拉权限 ~30s/组合 | 内存/本地覆盖 + 刷新 ~2s/组合 |
| 环境污染风险 | 异常中断需靠快照/信号钩子还原 | 重启或发 `reset:true` 即复原，零远端脏数据 |
| 适用层 | 端到端真实鉴权联调（保留 1 条主干基线） | 组合矩阵全覆盖、CI 高频无人值守回归 |

---

## 2. 协议定义

### 2.1 Android（ADB Broadcast）

- **Action**：`com.agenthub.debug.MOCK_STATE`
- **Component**：`<applicationId>/.debug.E2eDebugMockReceiver`
- **Extra**：`--es payload '<JSON>'`

```json
{
  "permissionCodes": ["12300303", "1209"],
  "flags": { "map_toolbar_guide_count": 0 },
  "reset": false
}
```

- `permissionCodes`：`string[]` 覆盖当前会话权限集合；`null` 清除覆盖恢复真实服务端权限；
- `flags`：覆盖指定本地状态键值（MMKV / SharedPreferences）；
- `reset: true`：一键清空所有本地 Mock 覆盖。

### 2.2 iOS（Simulator DeepLink）

- **URL Scheme**（仅 `#if DEBUG` 注册）：
  `xcrun simctl openurl <UDID> "agenthub-debug://mock?payload=<URL_ENCODED_JSON>"`

---

## 3. 安全红线（物理隔离 + 门禁兜底）

1. **物理编译隔离（强制）**：
   - Android：Receiver 与 `AndroidManifest.xml` 声明**必须**放在 `app/src/debug/` sourceSet 下，`release` 构建产物物理上不包含任何代码与 Manifest 条目；
   - iOS：入口注册**必须**包裹在 `#if DEBUG ... #endif` 且仅在 Debug `Info.plist` 注册 URL Scheme。
2. **发版门禁兜底（强制）**：
   - `engines/release-agent/src/pipeline/checks.py` 已内置 `c_no_debug_backdoor` 检查项，发版前核验构建输出/产物元数据绝不包含 `E2eDebugMockReceiver` 或 `com.agenthub.debug.MOCK_STATE`。
3. **测试侧自动降级**：
   - 调用方先用 `probeDebugMock(serial, pkg)` 探测；若目标包尚未接入该 Receiver，自动回落 `lib/perm.ts`（带 `.e2e/perm.lock` 互斥锁与信号还原兜底）。
