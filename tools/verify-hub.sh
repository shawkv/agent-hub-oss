#!/usr/bin/env bash
# =============================================================
# verify-hub.sh — agent-hub 全量一键回归与静态门禁入口
#
# 目标：杜绝「改了 A 导致 B 坏掉」与「CI 漏测引擎」
# 跑法：bash tools/verify-hub.sh
# 退出码：0 全部通过 / 1 任一门禁或测试失败
# =============================================================
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export GIT_CONFIG_GLOBAL=/dev/null

FAILURES=0

run_step() {
  local title="$1"
  shift
  echo ""
  echo "==================== $title ===================="
  if "$@"; then
    echo "✅ PASS: $title"
  else
    echo "❌ FAIL: $title"
    FAILURES=$((FAILURES + 1))
  fi
}

pick_python() {
  local eng="$1"
  if [[ -x "$ROOT/engines/$eng/.venv/bin/python" ]]; then
    echo "$ROOT/engines/$eng/.venv/bin/python"
  else
    command -v python3
  fi
}

# 1. 静态架构门禁（图节点完整性 + 防穿透守卫 + LLM 规范 + E2E 账本 + Skills）
run_step "Static Graph, LLM & Ledger Audit" python3 "$ROOT/tools/check_graphs.py"

# 1b. 静态门禁对抗自测（验证门禁本身不会漏检）
run_step "Static Gate Adversarial Self-Test" python3 "$ROOT/tools/tests/test_check_graphs.py"

# 2. 共享内核单测（engines/core）
run_step "Core Shared Kernel Tests" python3 "$ROOT/engines/core/tests/test_core.py"

# 2b. E2E Runner TypeScript 严格类型校验（若已安装 node_modules）
if [[ -x "$ROOT/pipeline/e2e-assets/runner/node_modules/.bin/tsc" ]]; then
  run_step "E2E Runner TypeScript TypeCheck" bash -c "
    cd '$ROOT/pipeline/e2e-assets/runner'
    ./node_modules/.bin/tsc --noEmit
  "
fi

# 3. release-agent 全部测试
REL_PY="$(pick_python release-agent)"
run_step "release-agent Suite" bash -c "
  set -e
  cd '$ROOT/engines/release-agent'
  for f in tests/test_*.py; do
    echo '-- ' \"\$f\"
    '$REL_PY' \"\$f\"
  done
"

# 4. story-agent 全部测试
STORY_PY="$(pick_python story-agent)"
run_step "story-agent Suite" bash -c "
  set -e
  cd '$ROOT/engines/story-agent'
  for f in tests/test_*.py; do
    echo '-- ' \"\$f\"
    '$STORY_PY' \"\$f\"
  done
"

# 5. bugfix-agent 全部测试
BUG_PY="$(pick_python bugfix-agent)"
run_step "bugfix-agent Suite" bash -c "
  set -e
  cd '$ROOT/engines/bugfix-agent'
  for f in tests/test_*.py; do
    echo '-- ' \"\$f\"
    '$BUG_PY' \"\$f\"
  done
"

# 6. qa-agent 单元测试与 24 项 Canary 校准门槛
QA_PY="$(pick_python qa-agent)"
run_step "qa-agent Suite & Canary" bash -c "
  set -e
  cd '$ROOT/engines/qa-agent'
  '$QA_PY' -m unittest tests/test_qa_agent.py
  '$QA_PY' -m src.cli canary >/dev/null
"

echo ""
if [[ "$FAILURES" -eq 0 ]]; then
  echo "🎉 verify-hub: 全部门禁与引擎回归套件 PASS (0 failures)"
  exit 0
else
  echo "⛔ verify-hub: $FAILURES 个阶段失败"
  exit 1
fi
