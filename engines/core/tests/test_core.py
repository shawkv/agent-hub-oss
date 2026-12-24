"""engines/core 共享内核单元测试（零外部依赖，任何 Python 3.10+ 环境可直接运行）。

覆盖：
1. graph_guards: abort_or / approval_or 正常放行与异常短路；
2. llm_client: 平衡括号 JSON 提取（抗思考链/多余花括号/围栏）、主备网关解析、故障自动切换与 wire 记账；
3. verify_contract: 报告新鲜度校验、防旧报告残影、防零断言假绿、退出码一票否决。
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import device_adapter as DA  # noqa: E402
from core import gate_engine as GE   # noqa: E402
from core import graph_guards as GG  # noqa: E402
from core import impact_analyzer as IA  # noqa: E402
from core import llm_client as LC    # noqa: E402
from core import risk_policy as RP   # noqa: E402
from core import shadow_eval as SE   # noqa: E402
from core import verify_contract as VC  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool) -> None:
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


class _EnvCtx:
    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        self.saved = {k: os.environ.get(k) for k in self.kw}
        for k, v in self.kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_graph_guards() -> None:
    fn, pmap = GG.abort_or("version", fallback="report")
    check("abort_or 无 outcome → 进入下一节点", fn({}) == "version")
    check("abort_or 有 ABORTED → 短路 fallback", fn({"outcome": "ABORTED"}) == "report")
    check("abort_or 返回显式 path_map", pmap == {"version": "version", "report": "report"})

    gfn, gpmap = GG.approval_or("gate1", "precheck", fallback="report")
    check("approval_or 获批且无 outcome → 放行", gfn({"approvals": {"gate1": True}}) == "precheck")
    check("approval_or 未获批 → 拦截", gfn({"approvals": {"gate1": False}}) == "report")
    check("approval_or 虽获批但 outcome=ABORTED → 短路",
          gfn({"outcome": "ABORTED", "approvals": {"gate1": True}}) == "report")
    check("approval_or 返回显式 path_map", gpmap == {"precheck": "precheck", "report": "report"})


def test_llm_json_and_failover() -> None:
    # 1. 平衡括号解析（前有思考花括号、后有解释文字、嵌套 JSON）
    noisy = '思考过程：变量 {a} 和 {b} 需核对。\n结果如下：\n{"root_cause_state":"SUSPECTED","meta":{"x":1}}\n备注：{done}'
    val = LC.extract_json_value(noisy, expected=dict)
    check("平衡括号跳过杂讯花括号提取首个合法 JSON 对象",
          val == {"root_cause_state": "SUSPECTED", "meta": {"x": 1}})

    fenced = '说明文字\n```json\n[{"id": 1, "text": "hello"}]\n```\n尾巴 {x}'
    arr = LC.extract_json_value(fenced, expected=list)
    check("优先解析 markdown 围栏内的 JSON 数组", arr == [{"id": 1, "text": "hello"}])

    try:
        LC.extract_json_value("没有 JSON 只有 {not json}", expected=dict)
        check("非法 JSON 显式抛 ValueError", False)
    except ValueError:
        check("非法 JSON 显式抛 ValueError", True)

    # 2. 多供应商解析顺序
    with _EnvCtx(AGENT_LLM_PROVIDERS=None, AGENT_LLM_API_KEY=None,
                 AGENT_LLM_BASE_URL=None, AGENT_LLM_MODEL=None,
                 GLM_API_KEY="k-glm", OPENCODE_API_KEY="k-oc"):
        chain = LC.resolve_providers()
        check("同时配 GLM 与 OpenCode 时自动组成双备链",
              [p.name for p in chain] == ["glm", "opencode"])
        check("OpenCode 端点自动携带 x-opencode-session 头",
              "x-opencode-session" in chain[1].headers)

    # 3. 主网关失败（模拟智谱 1113 余额不足）自动切备选网关 + wire 记账
    p1 = LC.ProviderSpec("glm", "https://glm.example", "k1", "glm-5.3")
    p2 = LC.ProviderSpec("opencode", "https://oc.example", "k2", "deepseek-v4.1-flash")
    calls = []

    def fake_invoker(spec, messages, temperature, max_tokens, extra_body):
        calls.append(spec.name)
        if spec.name == "glm":
            raise RuntimeError("Error code: 429 - 1113 余额不足")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50, total_tokens=150),
        )

    with tempfile.TemporaryDirectory() as td:
        wire = str(Path(td) / "wire.jsonl")
        with _EnvCtx(TEST_CORE_WIRE=wire):
            content, used = LC.chat_with_failover(
                [{"role": "user", "content": "hi"}],
                "unit",
                providers=[p1, p2],
                invoker=fake_invoker,
                wire_env="TEST_CORE_WIRE",
            )
            check("主网关报 1113 自动切换备选网关成功", used.name == "opencode" and calls == ["glm", "opencode"])
            check("返回备选网关正文", json.loads(content) == {"ok": True})
            s = LC.summarize_wire(wire)
            check("wire.jsonl 正确累计 token", s == {"calls": 1, "prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150})


def test_verify_contract() -> None:
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "report.json"
        check("报告不存在 → fresh=False", not VC.is_report_fresh(rp, time.time()))
        rp.write_text("{}", encoding="utf-8")
        old_ns = rp.stat().st_mtime_ns
        check("mtime_ns 未变化（残影旧报告）→ fresh=False",
              not VC.is_report_fresh(rp, time.time(), prev_mtime_ns=old_ns))
        # 模拟新写入（mtime 推进）
        os.utime(rp, (time.time() + 2, time.time() + 2))
        check("新写入报告 → fresh=True",
              VC.is_report_fresh(rp, time.time(), prev_mtime_ns=old_ns))

    v_ok = VC.enforce_verdict({"verdict": "PASS", "tests_passed": 1, "asserts": 2, "fails": 0}, 0, report_fresh=True)
    check("完整新鲜有断言 → PASS", v_ok["verdict"] == "PASS" and not v_ok["guard_reasons"])

    v_zero = VC.enforce_verdict({"verdict": "PASS", "tests_passed": 1, "asserts": 0, "fails": 0}, 0, report_fresh=True)
    check("0 断言 → FAIL(zero_assertions)", v_zero["verdict"] == "FAIL" and "zero_assertions" in v_zero["guard_reasons"])

    v_stale = VC.enforce_verdict({"verdict": "PASS", "tests_passed": 1, "asserts": 3, "fails": 0}, 0, report_fresh=False)
    check("过期报告 → FAIL(stale_or_missing_report)", v_stale["verdict"] == "FAIL" and "stale_or_missing_report" in v_stale["guard_reasons"])


def test_risk_policy() -> None:
    low = RP.assess_risk(
        ["app/src/main/java/com/foo/MineTitle.kt"],
        target_branch="android-bugfix-1081242/fix-title-20261127",
        ops=["diagnose", "unit_test", "commit_draft"],
        trust_level="TL2",
    )
    check("单文件普通业务改动在 TL2 下判定 LOW 且允许草稿提交",
          low["level"] == "LOW" and "commit_draft" in low["auto_allowed_ops"] and not low["requires_human_ops"])

    high = RP.assess_risk(
        ["app/src/main/res/layout/activity_map.xml"],
        target_branch="android-bugfix-1081242/fix-map-20261127",
        ops=["unit_test", "commit_draft"],
        trust_level="TL2",
    )
    check("命中高风险 XML 布局 → HIGH 且写操作必须人工确认",
          high["level"] == "HIGH" and "unit_test" in high["auto_allowed_ops"]
          and "commit_draft" in high["requires_human_ops"])

    crit = RP.assess_risk(
        ["app/src/main/java/com/foo/MineTitle.kt"],
        target_branch="master/android",
        ops=["diagnose", "release_upload"],
        trust_level="TL3",
    )
    check("主分支/发版上传即使在 TL3 也判定 CRITICAL 且强锁人工闸门",
          crit["level"] == "CRITICAL" and "release_upload" in crit["requires_human_ops"])


def test_pair_verification_and_gate_engine() -> None:
    ok_pair = VC.evaluate_pair_verification({
        "bug_id": "1087314",
        "before_evidence_path": "/tmp/before.png",
        "before_verdict": "FAIL",
        "after_evidence_path": "/tmp/after.png",
        "after_verdict": "PASS",
        "same_case_digest": "sha256:abc123",
        "real_env_probe_passed": True,
    })
    check("完整 Before-FAIL / After-PASS + 真实探针 → 通过且无封顶",
          ok_pair["passed"] and ok_pair["score_cap"] is None)

    no_before = VC.evaluate_pair_verification({
        "bug_id": "1087314",
        "before_evidence_path": "",
        "before_verdict": "PASS",
        "after_evidence_path": "/tmp/after.png",
        "after_verdict": "PASS",
        "same_case_digest": "sha256:abc123",
        "real_env_probe_passed": True,
    })
    check("改前未复现(before=PASS) → 拦截且封顶 94",
          not no_before["passed"] and no_before["score_cap"] == 94)

    pure_mock = VC.evaluate_pair_verification({
        "bug_id": "1087314",
        "before_evidence_path": "/tmp/b.log",
        "before_verdict": "FAIL",
        "after_evidence_path": "/tmp/a.log",
        "after_verdict": "PASS",
        "same_case_digest": "sha256:abc123",
        "real_env_probe_passed": False,
    })
    check("纯 Mock 未过真实环境探针 → 拦截且封顶 94",
          not pure_mock["passed"] and "real_env_probe_not_passed" in pure_mock["reasons"])

    gate_go = GE.evaluate_gate({
        "root_cause": "ROOT_CAUSE_CONFIRMED",
        "verify_status": "VERIFIED",
        "score": 97,
        "diff_audit": {"passed": True},
        "review": {"conclusion": "PASS"},
        "ci": {"build_green": True, "regression_passed": True},
        "files_changed": ["app/src/main/java/com/foo/MineTitle.kt"],
        "precommit": {"blockers": 0},
        "entrypoints": ["我的页:covered"],
        "pair_verification": {
            "bug_id": "1087314",
            "before_evidence_path": "/tmp/b.png",
            "before_verdict": "FAIL",
            "after_evidence_path": "/tmp/a.png",
            "after_verdict": "PASS",
            "same_case_digest": "sha256:abc123",
            "real_env_probe_passed": True,
        },
    }, require_pair_verification=True)
    check("gate_engine 全部条件 + 成对复现满足 → GO", gate_go["verdict"] == "GO" and gate_go["fails"] == 0)

    gate_nogo = GE.evaluate_gate({
        "root_cause": "ROOT_CAUSE_CONFIRMED",
        "verify_status": "VERIFIED",
        "score": 97,
        "diff_audit": {"passed": True},
        "review": {"conclusion": "PASS"},
        "ci": {"build_green": True, "regression_passed": True},
        "files_changed": ["app/src/main/java/com/foo/MineTitle.kt"],
        "precommit": {"blockers": 0},
        "entrypoints": ["我的页:covered 其实没验过"],
    }, require_pair_verification=True)
    check("gate_engine 锚定失败(:covered 后有字) + 缺成对复现 → NO-GO(2 fails)",
          gate_nogo["verdict"] == "NO-GO" and gate_nogo["fails"] == 2)


def test_impact_analyzer() -> None:
    ledger = {
        "assets": [
            {"id": "mine-tab", "kind": "native+agent", "status": "active",
             "touchpoints": ["*MineFragment*"]},
            {"id": "ops-perm", "kind": "native+flutter", "status": "active",
             "touchpoints": ["*CarDetailActivity.kt", "*ebike_detail_page.dart"]},
        ]
    }
    res_single = IA.analyze_impact(
        ["app/src/main/java/com/foo/MineFragment.kt"],
        diff_text='+ const val ch = ChannelName.BATTERY_SWAP\n',
        ledger=ledger,
    )
    check("impact_analyzer 精确命中 touchpoint(mine-tab)",
          res_single["recommended_asset_ids"] == ["mine-tab"])
    check("impact_analyzer 检测到单端改 ChannelName 发出跨端警告",
          "BATTERY_SWAP" in res_single["cross_platform_symbols"]
          and len(res_single["cross_platform_warnings"]) == 1)

    res_common = IA.analyze_impact(
        ["modulesCore/common/src/main/java/com/foo/BaseNet.kt"],
        ledger=ledger,
    )
    check("impact_analyzer 命中公共基座自动扩大回归全量 active 资产",
          set(res_common["recommended_asset_ids"]) == {"mine-tab", "ops-perm"})


def test_device_adapter_and_shadow_eval() -> None:
    calls = []

    def fake_runner(cmd, **kw):
        calls.append(cmd)
        if "broadcast" in cmd:
            return SimpleNamespace(returncode=0, stdout="Broadcast completed: result=0", stderr="")
        if "list" in cmd:
            return SimpleNamespace(returncode=0, stdout="iPhone 15 (UDID-123) (Booted)", stderr="")
        return SimpleNamespace(returncode=0, stdout="device", stderr="")

    and_adp = DA.create_adapter(DA.DeviceTarget("android", "emulator-5554", "com.xunce.inspections"), runner=fake_runner)
    ios_adp = DA.create_adapter(DA.DeviceTarget("ios", "UDID-123", "com.xunce.ios"), runner=fake_runner)
    check("AndroidDeviceAdapter preflight & inject_debug_mock 走 payload_b64",
          and_adp.preflight() and and_adp.inject_debug_mock("e30=")
          and any("payload_b64" in c for c in calls))
    check("IosDeviceAdapter preflight & inject_debug_mock 走 DeepLink",
          ios_adp.preflight() and ios_adp.inject_debug_mock("e30=")
          and any("agenthub-debug://mock?payload_b64=e30=" in c for c in calls))

    # shadow_eval 晋级与熔断测试
    good_20 = [{"matched": True, "severe_misjudge": False, "regression_escaped": False} for _ in range(20)]
    up = SE.evaluate_trust_transition(good_20, current_tl="TL1")
    check("shadow_eval 近 20 单一致率 100% → 推荐晋级 TL2",
          up["recommended_tl"] == "TL2" and not up["circuit_broken"])

    escaped = good_20 + [{"matched": False, "severe_misjudge": True, "regression_escaped": True}]
    cb = SE.evaluate_trust_transition(escaped, current_tl="TL2")
    check("shadow_eval 出现 1 次回归逃逸 → 熔断降回 TL1",
          cb["recommended_tl"] == "TL1" and cb["circuit_broken"])


def main() -> int:
    test_graph_guards()
    test_llm_json_and_failover()
    test_verify_contract()
    test_risk_policy()
    test_pair_verification_and_gate_engine()
    test_impact_analyzer()
    test_device_adapter_and_shadow_eval()
    print(f"\n结果: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
