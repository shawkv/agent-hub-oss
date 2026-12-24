"""release-check 判定条件单测（纯离线）。跑法: .venv/bin/python tests/test_checks.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.pipeline import checks  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


# ---- 首传灰度红线 ----
ok, msg = checks.c_first_upload_not_completed({"upload": {"mode": "dry-run"}})
check("dry-run 模式不涉及终态直接通过", ok)
ok, msg = checks.c_first_upload_not_completed(
    {"upload": {"mode": "upload", "receipt": "track=inProgress fraction=0.9"}})
check("inProgress 回执通过", ok)
ok, msg = checks.c_first_upload_not_completed(
    {"upload": {"mode": "upload", "receipt": "track=completed"},
     "phase_results": {"p4": {"output_tail": "released to completed"}}})
check("首传 completed 且无 inProgress → 红线拦截", not ok)

# ---- 双语 notes ----
ok, _ = checks.c_notes_bilingual({"upload": {"notes": {"mn-MN": "монгол", "en-US": "weekly"}}})
check("双语文案齐备通过", ok)
ok, _ = checks.c_notes_bilingual({"upload": {"notes": {"mn-MN": "", "en-US": "weekly"}}})
check("缺蒙文 → 拦截", not ok)

# ---- 新鲜度/授权 ----
ok, _ = checks.c_force_approved({"freshness_blocked": False})
check("无阻断直接通过", ok)
ok, _ = checks.c_force_approved({"freshness_blocked": True, "force_approved": False})
check("阻断未放行 → 拦截", not ok)
ok, _ = checks.c_upload_authorized({"approvals": {}})
check("闸门②未签发 → 拦截", not ok)

# ---- 客户线 confirmed（replay fixture 路径）----
ok, _ = checks.c_lines_confirmed({"mode": "replay", "release": {"lines": ["ub", "eco"]},
                                  "replay": {"lines_confirmed": {"ub": True, "eco": True}}})
check("replay fixture 全 confirmed → 通过", ok)
ok, msg = checks.c_lines_confirmed({"mode": "replay", "release": {"lines": ["ub", "tenant-a"]},
                                    "replay": {"lines_confirmed": {"ub": True}}})
check("未确认客户线 → 拦截并点名", not ok and "tenant-a" in msg)

# ---- R4 产物防串包 & Debug 后门防泄露 ----
ok, _ = checks.c_artifacts_unique_sha256({
    "release": {"lines": ["ub", "eco"]},
    "artifacts": [{"path": "ub.aab", "sha256": "aaa111"}, {"path": "eco.aab", "sha256": "bbb222"}],
})
check("双客户线产物 sha256 互异 → 通过", ok)
ok, msg = checks.c_artifacts_unique_sha256({
    "release": {"lines": ["ub", "eco"]},
    "artifacts": [{"path": "ub.aab", "sha256": "same999"}, {"path": "eco.aab", "sha256": "same999"}],
})
check("双客户线产物 sha256 相同（串包）→ 红线拦截", not ok and "串包" in msg)
ok, _ = checks.c_artifacts_unique_sha256({"release": {"lines": ["ub"]}, "artifacts": []})
check("产物清单为空 → 拦截", not ok)

ok, _ = checks.c_no_debug_backdoor({"phase_results": {"p3": {"output_tail": "release signed ok"}}})
check("发版无 Debug 后门残留 → 通过", ok)
ok, msg = checks.c_no_debug_backdoor({
    "phase_results": {"p3": {"output_tail": "found E2eDebugMockReceiver in apk"}},
})
check("发版检出 E2eDebugMockReceiver → 红线拦截", not ok and "E2eDebugMockReceiver" in msg)

# ---- 注册表完整性（方案 §8 保留清单映射）----
for name in ("lines_confirmed", "first_upload_not_completed", "notes_bilingual",
             "force_approved", "upload_authorized", "artifacts_unique_sha256", "no_debug_backdoor"):
    check(f"checks 注册表含 {name}", name in checks.CHECKS)

print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
