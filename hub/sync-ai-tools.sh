#!/usr/bin/env bash
# sync-ai-tools.sh — One Hub 同步器（v3：入口规则 + 技能 symlink 网络 + MCP 生成，全 manifest 驱动）
# 用法: sync-ai-tools.sh [--apply|--check]   （默认 --check）
# 安全: 只做备份(mv 改名/cp)与生成覆盖(mv)，全程不删除任何文件。
# 接入新工具 = 只改 manifest.tsv + rules/<tool>-extra.md，不碰本脚本。
set -euo pipefail

HUB_DIR="$(cd "$(dirname "$0")" && pwd)"
GLOBAL="$HUB_DIR/rules/global-rules.md"
MANIFEST="$HUB_DIR/manifest.tsv"
MODE="${1:---check}"
AGENTS_SKILLS="$HOME/.agents/skills"

gen() {  # gen <title> <extra-file> -> stdout
  local title="$1" extra="$2"
  echo "# ${title}"
  echo
  echo "<!-- One Hub 生成文件：勿手改。真源 ${HUB_DIR}/rules/，改完运行 sync-ai-tools.sh --apply -->"
  echo
  cat "$HUB_DIR/rules/${extra}"
  echo
  echo "---"
  echo
  cat "$GLOBAL"
}

# 生成 MCP 配置（统一格式 {"mcpServers": {...}}，路径展开 ~）
mcp_gen() {
  python3 - "$HUB_DIR/mcp/mcp-servers.json" <<'EOF'
import json, sys, os
src = json.load(open(sys.argv[1]))
out = {}
for name, cfg in src.items():
    c = dict(cfg)
    if "command" in c: c["command"] = os.path.expanduser(c["command"])
    if "args" in c: c["args"] = [os.path.expanduser(a) for a in c["args"]]
    out[name] = c
print(json.dumps({"mcpServers": out}, indent=2))
EOF
}

# 备份归档区：放在 skills 目录之外，避免被 AI 客户端当作重复技能扫描加载
BAK_ROOT="$HOME/.agents/hub-bak"

# 安全替换: 已存在且不是 symlink 的目标先移入归档区，再替换（全程不删除）
backup_if_real() {  # backup_if_real <path> <date>
  local p="$1" d="$2"
  if [ -e "$p" ] || [ -L "$p" ]; then
    local dir parent name bak
    dir="$(dirname "$p")"
    parent="$(basename "$(dirname "$dir")")-$(basename "$dir")"   # 如 agents-skills / codex-skills
    name="$(basename "$p")"
    bak="$BAK_ROOT/$parent/${name}.hub-bak-$d"
    [ -e "$bak" ] || [ -L "$bak" ] && bak="$bak-$RANDOM"   # 同日重复 apply 时不覆盖已有备份
    mkdir -p "$BAK_ROOT/$parent"
    mv "$p" "$bak"
  fi
}

SECTION=entries
APPLIED=0
CHECK_FAILS=0
SKILL_DIRS=()          # manifest 的 ---skill_dirs--- 段（新工具只需加一行）
AGENT_DIRS=()          # manifest 的 ---agent_dirs--- 段
bak_date="$(date +%Y%m%d)"

# ---- 并发锁（2026-09-24 新增）----
# 背景：post-commit 钩子会自动跑 --apply，人工/代理也可能同时手动跑；两个 --apply 并发
# 会在"搬走旧目录 / 落位新目录"之间互相干扰（实测丢过 saas-pack 中枢副本）。
# 仅对 --apply 加锁；--check 只读，无需阻塞。
# 设计要点：
#   ① 锁文件放在 ~/.agents/（不经版本库，避免 AI-KB 里出现未跟踪噪声）；
#   ② 以 PID 存活判失效 -> 立即可回收；不用"超时 N 分钟"（那会造成静默不同步）；
#   ③ 释放与回收都用 mv 归入归档区，不用 rm（本项目红线禁止 rm 删文件）。
LOCK_FILE="$HOME/.agents/hub-sync.lock"
if [ "$MODE" = "--apply" ]; then
  if ( set -o noclobber; echo $$ > "$LOCK_FILE" ) 2>/dev/null; then
    :
  else
    held="$(cat "$LOCK_FILE" 2>/dev/null || echo '')"
    if [ -n "$held" ] && kill -0 "$held" 2>/dev/null; then
      echo "[lock] 另一个 sync --apply（pid ${held}）正在运行，本次跳过（不阻塞提交）"
      exit 0
    fi
    echo "[lock] 回收失效锁（pid=${held:-空} 进程已不存在）"
    mkdir -p "$BAK_ROOT"
    mv "$LOCK_FILE" "$BAK_ROOT/sync.lock.stale.$$" 2>/dev/null || true
    ( set -o noclobber; echo $$ > "$LOCK_FILE" ) 2>/dev/null || { echo "[lock] 获取锁失败，跳过本次"; exit 0; }
  fi
  trap 'mv "$LOCK_FILE" "$BAK_ROOT/sync.lock.released.$$" 2>/dev/null || true' EXIT
fi

while IFS=$'\t' read -r a b c d; do
  [ -z "${a}" ] && continue
  case "$a" in \#*) continue ;; esac
  if [ "$a" = "---skill_dirs---" ]; then SECTION=skill_dirs; continue; fi
  if [ "$a" = "---skills---" ]; then SECTION=skills; continue; fi
  if [ "$a" = "---mcp---" ]; then SECTION=mcp; continue; fi
  if [ "$a" = "---agent_dirs---" ]; then SECTION=agent_dirs; continue; fi
  if [ "$a" = "---agents---" ]; then SECTION=agents; continue; fi
  if [ "$a" = "---memory---" ]; then SECTION=memory; continue; fi

  if [ "$SECTION" = "entries" ]; then
    tool="$a"; target="${b/#\~/$HOME}"; title="$c"; extra="$d"
    if [ "$MODE" = "--apply" ]; then
      if [ -f "$target" ]; then
        bak="$target.hub-bak-$bak_date"
        [ -e "$bak" ] || cp "$target" "$bak"
      fi
      mkdir -p "$(dirname "$target")"
      gen "$title" "$extra" > "$target.tmp"
      mv "$target.tmp" "$target"
      echo "[entry] ${tool} -> ${target}"
      APPLIED=$((APPLIED+1))
    else
      EXP="/tmp/onehub-expected-${tool}.md"
      if [ ! -f "$target" ]; then
        echo "[entry] ${tool} -> ${target} 缺失"; CHECK_FAILS=$((CHECK_FAILS+1)); continue
      fi
      gen "$title" "$extra" > "$EXP"
      if cmp -s "$target" "$EXP"; then echo "[entry] ${tool} 同步 OK"
      else echo "[entry] ${tool} 过期或被手改 ✗"; diff "$target" "$EXP" | head -4 | sed 's/^/    /' || true; CHECK_FAILS=$((CHECK_FAILS+1)); fi
    fi

  elif [ "$SECTION" = "skill_dirs" ]; then
    SKILL_DIRS+=("${a/#\~/$HOME}")

  elif [ "$SECTION" = "skills" ]; then
    name="$a"
    src="$HUB_DIR/skills/$name"
    if [ ! -d "$src" ]; then
      echo "[skill] ${name} 真源缺失: $src"; CHECK_FAILS=$((CHECK_FAILS+1)); continue
    fi
    hub="$AGENTS_SKILLS/$name"
    if [ "$MODE" = "--apply" ]; then
      mkdir -p "$AGENTS_SKILLS"
      # 落位策略（2026-09-24 修正，原为"backup_if_real 后再 cp -R"）：
      # 旧逻辑中间存在"中枢不存在"的空窗，两个 --apply 并发（人工 + post-commit 钩子）会互相搬移，
      # 实测导致 saas-pack 中枢目录被移入归档区却无人回填、5 个工具侧留下失效 symlink。
      # 现改为：① 内容已一致则跳过（apply 幂等，减少无谓搬移与竞争窗口）
      #        ② 否则先落临时目录 → 移走旧实体 → mv 原子生效，全程无空窗
      # 特例：中枢本身是指向真源的 symlink（历史手工归集）时直接视为已同步。
      # 否则 tmp 会经由 symlink 落进真源目录，且 mv 把 tmp 嵌套进真源，导致
      # 每次 post-commit 同步都复制出 .tmp-<name>.* 目录污染真源（2026-12-24 实测）。
      src_real="$(cd "$src" && pwd -P)"
      hub_real="$(cd "$hub" 2>/dev/null && pwd -P || true)"
      if [ -L "$hub" ] && [ "$hub_real" = "$src_real" ]; then
        :
      elif [ -d "$hub" ] && [ ! -L "$hub" ] && [ -z "$(diff -rq "$src" "$hub" 2>/dev/null)" ]; then
        :
      else
        # 临时目录用 PID+时间戳保证唯一：不删任何既有路径（本项目红线：禁止 rm -rf）
        tmp="$AGENTS_SKILLS/.tmp-${name}.$$.$(date +%s)"
        cp -R "$src" "$tmp"
        backup_if_real "$hub" "$bak_date"
        mv "$tmp" "$hub"
      fi
      for d in "${SKILL_DIRS[@]}"; do
        t="$d/$name"
        if [ -L "$t" ]; then continue; fi
        backup_if_real "$t" "$bak_date"
        mkdir -p "$d"
        ln -sfn "$hub" "$t"
      done
      echo "[skill] ${name} 已归集（中枢 + ${#SKILL_DIRS[@]} 工具 symlink）"
      APPLIED=$((APPLIED+1))
    else
      if [ ! -e "$hub" ]; then
        echo "[skill] ${name} 中枢缺失 ✗"; CHECK_FAILS=$((CHECK_FAILS+1)); continue
      fi
      local_ok=1
      for d in "${SKILL_DIRS[@]}"; do
        t="$d/$name"
        if [ ! -L "$t" ]; then echo "[skill] ${name} 工具侧非 symlink: $t ✗"; local_ok=0; fi
      done
      # 内容级比对（v4，2026-09-24 修正）：
      # 旧版只比 `find|wc -l` 的文件数，导致「文件数相同但内容已漂移」被报成"同步 OK"——
      # 实测假阴性：ai-kb-guard 差 18B、tapd-bug-submit-test 差 2231B（中枢反超真源）均未被发现。
      # 现改为递归内容比对，任何文件差异/缺失都会报出。
      diff_out="$(diff -rq "$src" "$hub" 2>&1 || true)"
      if [ -n "$diff_out" ]; then
        echo "[skill] ${name} 中枢与真源内容不一致 ✗"
        echo "$diff_out" | head -3 | sed 's/^/        /'
        local_ok=0
      fi
      if [ "$local_ok" = 1 ]; then echo "[skill] ${name} 同步 OK"; else CHECK_FAILS=$((CHECK_FAILS+1)); fi
    fi

  elif [ "$SECTION" = "mcp" ]; then
    tool="$a"; target="${b/#\~/$HOME}"
    if [ "$MODE" = "--apply" ]; then
      if [ -f "$target" ]; then
        bak="$target.hub-bak-$bak_date"
        [ -e "$bak" ] || cp "$target" "$bak"
      fi
      mkdir -p "$(dirname "$target")"
      mcp_gen > "$target.tmp"
      mv "$target.tmp" "$target"
      echo "[mcp] ${tool} -> ${target}"
      APPLIED=$((APPLIED+1))
    else
      if [ ! -f "$target" ]; then
        echo "[mcp] ${tool} -> ${target} 缺失"; CHECK_FAILS=$((CHECK_FAILS+1)); continue
      fi
      EXP="/tmp/onehub-mcp-${tool}.json"
      mcp_gen > "$EXP"
      if python3 - "$EXP" "$target" <<'EOF'
import json, sys
exp = json.load(open(sys.argv[1]))["mcpServers"]
try:
    cur = json.load(open(sys.argv[2])).get("mcpServers", {})
except Exception:
    raise SystemExit(1)
raise SystemExit(0 if exp == cur else 1)
EOF
      then echo "[mcp] ${tool} 同步 OK"
      else echo "[mcp] ${tool} 过期或被手改 ✗"; CHECK_FAILS=$((CHECK_FAILS+1)); fi
    fi

  elif [ "$SECTION" = "agent_dirs" ]; then
    AGENT_DIRS+=("${a/#\~/$HOME}")

  elif [ "$SECTION" = "agents" ]; then
    name="$a"
    src="$HUB_DIR/agents/$name"
    if [ ! -d "$src" ]; then
      echo "[agent] ${name} 真源缺失: $src"; CHECK_FAILS=$((CHECK_FAILS+1)); continue
    fi
    if [ "$MODE" = "--apply" ]; then
      for d in "${AGENT_DIRS[@]}"; do
        t="$d/$name"
        if [ -L "$t" ]; then continue; fi
        backup_if_real "$t" "$bak_date"
        mkdir -p "$d"
        ln -sfn "$src" "$t"
      done
      echo "[agent] ${name} 已链接到 ${#AGENT_DIRS[@]} 个工具"
      APPLIED=$((APPLIED+1))
    else
      local_ok=1
      for d in "${AGENT_DIRS[@]}"; do
        t="$d/$name"
        if [ ! -L "$t" ]; then echo "[agent] ${name} 工具侧非 symlink: $t ✗"; local_ok=0; fi
      done
      if [ "$local_ok" = 1 ]; then echo "[agent] ${name} 同步 OK"; else CHECK_FAILS=$((CHECK_FAILS+1)); fi
    fi

  elif [ "$SECTION" = "memory" ]; then
    target="${a/#\~/$HOME}"
    src="$HUB_DIR/memory"
    if [ "$MODE" = "--apply" ]; then
      mkdir -p "$target"
      for f in "$src"/*; do
        [ -f "$f" ] && cp "$f" "$target/"
      done
      echo "[memory] 真源 -> ${target}"
      APPLIED=$((APPLIED+1))
    else
      local_ok=1
      for f in "$src"/*; do
        [ -f "$f" ] || continue
        base="$(basename "$f")"
        if ! cmp -s "$f" "$target/$base"; then echo "[memory] ${base} 不同步 ✗"; local_ok=0; fi
      done
      if [ "$local_ok" = 1 ]; then echo "[memory] 同步 OK"; else CHECK_FAILS=$((CHECK_FAILS+1)); fi
    fi
  fi
done < "$MANIFEST"

# ---- 集合核对（仅 --check）：中枢存在、真源却没有的技能 = 未纳管的"第二真源" ----
# 背景：新技能常被直接建在 ~/.agents/skills（中枢），绕过 hub/skills（真源）；
#       这类技能既不受 manifest 分发、也不被上面的逐项校验覆盖 —— 是漂移的源头。
# 2026-09-24 首次执行时发现 8 个此类技能，已全部提升入真源并纳入 manifest。
if [ "$MODE" != "--apply" ]; then
  unmanaged=""
  for d in "$AGENTS_SKILLS"/*/; do
    [ -d "$d" ] || continue
    n="$(basename "$d")"
    case "$n" in _*) continue ;; esac       # 归档/临时目录跳过
    [ -d "$HUB_DIR/skills/$n" ] || unmanaged="$unmanaged $n"
  done
  if [ -n "$unmanaged" ]; then
    echo "[reconcile] 中枢存在但真源缺失（未纳管技能，共 $(echo $unmanaged | wc -w | tr -d ' ') 个）："
    for n in $unmanaged; do echo "        ⚠ $n"; done
    echo "        → 处理：cp -R \"$AGENTS_SKILLS/<name>\" \"$HUB_DIR/skills/<name>\"，并把 <name> 加入 manifest.tsv 的 ---skills--- 段"
    CHECK_FAILS=$((CHECK_FAILS+1))
  fi
fi

if [ "$MODE" = "--apply" ]; then
  echo "完成: ${APPLIED} 项已同步（技能覆盖 ${#SKILL_DIRS[@]} 个工具目录）"
  exit 0
else
  echo "检查完成: ${CHECK_FAILS} 处漂移/缺失"
  exit "$CHECK_FAILS"
fi
