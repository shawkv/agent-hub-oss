#!/bin/sh
# maestro-ios.sh — iOS 模拟器专用启动器（设备钉死，禁止自动发现）
# 用法: maestro-ios.sh <flow.yaml>
# udid 经环境变量 IOS_UDID 传入（Python 侧已按 UUID 白名单校验）。
# 注意：picocli 只认等号形式（-p=ios --udid=xxx），空格形式会被静默忽略，
# 导致设备自动发现选中已连接真机并往上面装驱动 App（2026-08-20 事故根因）。
set -eu
FLOW="${1:?用法: maestro-ios.sh <flow.yaml>}"
UDID_VAL="${IOS_UDID:?需要 IOS_UDID（已校验的模拟器 udid）}"
exec maestro test -p=ios "--udid=${UDID_VAL}" "${FLOW}"
