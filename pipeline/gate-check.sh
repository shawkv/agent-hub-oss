#!/usr/bin/env bash
# gate-check.sh v0.6.1 — 提测门禁（部署版：~/.codex/bin/agent-bridge/gate-check.sh）
# v0.6.1（2026-09-29 自查打穿后收紧）：
#   条件18 判定逻辑收口到**单一真源** pipeline/strategy_contract.{json,py}——此前 gate 与状态机
#          各抄一份"策略→必备字段"（V3 字段名打架：gate 查 user_verify、状态机查 user_verify_plan，
#          同一单两层判定相反）；并新增质量下限（exempt_basis ≥20 字且覆盖 §6.7 四条要点中 ≥3 条、
#          exempt_approved 须体现用户拍板），堵掉 `exempt_basis="四条闭环"` 这类敷衍填写；
#          V4 现要求 capability_probe（与状态机守卫同源）。契约不可用一律 FAIL，禁止 SKIP。
#   条件19 `:covered` 改锚定匹配（后须接 `|` 或串尾）、`not_covered(理由)` 须闭合且 ≥4 字、
#          `note` ≥4 字、类型非数组/串时给准确文案——堵掉 "入口:covered 其实没验过" 混过。
# v0.6（2026-09-29 时效优化 1+2）在 v0.5 的 17 条件上新增：
#   条件18 验证策略一致性：verify_strategy ∈ V1..V4，且与该策略的必备证据自洽
#   条件19 入口覆盖矩阵：entrypoints 非空，未覆盖的入口必须附申报理由
#          （堵「同单第 2 轮」：1084202 首轮只修原生协调器，漏 BatterySwapChannel 通道）
# v0.5（2026-09-25 用户拍板「一次到位+自测」）在 v0.3 的 11 条件上新增：
#   条件12 零回归三查：zero_regression.semantic_boundary / conservation_evidence / gray_list
#   条件13 二犯登记：repeat_offense.detected=true 必须附真实存在的 lesson_path（评分上限79联动）
#   条件14 MR 四件套：commits=expected & changes=expected & merge_status=can_be_merged & tickets_linked
#   条件15 测试租约：emulator_evidence=true 时必须 testpool.lease_id 存在且设备号匹配租约
#   条件16 检索记录：rag.queries 数组非空（P0/P2/P4/验证前至少留有检索痕迹）
#   条件17 车道标记：parallel_evidence=true 时 lane_productions 必须含 laneA 且各产物带 lane 前缀
# 兼容性：新字段缺失 = FAIL（S1 起强制）；旧输入将因此 NO-GO——属预期，促新单用新契约。
# 用法/退出码不变：0=GO 1=NO-GO 2=输入错误。
# 变更纪律：本脚本修改一律人工审查后提交（自举原则）。
# 副本纪律：AI-KB/pipeline/gate-check.sh 须与本文件逐字节一致
#          （tool_index.py sync-check 已挂 mirror，漂移即报警）。

set -u

GATE_VERSION="0.6.1"

INPUT="${1:-}"
if [[ -z "$INPUT" || ! -f "$INPUT" ]]; then
  echo "用法: gate-check.sh <gate-input.json>" >&2
  exit 2
fi

JQ=jq
$JQ -e . "$INPUT" >/dev/null 2>&1 || { echo "输入不是合法 JSON: $INPUT" >&2; exit 2; }

FAILS=0
row() { printf "  [%s] %-14s %-6s %s\n" "$1" "$2" "$3" "$4"; }

echo "=== 门禁汇总 gate-check v${GATE_VERSION} ==="
run_id=$($JQ -r '.run_id // "unknown"' "$INPUT")
ticket=$($JQ -r '.ticket.id // "?"' "$INPUT")
echo "run: $run_id | 工单: TAPD $ticket"
echo

# 1. 根因确认
rc=$($JQ -r '.root_cause // ""' "$INPUT")
if [[ "$rc" == "ROOT_CAUSE_CONFIRMED" ]]; then
  row 1 "根因确认" PASS "$rc"
else
  row 1 "根因确认" FAIL "${rc:-缺失}"; FAILS=$((FAILS+1))
fi

# 2. 验证状态
vs=$($JQ -r '.verify_status // ""' "$INPUT")
if [[ "$vs" == "VERIFIED" ]]; then
  row 2 "验证状态" PASS "$vs"
else
  row 2 "验证状态" FAIL "${vs:-缺失}"; FAILS=$((FAILS+1))
fi

# 3. 五维评分 ≥ 95
if $JQ -e '.score >= 95' "$INPUT" >/dev/null 2>&1; then
  s=$($JQ -r '.score' "$INPUT"); row 3 "评分≥95" PASS "$s/100"
else
  s=$($JQ -r '.score // "缺失"' "$INPUT"); row 3 "评分≥95" FAIL "$s/100"; FAILS=$((FAILS+1))
fi

# 4. Diff 审计
if $JQ -e '.diff_audit.passed == true' "$INPUT" >/dev/null 2>&1; then
  row 4 "Diff审计" PASS "通过"
else
  fd=$($JQ -r '.diff_audit.findings[0] // "未通过/缺失"' "$INPUT")
  row 4 "Diff审计" FAIL "$fd"; FAILS=$((FAILS+1))
fi

# 5. 审查结论（PASS 与 PASS(疑虑) 均放行，疑虑记入账本）
rc5=$($JQ -r '.review.conclusion // ""' "$INPUT")
case "$rc5" in
  PASS)         row 5 "审查结论" PASS "PASS";;
  "PASS(疑虑)") row 5 "审查结论" PASS "PASS(疑虑) → 疑虑记入账本";;
  *)            row 5 "审查结论" FAIL "${rc5:-缺失}"; FAILS=$((FAILS+1));;
esac

# 6. CI + 回归
ci_b=$($JQ -r '.ci.build_green // false' "$INPUT")
ci_r=$($JQ -r '.ci.regression_passed // false' "$INPUT")
if [[ "$ci_b" == "true" && "$ci_r" == "true" ]]; then
  row 6 "CI+回归" PASS "构建绿 回归过"
else
  row 6 "CI+回归" FAIL "build_green=$ci_b regression_passed=$ci_r"; FAILS=$((FAILS+1))
fi

# 7. 文件数 ≤ 3（超出需人工确认）
n=$($JQ -r '.files_changed | length' "$INPUT")
if [[ "$n" -ge 1 && "$n" -le 3 ]]; then
  row 7 "文件数≤3" PASS "$n 个"
else
  row 7 "文件数≤3" FAIL "$n 个（超出上限，需人工确认）"; FAILS=$((FAILS+1))
fi

# 8. 高风险区域白名单（P1–P2 强制；enforce_high_risk 显式为 false 时跳过）
# 注意：jq 的 `//` 会把 false 回退为备选值，必须用 `!= false` 判定（2026-08-20 修复死代码）
enforce=$($JQ -r '.enforce_high_risk != false' "$INPUT")
if [[ "$enforce" == "true" ]]; then
  if ! $JQ -e '.files_changed != null' "$INPUT" >/dev/null 2>&1; then
    row 8 "高风险白名单" SKIP "files_changed 缺失（已由条件7拦截）"
  else
    # 与设计文档 4.4 高风险清单 + module-path-map.md 对齐；不用临时文件（遵守删除红线）
    declare -a HP=(
      'res[^/]*/layout/'                                                  # XML/UI 布局
      '/(component|common|base|constant|widget|helper|models|util)/'      # 公共组件/枚举
      '/(service|repository|net|aop)/'                                    # 服务/网络层（接口时序/异步并发）
      '/view/fragment/(map|homeV2)/'                                      # 地图链路
      '/fence/'                                                           # 围栏
      '(permission|bluetooth|/ble/|camera)'                               # 权限/硬件
      '/flutter/'                                                         # Flutter 桥接
      '(ChannelName|FlutterPageRoute|inspection_router)'                  # 跨端协议
      '(settings\.gradle|build\.gradle|gradle\.properties)'               # 构建配置
    )
    gargs=()
    for p in "${HP[@]}"; do gargs+=(-e "$p"); done
    # 区分「无命中」(grep rc=1) 与「正则错误」(rc=2)：错误必须 FAIL，禁止误判 0 命中放行
    set +e
    hits=$($JQ -r '.files_changed[]' "$INPUT" 2>/dev/null | grep -E "${gargs[@]}" 2>/dev/null)
    grep_rc=$?
    set -e
    if [ "$grep_rc" -eq 2 ]; then
      row 8 "高风险白名单" FAIL "正则执行错误(rc=2)，人工检查正则清单"; FAILS=$((FAILS+1))
    elif [ -z "$hits" ]; then
      row 8 "高风险白名单" PASS "0 命中"
    else
      row 8 "高风险白名单" FAIL "命中: $(echo "$hits" | tr '\n' ' ')"; FAILS=$((FAILS+1))
    fi
  fi
else
  row 8 "高风险白名单" SKIP "enforce_high_risk=false"
fi

# 9. pre-commit 质量门禁无 BLOCKER
if $JQ -e '.precommit.blockers == 0' "$INPUT" >/dev/null 2>&1; then
  row 9 "pre-commit" PASS "0 BLOCKER"
else
  blk=$($JQ -r '.precommit.blockers // "缺失"' "$INPUT")
  row 9 "pre-commit" FAIL "$blk 个 BLOCKER"; FAILS=$((FAILS+1))
fi

# 10. 分支命名合规（线上单必须 android-bugfix-<短ID>/ 或 flutter-bugfix-<短ID>/ 前缀；字段缺失 SKIP 兼容旧输入）
bt=$($JQ -r '.branch.bug_type // ""' "$INPUT")
bn=$($JQ -r '.branch.name // ""' "$INPUT")
if [[ -z "$bn" ]]; then
  row 10 "分支命名" SKIP "branch.name 缺失（旧版输入，建议补齐）"
elif [[ "$bt" != "online" ]]; then
  row 10 "分支命名" SKIP "非线上单（bug_type=${bt:-缺失}）"
elif [[ "$bn" =~ ^(android|flutter)-bugfix-[0-9]+/ ]]; then
  row 10 "分支命名" PASS "$bn"
else
  row 10 "分支命名" FAIL "${bn}（线上单必须 android-bugfix-<短ID>/ 或 flutter-bugfix-<短ID>/ 前缀）"; FAILS=$((FAILS+1))
fi

# 11. lesson 沉淀闭环（返工/意外单必须完成 lesson 规则化；字段缺失 SKIP）
if $JQ -e '.lesson.required == true' "$INPUT" >/dev/null 2>&1; then
  if $JQ -e '.lesson.passed == true' "$INPUT" >/dev/null 2>&1; then
    lp=$($JQ -r '.lesson.path // "?"' "$INPUT")
    row 11 "lesson闭环" PASS "$lp"
  else
    row 11 "lesson闭环" FAIL "返工/意外单未完成 lesson 规则化（V6§9：未落规则不视为会话结束）"
    FAILS=$((FAILS+1))
  fi
else
  row 11 "lesson闭环" SKIP "无返工（lesson.required≠true）"
fi

# 12. 零回归三查（V6.3.0 §4.3）
zb=$($JQ -r '.zero_regression.semantic_boundary // ""' "$INPUT")
cv=$($JQ -r '.zero_regression.conservation_evidence // ""' "$INPUT")
gl=$($JQ -r '.zero_regression.gray_list // ""' "$INPUT")
if [[ -n "$zb" && -n "$cv" && -n "$gl" ]]; then
  row 12 "零回归三查" PASS "边界/守恒/灰色清单齐全"
else
  miss=""
  [[ -z "$zb" ]] && miss="semantic_boundary "
  [[ -z "$cv" ]] && miss="${miss}conservation_evidence "
  [[ -z "$gl" ]] && miss="${miss}gray_list"
  row 12 "零回归三查" FAIL "缺失: ${miss}"; FAILS=$((FAILS+1))
fi

# 13. 二犯登记（V6.3.0 二犯红线）
if [[ "$($JQ -r '.repeat_offense.detected // false' "$INPUT")" == "true" ]]; then
  lp=$($JQ -r '.repeat_offense.lesson_path // ""' "$INPUT")
  if [[ -n "$lp" && -f "$lp" ]]; then
    row 13 "二犯登记" PASS "$lp"
  else
    row 13 "二犯登记" FAIL "二犯未附有效复盘 lesson（评分上限79）"; FAILS=$((FAILS+1))
  fi
else
  row 13 "二犯登记" PASS "无二犯"
fi

# 14. MR 四件套（P8 建 MR 后回读 API 填入）
mc=$($JQ -r '.mr_audit.commits // -1' "$INPUT")
mce=$($JQ -r '.mr_audit.commits_expected // -2' "$INPUT")
mch=$($JQ -r '.mr_audit.changes // -1' "$INPUT")
mche=$($JQ -r '.mr_audit.changes_expected // -2' "$INPUT")
ms=$($JQ -r '.mr_audit.merge_status // ""' "$INPUT")
tl=$($JQ -r '.mr_audit.tickets_linked // false' "$INPUT")
if [[ "$mc" -ge 0 && "$mc" -eq "$mce" && "$mch" -ge 0 && "$mch" -eq "$mche" && "$ms" == "can_be_merged" && "$tl" == "true" ]]; then
  row 14 "MR四件套" PASS "commits ${mc}/${mce} changes ${mch}/${mche} ${ms} 单号已链接"
else
  row 14 "MR四件套" FAIL "commits ${mc}/${mce} changes ${mch}/${mche} ${ms:-缺失} linked=${tl}"; FAILS=$((FAILS+1))
fi

# 15. 测试租约（V6.3.1：模拟器证据必须来自本 run 租约）
emu_used=$($JQ -r '.emulator_evidence // false' "$INPUT")
if [[ "$emu_used" != "true" ]]; then
  row 15 "测试租约" SKIP "无模拟器证据"
else
  lid=$($JQ -r '.testpool.lease_id // ""' "$INPUT")
  ldev=$($JQ -r '.testpool.device // ""' "$INPUT")
  lease_file="$HOME/.testpool/leases/${lid}.json"
  if [[ -z "$lid" || ! -f "$lease_file" ]]; then
    row 15 "测试租约" FAIL "有模拟器证据但无有效租约（绕池私跑）"; FAILS=$((FAILS+1))
  else
    leased_dev=$($JQ -r '.emulator // ""' "$lease_file")
    if [[ -n "$ldev" && "$ldev" == "$leased_dev" ]]; then
      row 15 "测试租约" PASS "${lid} @ ${leased_dev}"
    else
      row 15 "测试租约" FAIL "证据设备 ${ldev:-?} ≠ 租约设备 ${leased_dev}（证据张冠李戴）"; FAILS=$((FAILS+1))
    fi
  fi
fi

# 16. 检索记录（四个强制检索点痕迹）
nq=$($JQ -r '.rag.queries | length // 0' "$INPUT" 2>/dev/null || echo 0)
if [[ "$nq" -ge 1 ]]; then
  row 16 "检索记录" PASS "${nq} 条查询留痕"
else
  row 16 "检索记录" FAIL "无 RAG/账本/app-map 检索记录（未检索先动手=二犯前置违规）"; FAILS=$((FAILS+1))
fi

# 17. 车道标记（并行单证据归属）
par=$($JQ -r '.parallel_evidence // false' "$INPUT")
if [[ "$par" != "true" ]]; then
  row 17 "车道标记" SKIP "串行单"
else
  hasA=$($JQ -r '.lane_productions.laneA // ""' "$INPUT")
  if [[ -n "$hasA" ]]; then
    row 17 "车道标记" PASS "laneA 产物存在"
  else
    row 17 "车道标记" FAIL "并行单缺 laneA 产物（缺道=NO-GO）"; FAILS=$((FAILS+1))
  fi
fi

# 18. 验证策略一致性
# v0.6.1：判定逻辑收口到**单一真源** pipeline/strategy_contract.{json,py}。
# 此前 gate 与状态机各写一份"策略→必备字段"映射 → V3 字段名打架（gate 查 user_verify、
# 状态机查 user_verify_plan，同一单两层判定相反）；且只校验非空 → exempt_basis="四条闭环"
# 这种敷衍串能直接过（2026-09-29 自查实测打穿）。现两层共用同一评估器与质量下限。
SC_PY="${STRATEGY_CONTRACT_PY:-<APP_WORKSPACE>/agent-infra/pipeline/strategy_contract.py}"
if ! command -v python3 >/dev/null 2>&1; then
  row 18 "验证策略" FAIL "python3 不可用，无法评估契约（必须判 FAIL，禁止跳过）"; FAILS=$((FAILS+1))
elif [[ ! -f "$SC_PY" ]]; then
  row 18 "验证策略" FAIL "契约评估器不存在: ${SC_PY}（必须判 FAIL，禁止跳过）"; FAILS=$((FAILS+1))
else
  sc_out="$(python3 "$SC_PY" check --input "$INPUT" 2>&1)"; sc_rc=$?
  if [[ "$sc_rc" -eq 0 ]]; then
    row 18 "验证策略" PASS "$($JQ -r '.verify_strategy // "?"' "$INPUT") 与证据自洽（契约评估器）"
  elif [[ "$sc_rc" -eq 1 ]]; then
    row 18 "验证策略" FAIL "$(printf '%s' "$sc_out" | head -2 | tr '\n' ' ')"; FAILS=$((FAILS+1))
  else
    row 18 "验证策略" FAIL "契约评估器异常 rc=${sc_rc}: $(printf '%s' "$sc_out" | head -1)"; FAILS=$((FAILS+1))
  fi
fi

# 19. 入口覆盖矩阵（堵「同单第 2 轮」：根因确认时未穷举同类入口/通道）
# 兼容三种写法：结构化 [{name,covered,note}] / 紧凑串数组 ["扫码battery-swap:covered"] /
#              单条紧凑串 "入口A:covered|入口B:not_covered(理由)"（state_machine --artifact 口径）
# v0.6.1 收紧（此前被自查打穿两处）：
#   * `:covered` 改为**锚定匹配**（后面必须是 `|` 或串尾）——否则 "入口:covered 其实没验过" 能混过
#   * `not_covered` 的申报理由必须**闭合且 ≥4 字**——否则写个左括号就算"已申报"
#   * `note` 同样要求 ≥4 字；entrypoints 类型非数组/非字符串时给准确文案（不再误报"缺失/为空"）
ep_type=$($JQ -r '(.entrypoints // "null") | type' "$INPUT" 2>/dev/null || echo "null")
case "$ep_type" in
  string) ep=$($JQ -c '.entrypoints | split("|")' "$INPUT") ;;
  array)  ep=$($JQ -c '.entrypoints' "$INPUT") ;;
  *)      ep="[]" ;;
esac
epn=$(printf '%s' "$ep" | $JQ -r 'length')
if [[ "$ep_type" != "string" && "$ep_type" != "array" ]]; then
  row 19 "入口覆盖" FAIL "entrypoints 类型非法（${ep_type}）：须为数组或 | 分隔串"; FAILS=$((FAILS+1))
elif [[ ! "$epn" =~ ^[0-9]+$ || "$epn" -lt 1 ]]; then
  row 19 "入口覆盖" FAIL "entrypoints 为空（须列全部触达入口 × 是否被本次修复覆盖）"; FAILS=$((FAILS+1))
else
  bad=$(printf '%s' "$ep" | $JQ -r '
    [.[]
     | (if type == "object"
        then {name: (.name // "?"),
              ok: ((.covered == true) or (((.note // "") | length) >= 4))}
        else {name: .,
              ok: (test(":covered(\\||$)") or test(":not_covered\\([^)]{4,}\\)"))}
        end)
     | select(.ok | not) | .name] | join(", ")')
  cov=$(printf '%s' "$ep" | $JQ -r '[.[]
     | if type == "object" then (if .covered == true then 1 else empty end)
       else (if test(":covered(\\||$)") then 1 else empty end) end] | length')
  noname=$(printf '%s' "$ep" | $JQ -r '[.[] | select(type == "object")
     | select((.name // "") == "")] | length')
  if [[ -n "$bad" ]]; then
    row 19 "入口覆盖" FAIL "未覆盖/申报不合规: ${bad}（申报理由须闭合且 ≥4 字）"; FAILS=$((FAILS+1))
  elif [[ "$noname" -gt 0 ]]; then
    row 19 "入口覆盖" FAIL "${noname} 个入口缺 name"; FAILS=$((FAILS+1))
  else
    row 19 "入口覆盖" PASS "${cov}/${epn} 已覆盖，其余附合规申报理由"
  fi
fi

echo
tll=$($JQ -r '.trust_level // "TL1"' "$INPUT")
if [[ "$FAILS" -eq 0 ]]; then
  echo "判定: GO"
  echo "闸门引用: 本次放行对应 ${tll} - 放开依据须引用 private/reports/ai-performance-log.md 度量数据"
  echo "账本: 本输出必须写入 private/reports/pipeline-runs/${run_id}/stages.md 阶段5"
  exit 0
else
  echo "判定: NO-GO（$FAILS 项不满足）"
  echo "处理: 修复方补证后重跑；连续 2 次 NO-GO 转人工"
  exit 1
fi
