#!/usr/bin/env bash
# =============================================================
# tapd-story.sh — story-agent 侧 TAPD 扩展（补 tapd-api.sh 不覆盖的三块）
#
#   attachments  需求单附件列表（下载链接约 300s 时效，调用方须立即本地化）
#   relations    需求↔测试用例关联（story_tcase）
#   tcases       按 id 批量拉取测试用例（steps/precondition/expectation）
#
# 复用 tapd-api.sh 同一套凭据约定（$HOME/.codex/tapd.env，绝不打印）。
# 只读脚本：无任何写操作，故无 --yes。
#
# ⚠️ 端点验证状态（诚实标注，禁止当已验证使用）：
#   * story/comments 查询：tapd-api.sh 已在生产验证（本脚本不重复实现）
#   * attachments：2026-10-17 首单联调验证通过（entry_type 必须单数 story，复数 stories 报 422）
#   * relations（get_entity_relations）：403 权限拒绝——API 凭据无 relations::get_entity_relations
#     权限，需 TAPD 管理员开通后重测；GET 已改 -G 查询串，状态码显性暴露（不再被 body 参数
#     静默吞成 200 空 body）
#   * tcases：仍未真机验证（依赖 relations 返回 id 后才会被调用）
# 依赖: curl, jq
# =============================================================
set -euo pipefail

ENV_FILE="${TAPD_ENV_FILE:-$HOME/.codex/tapd.env}"
if [ -f "$ENV_FILE" ]; then
  set -a; . "$ENV_FILE" 2>/dev/null || true; set +a
fi

API_BASE="${TAPD_API_BASE_URL:-https://api.tickets.example.com}"
WS="${TAPD_WORKSPACE_ID:-}"
ACCESS_TOKEN="${TAPD_ACCESS_TOKEN:-}"
API_USER="${TAPD_API_USER:-}"
API_PASS="${TAPD_API_PASSWORD:-}"

AUTH_ARGS=()
if [ -n "$ACCESS_TOKEN" ]; then
  AUTH_ARGS=(-H "Authorization: Bearer $ACCESS_TOKEN")
elif [ -n "$API_USER" ] && [ -n "$API_PASS" ]; then
  BASIC="$(printf '%s:%s' "$API_USER" "$API_PASS" | base64)"
  AUTH_ARGS=(-H "Authorization: Basic $BASIC")
else
  echo "错误: 未找到 TAPD 凭据。请在 $ENV_FILE 配置 TAPD_ACCESS_TOKEN 或 TAPD_API_USER/TAPD_API_PASSWORD" >&2
  exit 2
fi

usage() {
  cat <<'EOF'
用法: tapd-story.sh <子命令> [选项]

只读（本脚本全部为只读）:
  attachments <story_id>              需求单附件列表(JSON)
  relations <story_id>                需求↔用例关联 story_tcase(JSON)
  tcases <id...>                      按 id 批量拉测试用例(JSON)

选项:
  --ws <id>    覆盖 workspace_id（优先于 tapd.env）
  --k=v        透传附加查询参数（可多个）
EOF
}

urlencode() { jq -rn --arg v "$1" '$v|@uri'; }

need_ws() {
  if [ -z "$WS" ]; then
    echo "错误: 未设置 TAPD_WORKSPACE_ID（--ws 或 tapd.env）" >&2
    exit 4
  fi
}

req() {
  local method="$1" path="$2"; shift 2
  local gp=()
  [ "$method" = "GET" ] && gp=(-G)   # GET 时参数进查询串；否则 -f 看不到真实状态码（首单联调 2026-10-16：403 被吞成 200 空 body）
  curl -g -sS -f --connect-timeout 10 --max-time 30 \
    "${gp[@]}" "${AUTH_ARGS[@]}" -X "$method" "$@" "$API_BASE/$path" \
    || { echo "TAPD 请求失败: ${method} ${path}（若 404：该端点未真机验证，按脚本头注释联调修正）" >&2; exit 3; }
}

CMD="${1:-}"; shift || true
EXTRA=()
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --ws) WS="$2"; shift 2 ;;
    --k=*) EXTRA+=("--data-urlencode" "${1#--k=}"); shift ;;
    -h|--help) usage; exit 0 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
[ ${#ARGS[@]} -gt 0 ] && set -- "${ARGS[@]}"

case "$CMD" in
  attachments)
    [ $# -eq 1 ] || { usage; exit 1; }
    need_ws
    req GET "attachments" ${EXTRA[@]+"${EXTRA[@]}"} \
      --data-urlencode "workspace_id=$WS" \
      --data-urlencode "entry_type=story" \
      --data-urlencode "entry_id=$1" | jq .
    ;;
  relations)
    [ $# -eq 1 ] || { usage; exit 1; }
    need_ws
    req GET "relations/get_entity_relations" ${EXTRA[@]+"${EXTRA[@]}"} \
      --data-urlencode "workspace_id=$WS" \
      --data-urlencode "entity_type=story_tcase" \
      --data-urlencode "entity_id=$1" | jq .
    ;;
  tcases)
    [ $# -ge 1 ] || { usage; exit 1; }
    need_ws
    IDS="$(IFS=,; echo "$*")"
    req GET "tcases" ${EXTRA[@]+"${EXTRA[@]}"} \
      --data-urlencode "workspace_id=$WS" \
      --data-urlencode "id=$IDS" | jq .
    ;;
  *)
    usage; [ -n "$CMD" ] && echo "错误: 未知子命令 '$CMD'" >&2
    exit 1 ;;
esac
