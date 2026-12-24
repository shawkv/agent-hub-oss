#!/usr/bin/env bash
# start-emulator.sh — 轻量 headless 模拟器启动器（device-verify 配套）
# 用法: start-emulator.sh [avd-name]   默认 hub-test
# 行为: 已有在线设备则复用；否则后台启动 headless 模拟器并等待 boot 完成。
set -euo pipefail

SDK="${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}"
AVD="${1:-hub-test}"
EMU="$SDK/emulator/emulator"

if adb devices 2>/dev/null | awk 'NR>1 && $2=="device"{print $1}' | grep -q .; then
  echo "已有设备在线，直接复用:"
  adb devices | awk 'NR>1 && $2=="device"'
  exit 0
fi

[ -x "$EMU" ] || { echo "emulator 二进制缺失: $EMU（先跑 sdkmanager 安装）" >&2; exit 2; }

# 中文系统（一次性，已内置）：settings put system system_locales zh-CN 后需重启模拟器才生效
# （persist.sys.locale 变为 zh-CN；App 按系统语言显示，ManagerApp 默认中文）

nohup "$EMU" -avd "$AVD" -no-window -no-audio -no-boot-anim -no-snapshot \
  -gpu swiftshader_indirect > "/tmp/emulator-$AVD.log" 2>&1 &
echo "模拟器启动中（日志 /tmp/emulator-$AVD.log）"

adb wait-for-device
boot=""
for _ in $(seq 1 80); do
  boot=$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')
  [ "$boot" = "1" ] && break
  sleep 3
done
if [ "$boot" != "1" ]; then
  echo "启动超时，检查日志尾部:"; tail -10 "/tmp/emulator-$AVD.log"; exit 1
fi
adb shell input keyevent 82 >/dev/null 2>&1 || true   # 解锁
echo "boot 完成:"; adb devices | awk 'NR>1 && $2=="device"'
