#!/usr/bin/env bash
# e2e-selftest.sh — 一条命令完成「无界面模拟器 + e2e 自测 + 截图收集」
#
# 用法:
#   e2e-selftest.sh --ids map-toolbar-guide-1247682
#   e2e-selftest.sh --files HomeMapControlView.kt --files map_tools_config_manager.dart
#   e2e-selftest.sh --ids xxx --avd hub-test --port 5556 --keep
#
# 行为:
#   1) 复用已在线的 emulator-<port>，否则后台启动无界面（-no-window）模拟器并等 boot
#   2) 校验系统语言（英文会警告：资产断言依赖中文文案）
#   3) 用资产池回放，结果写 ledger.json
#   4) 打印本次产出的证据截图绝对路径
#   5) 默认测试结束后关闭模拟器（--keep 保留）
set -euo pipefail

HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SDK="${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}"
EMU="$SDK/emulator/emulator"

AVD="hub-test"
PORT="5556"
KEEP=0
IDS=()
FILES=()

while [ $# -gt 0 ]; do
  case "$1" in
    --avd) AVD="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --ids) IDS+=("$2"); shift 2 ;;
    --files) FILES+=("$2"); shift 2 ;;
    --keep) KEEP=1; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

if [ ${#IDS[@]} -eq 0 ] && [ ${#FILES[@]} -eq 0 ]; then
  echo "至少要给 --ids 或 --files" >&2; exit 2
fi

SERIAL="emulator-$PORT"

booted() {
  [ "$(adb -s "$1" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]
}

# 同一 AVD 不允许起第二个实例：优先复用任意端口上已在跑的该 AVD
RUNNING=""
for s in $(adb devices | awk 'NR>1 && $2=="device"{print $1}' | grep '^emulator-' || true); do
  name=$(adb -s "$s" emu avd name 2>/dev/null | head -1 | tr -d '\r')
  if [ "$name" = "$AVD" ]; then RUNNING="$s"; break; fi
done

if booted "$SERIAL"; then
  echo "复用已在线模拟器: $SERIAL"
elif [ -n "$RUNNING" ]; then
  SERIAL="$RUNNING"
  echo "复用已在运行的 $AVD: $SERIAL（不再起第二个实例）"
else
  [ -x "$EMU" ] || { echo "emulator 缺失: $EMU" >&2; exit 2; }
  nohup "$EMU" -avd "$AVD" -port "$PORT" -no-window -no-audio -no-boot-anim \
    -gpu swiftshader_indirect > "/tmp/emulator-$AVD-$PORT.log" 2>&1 &
  echo "无界面模拟器启动中: ${AVD} -> ${SERIAL}（日志 /tmp/emulator-${AVD}-${PORT}.log）"
  for _ in $(seq 1 100); do
    booted "$SERIAL" && break
    sleep 3
  done
  if ! booted "$SERIAL"; then
    echo "启动超时，日志尾部:" >&2; tail -15 "/tmp/emulator-$AVD-$PORT.log" >&2; exit 1
  fi
  adb -s "$SERIAL" shell input keyevent 82 >/dev/null 2>&1 || true
  echo "boot 完成: $SERIAL"
fi

adb -s "$SERIAL" shell svc power stayon true >/dev/null 2>&1 || true

LOCALES="$(adb -s "$SERIAL" shell getprop persist.sys.locale 2>/dev/null | tr -d '\r')"
case "$LOCALES" in
  zh*) echo "系统语言: $LOCALES" ;;
  *)   echo "⚠️  系统语言为 ${LOCALES:-null}，资产断言依赖中文文案，建议先改成简体中文" >&2 ;;
esac

OUT="$HUB/pipeline/e2e-assets/runner/.e2e/evidence/pool-$(date +%Y%m%d-%H%M%S)"
CMD=("$HUB/engines/bugfix-agent/.venv/bin/python" "-m" "src.e2e_assets" "--out" "$OUT")
if [ ${#IDS[@]} -gt 0 ]; then for i in "${IDS[@]}"; do CMD+=(--ids "$i"); done; fi
if [ ${#FILES[@]} -gt 0 ]; then for f in "${FILES[@]}"; do CMD+=(--files "$f"); done; fi

echo "回放: ${CMD[*]}"
set +e
VERDICT_JSON="$(cd "$HUB/engines/bugfix-agent" && E2E_DEVICE="$SERIAL" "${CMD[@]}")"
RC=$?
set -e
echo "$VERDICT_JSON"

echo "--- 本次证据截图 ---"
find "$HUB/pipeline/e2e-assets/runner/.e2e/evidence" -name '*.png' -newermt '-15 minutes' | sort || true

if [ "$KEEP" -eq 0 ]; then
  echo "关闭模拟器 $SERIAL"
  adb -s "$SERIAL" emu kill >/dev/null 2>&1 || true
else
  echo "保留模拟器 $SERIAL（--keep）"
fi

[ $RC -eq 0 ] && echo "结论: PASS" || echo "结论: FAIL(rc=$RC)"
exit $RC