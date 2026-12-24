"""qa-agent Phase 0 + Phase 1 单元测试与正负对照验证。"""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from unittest import mock

from src import bridge
from src.canary import run_all_canaries
from src.dingtalk_exec import apply_sheet_plan
from src.dingtalk_sheet import CellWriteOp, build_sheet_plan, validate_writeback_ops
from src.evidence import (
    build_evidence_manifest,
    check_git_diff_clean_of_mock,
    enforce_verdict,
    evaluate_pair_verification,
    isolated_git_env,
)
from src.fix_loop import FixLoopInput, decide_fix_loop_action
from src.hunters import (
    hunt_boundary_risks,
    hunt_cache_key_sources,
    hunt_cjk_hardcode,
    hunt_model_symmetry,
    hunt_route_alias,
)
from src.memory import QAMemory
from src.mitm_addon import DELETE_SENTINEL, QAMockAddon, apply_dot_patch
from src.mock_triage import classify_case
from src import ios_simulator as ios


class TestQAMemoryAndHunters(unittest.TestCase):
    def test_memory_seed_and_cjk_query(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mem = QAMemory(Path(td) / "qa.db")
            try:
                first = mem.seed()
                self.assertGreaterEqual(first["routes"], 2)
                self.assertGreaterEqual(first["rules"], 7)
                second = mem.seed()
                self.assertEqual(second["routes"], 0)
                self.assertEqual(second["rules"], 0)
                mem.record_escape(
                    app_id="sample-app-overseas",
                    symptom="德顿语标签大字体折行贴边",
                    why_agent_missed="未检查 1.3x 缩放下左右间距",
                    tapd_id="1294154",
                )
                res = mem.query("德顿语")
                self.assertEqual(len(res["bug_escapes"]), 1)
                self.assertEqual(res["bug_escapes"][0]["tapd_id"], "1294154")
            finally:
                mem.close()

    def test_o1_two_step_route_and_o2_o4_o5_positive_controls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rdir = root / "lib/app/navigation"
            rdir.mkdir(parents=True)
            (rdir / "inspection_router.dart").write_text(
                "static const String vehicleInfo = '/vehicle_info';\n"
                "case vehicleInfo:\n  return EbikeInfoDetailPage(arguments: args);\n",
                encoding="utf-8",
            )
            f1 = hunt_route_alias(root, "/vehicle_info")
            self.assertTrue(any("EbikeInfoDetailPage" in x.title for x in f1))

            ios_m = root / "Model"
            ios_m.mkdir()
            (ios_m / "EbikeDeviceInfo.swift").write_text(
                "class EbikeDeviceInfo { var version: String! }", encoding="utf-8"
            )
            f2 = hunt_model_symmetry("simCardNumber", ios_root=root)
            self.assertTrue(any(x.severity == "P0" and "simCardNumber" in x.title for x in f2))

            page = root / "sample_page.dart"
            page.write_text(
                "String _str(dynamic value) {\n  final s = value?.toString() ?? '';\n  return s.isNotEmpty ? s : '--';\n}\n"
                "final short = name.substring(0, 4);\n"
                "final tip = '加载失败';\n",
                encoding="utf-8",
            )
            f4 = hunt_boundary_risks([page])
            self.assertTrue(any("trim()" in x.title for x in f4))
            self.assertTrue(any("截断" in x.title for x in f4))
            f5 = hunt_cjk_hardcode([page])
            self.assertTrue(any("加载失败" in x.title for x in f5))


class TestPhase1MockAndEvidence(unittest.TestCase):
    def test_mock_triage_tiers(self) -> None:
        sample32 = "8986" + "0123" * 7
        self.assertEqual(
            classify_case({"case_id": "TC-003", "title": "56位超长卡号", "precondition": sample32})["tier"],
            "T1_NETWORK_MOCK",
        )
        self.assertEqual(
            classify_case({"case_id": "TC-009", "title": "中控首次上报SIM", "precondition": ""})["tier"],
            "NON_APP_CHAIN",
        )
        self.assertEqual(
            classify_case({"case_id": "TC-001", "title": "基础车辆列表进入详情", "precondition": "已绑定"})["tier"],
            "T0_REAL_ENV",
        )

    def test_mitm_addon_patch_delete_and_circuit_breaker(self) -> None:
        payload = {"code": 0, "data": {"carId": "8025", "simCardNumber": "123"}}
        touched = apply_dot_patch(payload, {"data.simCardNumber": "000012332112"})
        self.assertEqual(payload["data"]["simCardNumber"], "000012332112")
        self.assertEqual(touched, ["=data.simCardNumber"])

        apply_dot_patch(payload, {"data.simCardNumber": DELETE_SENTINEL})
        self.assertNotIn("simCardNumber", payload["data"])

        with tempfile.TemporaryDirectory() as td:
            rules = Path(td) / "rules.json"
            log = Path(td) / "hits.jsonl"
            rules.write_text(
                json.dumps(
                    {
                        "rules": [
                            {
                                "id": "r1",
                                "enabled": True,
                                "endpoint": "/business/paas/device/detail",
                                "method": "POST",
                                "max_hits": 1,
                                "patch": {"data.simCardNumber": "9"},
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            addon = QAMockAddon(rules, log)
            try:
                body1, rid1, _ = addon.mutate_response(
                    method="POST",
                    path="/business/paas/device/detail",
                    body_text='{"data":{"carId":"1"}}',
                )
                self.assertEqual(rid1, "r1")
                self.assertEqual(json.loads(body1 or "{}")["data"]["simCardNumber"], "9")
                # Hit limit circuit breaker: second call must pass through unmutated and log exhausted event
                body2, rid2, _ = addon.mutate_response(
                    method="POST",
                    path="/business/paas/device/detail",
                    body_text='{"data":{"carId":"1"}}',
                )
                self.assertIsNone(body2)
                self.assertIsNone(rid2)
            finally:
                addon.close()
            events = [json.loads(ln)["event"] for ln in log.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(events, ["hit", "exhausted"])

    def test_evidence_manifest_and_verify_contract_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td)
            (ev / "after.png").write_bytes(b"fake-png-bytes")
            (ev / "detail.json").write_text('{"simCardNumber":"9"}', encoding="utf-8")
            m = build_evidence_manifest(ev, tapd_id="1294154", git_sha="abc123", mock_tier="REAL_UI_DATA_MOCK")
            self.assertEqual(m["file_count"], 2)
            self.assertTrue((ev / "evidence_manifest.json").is_file())

        # Zero-assertion guard reused from engines/core/verify_contract.py
        v = enforce_verdict(
            {"verdict": "PASS", "tests_passed": 0, "fails": 0, "asserts": 0},
            returncode=0,
            report_fresh=True,
        )
        self.assertNotEqual(v.get("verdict"), "PASS")
        self.assertIn("zero_tests_passed", v.get("guard_reasons", []))
        self.assertIn("zero_assertions", v.get("guard_reasons", []))
        pv = evaluate_pair_verification(
            {
                "bug_id": "1294154",
                "before_evidence_path": "b.png",
                "before_verdict": "FAIL",
                "after_evidence_path": "a.png",
                "after_verdict": "PASS",
                "same_case_digest": "sha256-same",
                "real_env_probe_passed": True,
            }
        )
        self.assertTrue(pv["passed"])

    def test_check_git_diff_clean_of_mock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            env = isolated_git_env()
            subprocess.check_call(["git", "init", "-q"], cwd=repo, env=env)
            subprocess.check_call(["git", "config", "user.email", "t@example.com"], cwd=repo, env=env)
            subprocess.check_call(["git", "config", "user.name", "t"], cwd=repo, env=env)
            f = repo / "App.kt"
            f.write_text("class App {}\n", encoding="utf-8")
            subprocess.check_call(["git", "add", "App.kt"], cwd=repo, env=env)
            subprocess.check_call(["git", "commit", "-q", "-m", "init"], cwd=repo, env=env)

            # Clean change
            f.write_text("class App { val ok = true }\n", encoding="utf-8")
            self.assertTrue(check_git_diff_clean_of_mock(repo)["clean"])

            # Dirty mock residue must be blocked
            f.write_text("class App { val r = E2eDebugMockReceiver() }\n", encoding="utf-8")
            res = check_git_diff_clean_of_mock(repo)
            self.assertFalse(res["clean"])
            self.assertEqual(res["hits"][0]["rule"], "debug_mock_receiver")

            # Revert tracked change, add untracked mock file -> must still be blocked
            f.write_text("class App { val ok = true }\n", encoding="utf-8")
            mock_file = repo / "debug_mock_helper.kt"
            mock_file.write_text("val forceMock = true\n", encoding="utf-8")
            res_u = check_git_diff_clean_of_mock(repo)
            self.assertFalse(res_u["clean"])
            self.assertGreaterEqual(res_u["hit_count"], 1)


class TestPhase2DingTalkAndCanary(unittest.TestCase):
    def test_dingtalk_writeback_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            img = d / "smoke1.png"
            img.write_bytes(b"real-bytes")
            manifest = d / "evidence_manifest.json"
            build_evidence_manifest(d, tapd_id="1294154", git_sha="abc", out_path=manifest)

            # Happy path
            good = build_sheet_plan(
                [
                    {"cell": "M2", "kind": "image", "value": str(img), "clear_before_paste": True},
                    {"cell": "N2", "kind": "text", "value": "真机 Mock 12位完整显示"},
                ],
                doc_node_id="YQBnd5Ex",
                manifest_path=manifest,
            )
            self.assertTrue(good["validation"]["ok"])

            # Tampered image SHA256 must fail
            img.write_bytes(b"tampered-bytes")
            bad_sha = validate_writeback_ops(
                [CellWriteOp("M2", "image", str(img))],
                manifest_path=manifest,
            )
            self.assertFalse(bad_sha["ok"])
            self.assertTrue(any("SHA256" in e for e in bad_sha["errors"]))

            # Protected column + missing watermark + double image must fail
            bad = validate_writeback_ops(
                [
                    CellWriteOp("K2", "text", "覆盖负责人"),
                    CellWriteOp("N2", "text", "无来源说明"),
                    CellWriteOp("M4", "image", str(img), clear_before_paste=False),
                    CellWriteOp("M4", "image", str(img), clear_before_paste=True),
                ]
            )
            self.assertFalse(bad["ok"])
            self.assertGreaterEqual(len(bad["errors"]), 4)

    def test_canary_benchmark_100_percent(self) -> None:
        report = run_all_canaries()
        self.assertGreaterEqual(report["total"], 24)
        self.assertTrue(report["threshold_met"])
        self.assertEqual(report["detected"], report["total"], json.dumps(report, ensure_ascii=False))

    def test_dingtalk_exec_dry_run_and_rejects_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            img = d / "s1.png"
            img.write_bytes(b"ok")
            good = build_sheet_plan(
                [{"cell": "M2", "kind": "image", "value": str(img)}],
                doc_node_id="NODE1",
            )
            res = apply_sheet_plan(good, verify_png=d / "v.png", dry_run=True)
            self.assertEqual(res["mode"], "dry-run")
            self.assertTrue(res["ok"])
            self.assertTrue(any("clear_before_paste=True" in s for s in res["steps"]))

            bad = build_sheet_plan(
                [{"cell": "L2", "kind": "text", "value": "测试通过"}],
                doc_node_id="NODE1",
            )
            with self.assertRaises(ValueError):
                apply_sheet_plan(bad, verify_png=d / "v.png", dry_run=True)


class TestPhase3FixLoop(unittest.TestCase):
    def test_all_fix_loop_routes(self) -> None:
        base = dict(
            bug_id="1294154",
            round_num=0,
            bug_class="A",
            files_changed=1,
            touches_shared_component=False,
            frozen_assertion_digest="sha-a",
            current_assertion_digest="sha-a",
            mock_diff_clean=True,
        )
        self.assertEqual(decide_fix_loop_action(FixLoopInput(**base))["action"], "AUTO_FIX_A")
        self.assertEqual(
            decide_fix_loop_action(FixLoopInput(**{**base, "current_assertion_digest": "sha-b"}))["action"],
            "BLOCK_ASSERTION_DRIFT",
        )
        self.assertEqual(
            decide_fix_loop_action(FixLoopInput(**{**base, "mock_diff_clean": False}))["action"],
            "BLOCK_MOCK_RESIDUE",
        )
        self.assertEqual(
            decide_fix_loop_action(FixLoopInput(**{**base, "bug_class": "B"}))["action"],
            "HUMAN_GATE_REQUIRED",
        )
        self.assertEqual(
            decide_fix_loop_action(FixLoopInput(**{**base, "files_changed": 4}))["action"],
            "HUMAN_GATE_REQUIRED",
        )
        self.assertEqual(
            decide_fix_loop_action(FixLoopInput(**{**base, "touches_shared_component": True}))["action"],
            "HUMAN_GATE_REQUIRED",
        )
        self.assertEqual(
            decide_fix_loop_action(FixLoopInput(**{**base, "round_num": 3}))["action"],
            "STOP_BUDGET_EXHAUSTED",
        )
        verified = decide_fix_loop_action(
            FixLoopInput(
                **{
                    **base,
                    "pair_record": {
                        "bug_id": "1294154",
                        "before_evidence_path": "before.png",
                        "before_verdict": "FAIL",
                        "after_evidence_path": "after.png",
                        "after_verdict": "PASS",
                        "same_case_digest": "sha-a",
                        "real_env_probe_passed": True,
                    },
                }
            )
        )
        self.assertEqual(verified["action"], "VERIFIED")

    def test_bridge_dispatch_and_story_verify(self) -> None:
        base = dict(
            bug_id="1081242",
            round_num=0,
            bug_class="A",
            files_changed=1,
            touches_shared_component=False,
            frozen_assertion_digest="sha-x",
            current_assertion_digest="sha-x",
            mock_diff_clean=True,
        )
        # B-class must NOT invoke subprocess
        with mock.patch.object(bridge, "_RUN") as fake_run:
            blocked = bridge.dispatch_bugfix(
                FixLoopInput(**{**base, "bug_class": "B"}),
                dry_run=False,
            )
            self.assertFalse(blocked["dispatched"])
            self.assertEqual(blocked["exit_code"], 30)
            fake_run.assert_not_called()

        # A-class dry-run prepares exact bugfix-agent command
        dry = bridge.dispatch_bugfix(
            FixLoopInput(**base),
            replay_path="replays/1081242.json",
            dry_run=True,
        )
        self.assertEqual(dry["mode"], "dry-run")
        self.assertIn("src.pipeline.run", dry["cmd"])
        self.assertIn("--replay", dry["cmd"])

        # A-class apply forwards bugfix-agent interrupt exit code 30
        fake_proc = subprocess.CompletedProcess(args=[], returncode=30, stdout="interrupt", stderr="")
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / "1081242.json"
            rp.write_text("{}", encoding="utf-8")
            with mock.patch.object(bridge, "_RUN", return_value=fake_proc) as fake_run:
                live = bridge.dispatch_bugfix(
                    FixLoopInput(**base),
                    replay_path=str(rp),
                    dry_run=False,
                )
                self.assertTrue(live["dispatched"])
                self.assertEqual(live["exit_code"], 30)
                fake_run.assert_called_once()

        # story-agent e2e_verify: UNCOVERED must be ok=False, VERIFIED must be ok=True
        uncovered_proc = subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout=json.dumps({"status": "UNCOVERED", "verdict": "EMPTY", "asserts": 0}),
            stderr="",
        )
        with mock.patch.object(bridge, "_RUN", return_value=uncovered_proc):
            u = bridge.run_story_e2e(files=["a.dart"])
            self.assertFalse(u["ok"])
            self.assertEqual(u["status"], "UNCOVERED")

        verified_proc = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps({"status": "VERIFIED", "verdict": "PASS", "asserts": 3}),
            stderr="",
        )
        with mock.patch.object(bridge, "_RUN", return_value=verified_proc):
            v = bridge.run_story_e2e(files=["a.dart"])
            self.assertTrue(v["ok"])
            self.assertEqual(v["status"], "VERIFIED")


class TestIOSSimulator(unittest.TestCase):
    def test_config_paths_and_target_build_commands(self) -> None:
        cfg = ios.IOSSimConfig(
            worktree="/tmp/demo-ios",
            project_subdir="iOS/inspections",
            xcode_project="inspections",
            scheme="saas",
            target="saas",
            bundle_id="com.example.demo",
            simulator_udid="SIM-UDID-001",
        )
        self.assertTrue(str(cfg.project_dir).endswith("iOS/inspections"))
        self.assertEqual(cfg.xcode_project, "inspections")
        self.assertEqual(cfg.scheme, "saas")
        self.assertEqual(cfg.target, "saas")
        self.assertEqual(cfg.bundle_id, "com.example.demo")

        cmds = ios.target_build_commands(cfg, build_pods=True)
        self.assertEqual(len(cmds), 2)
        self.assertIn("Pods.xcodeproj", " ".join(cmds[0]))
        self.assertIn("-alltargets", cmds[0])
        self.assertIn("-target", cmds[1])
        self.assertIn("saas", cmds[1])
        self.assertIn("ARCHS=arm64", cmds[1])
        self.assertIn("EXCLUDED_ARCHS[sdk=iphonesimulator*]=", cmds[1])
        # 模拟器也必须 ad-hoc 签名（含 entitlements），否则 KeychainItemWrapper 会崩溃
        self.assertIn("CODE_SIGNING_ALLOWED=YES", cmds[1])
        self.assertIn("CODE_SIGN_IDENTITY=-", cmds[1])

        ws = ios.workspace_build_commands(cfg)
        self.assertEqual(len(ws), 1)
        self.assertIn("-workspace", ws[0])
        self.assertIn("inspections.xcworkspace", " ".join(ws[0]))
        self.assertIn("-scheme", ws[0])
        self.assertIn("saas", ws[0])
        self.assertIn(f"platform=iOS Simulator,id={cfg.simulator_udid}", ws[0])

    def test_find_device_and_agent_device_args(self) -> None:
        data = {
            "devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-18-3": [
                    {"udid": "A1", "name": "XAMapTest", "state": "Shutdown"}
                ]
            }
        }
        dev = ios.find_device(data, udid="A1")
        self.assertIsNotNone(dev)
        self.assertEqual(dev["state"], "Shutdown")
        self.assertIsNone(ios.find_device(data, udid="missing"))

        cfg = ios.IOSSimConfig()
        argv = ios.agent_device_args(cfg, ["snapshot", "-i"])
        self.assertEqual(argv[:4], ["node", cfg.agent_device_bin, "snapshot", "-i"])
        self.assertIn("--platform", argv)
        self.assertIn("ios", argv)
        self.assertIn("--udid", argv)
        self.assertIn(cfg.simulator_udid, argv)
        self.assertEqual(argv[-1], "--json")

    def test_ensure_booted_boots_shutdown_device_once(self) -> None:
        state = {"booted": False}

        def fake_run(cmd, **kwargs):
            if "list" in cmd:
                dev_state = "Booted" if state["booted"] else "Shutdown"
                payload = json.dumps(
                    {
                        "devices": {
                            "com.apple.CoreSimulator.SimRuntime.iOS-18-3": [
                                {"udid": "A1", "name": "XAMapTest", "state": dev_state}
                            ]
                        }
                    }
                )
                return subprocess.CompletedProcess(cmd, 0, payload, "")
            if "boot" in cmd and "bootstatus" not in cmd:
                state["booted"] = True
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "bootstatus" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        cfg = ios.IOSSimConfig(simulator_udid="A1")
        first = ios.ensure_booted(cfg, runner=fake_run)
        self.assertTrue(first["ok"])
        self.assertTrue(first["booted_now"])
        second = ios.ensure_booted(cfg, runner=fake_run)
        self.assertTrue(second["ok"])
        self.assertFalse(second["booted_now"])

    def test_install_launch_screenshot_with_fake_runner(self) -> None:
        cfg = ios.IOSSimConfig(simulator_udid="A1")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shots" / "home.png"

            def fake_run(cmd, **kwargs):
                if "screenshot" in cmd:
                    out.write_bytes(b"png")
                if "launch" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, "12345\n", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            shot = ios.screenshot(cfg, out, runner=fake_run)
            self.assertTrue(shot["ok"])
            self.assertEqual(shot["bytes"], 3)
            launched = ios.launch_app(cfg, runner=fake_run)
            self.assertTrue(launched["ok"])
            self.assertEqual(launched["pid"], "12345")
            inst = ios.install_app(cfg, runner=fake_run)
            self.assertTrue(inst["ok"])

    def test_run_flow_skips_after_failure_and_writes_log(self) -> None:
        cfg = ios.IOSSimConfig(simulator_udid="A1")
        with tempfile.TemporaryDirectory() as td:
            calls = []

            def fake_agent(cfg_, args, **kwargs):
                calls.append(list(args))
                return {"ok": False, "cmd": ["node"], "returncode": 1, "stdout": "", "stderr": "boom"}

            with mock.patch.object(ios, "agent_device", side_effect=fake_agent):
                report = ios.run_flow(
                    cfg,
                    [
                        {"action": "agent", "args": ["snapshot", "-i"]},
                        {"action": "screenshot", "name": "never.png"},
                    ],
                    out_dir=td,
                )
            self.assertFalse(report["ok"])
            self.assertEqual(calls, [["snapshot", "-i"]])
            self.assertTrue((Path(td) / "ios-flow.json").is_file())
            self.assertTrue(report["steps"][1].get("skipped"))

    def test_run_flow_screenshot_and_note(self) -> None:
        cfg = ios.IOSSimConfig(simulator_udid="A1")
        with tempfile.TemporaryDirectory() as td:
            def fake_shot(cfg_, path, **kwargs):
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_bytes(b"x")
                return {"ok": True, "path": str(path), "bytes": 1}

            with mock.patch.object(ios, "screenshot", side_effect=fake_shot):
                report = ios.run_flow(
                    cfg,
                    [
                        {"action": "note", "text": "step"},
                        {"action": "screenshot", "name": "shot.png"},
                    ],
                    out_dir=td,
                )
            self.assertTrue(report["ok"])
            self.assertTrue((Path(td) / "shot.png").is_file())

    def test_hardened_fail_closed_safeguards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1. Hunters: O3 asymmetry, missing root UNVERIFIABLE, nested braces O4, block comment O5
            self.assertEqual(hunt_route_alias(root / "missing", "/x")[0].severity, "UNVERIFIABLE")
            dart_dir = root / "dart"
            dart_dir.mkdir()
            p = dart_dir / "sample.dart"
            p.write_text(
                "/* 中文块注释 */\n"
                "String _str(dynamic v) {\n"
                "  if (v == null) { return '--'; }\n"
                "  final s = v.toString();\n"
                "  return s.isNotEmpty ? s : '--';\n"
                "}\n"
                "final n = int.parse(raw);\n"
                "final a = '提示一'; final b = '提示二';\n"
                "final c = prefs.setString('tenant_cache_key', '1');\n",
                encoding="utf-8",
            )
            f4 = hunt_boundary_risks([p])
            self.assertTrue(any("trim()" in f.title for f in f4))
            self.assertTrue(any("int.parse" in f.title for f in f4))
            f5 = hunt_cjk_hardcode([p])
            self.assertEqual(len(f5), 2)
            f3 = hunt_cache_key_sources("tenant_cache_key", [dart_dir])
            self.assertTrue(any(f.severity == "P1" and "仅发现写入方" in f.title for f in f3))

            # 2. Mock triage: unsupported fault tags do NOT emit bogus null patch rule
            d500 = classify_case({"case_id": "TC-500", "title": "接口500异常提示"})
            self.assertFalse(d500["supported_by_mitm_addon"])
            self.assertFalse(d500["can_fast_mock"])

            # 3. mitm_addon: non-dict path raises TypeError, exhausted rule logged
            with self.assertRaises(TypeError):
                apply_dot_patch({"data": ["item0"]}, {"data.name": "x"})
            rf = root / "rules.json"
            lf = root / "hits.jsonl"
            rf.write_text(
                json.dumps({"rules": [{"id": "r1", "enabled": True, "endpoint": "/api", "method": "POST", "max_hits": 1, "patch": {"data.k": "v"}}]}),
                encoding="utf-8",
            )
            addon = QAMockAddon(rf, lf)
            try:
                addon.mutate_response(method="POST", path="/api", body_text='{"data":{}}')
                addon.mutate_response(method="POST", path="/api", body_text='{"data":{}}')
                summary = addon.summary()
                self.assertEqual(summary["exhausted_rules"], ["r1"])
                self.assertIn("exhausted", lf.read_text(encoding="utf-8"))
            finally:
                addon.close()

            # 4. Fix loop: invalid pair_record with after_verdict=PASS blocked + reasons preserved
            bad_pair = decide_fix_loop_action(
                FixLoopInput(
                    bug_id="1",
                    round_num=0,
                    bug_class="A",
                    files_changed=1,
                    touches_shared_component=False,
                    frozen_assertion_digest="sha-a",
                    current_assertion_digest="sha-a",
                    pair_record={
                        "bug_id": "1",
                        "before_evidence_path": "same.png",
                        "before_verdict": "FAIL",
                        "after_evidence_path": "same.png",
                        "after_verdict": "PASS",
                        "same_case_digest": "sha-a",
                        "real_env_probe_passed": True,
                    },
                )
            )
            self.assertEqual(bad_pair["action"], "BLOCK_INVALID_PAIR_EVIDENCE")
            self.assertIn("before_and_after_evidence_path_identical", bad_pair["pair_reasons"])

            # 5. DingTalk guard: mock manifest cannot pass with pure REAL_ENV remark + unlisted image blocked
            ev = root / "ev"
            ev.mkdir()
            img1 = ev / "ok.png"
            img1.write_bytes(b"ok")
            img_unlisted = root / "mystery.png"
            img_unlisted.write_bytes(b"mystery")
            mf = ev / "evidence_manifest.json"
            build_evidence_manifest(ev, tapd_id="1", git_sha="abc", mock_tier="REAL_UI_DATA_MOCK", out_path=mf)
            bad_dt = validate_writeback_ops(
                [
                    CellWriteOp("M2", "image", str(img_unlisted)),
                    CellWriteOp("N2", "text", "真实环境通过"),
                ],
                manifest_path=mf,
            )
            self.assertFalse(bad_dt["ok"])
            self.assertTrue(any("未在 evidence_manifest.json" in e for e in bad_dt["errors"]))
            self.assertTrue(any("Mock" in e for e in bad_dt["errors"]))

            # 6. iOS: agent_device honors JSON error even on rc=0; run_flow require_assertions & crash detection
            cfg = ios.IOSSimConfig(simulator_udid="A1")
            err_runner = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, '{"ok": false, "error": "not found"}', "")
            self.assertFalse(ios.agent_device(cfg, ["snapshot", "-i"], runner=err_runner)["ok"])

            crash_dir = root / "crashes"
            crash_dir.mkdir()
            flow_out = root / "flow"
            no_assert = ios.run_flow(cfg, [{"action": "note", "text": "only note"}], out_dir=flow_out, require_assertions=True, crash_dir=crash_dir)
            self.assertEqual(no_assert["verdict"], "UNVERIFIABLE")
            self.assertFalse(no_assert["ok"])

            # 7. iOS cleanup dry-run vs apply protects active app & business-repo-moved
            art_root = root / "ios-verify"
            (art_root / "tmp-patch-old").mkdir(parents=True)
            (art_root / "tmp-patch-old" / "a.o").write_bytes(b"1234")
            (art_root / "business-repo-moved").mkdir(parents=True)
            (art_root / "artifacts" / "saas.app").mkdir(parents=True)
            (art_root / "artifacts" / "saas.before-1").mkdir(parents=True)
            (art_root / "artifacts" / "saas.before-2").mkdir(parents=True)
            dry = ios.cleanup_temp_artifacts(art_root, keep_apps=1, apply=False)
            self.assertEqual(dry["mode"], "dry-run")
            self.assertEqual(dry["removed_count"], 0)
            self.assertEqual(dry["candidate_count"], 2)  # tmp-patch-old + 1 stale backup
            self.assertEqual(len(dry["manual_review"]), 1)
            applied = ios.cleanup_temp_artifacts(art_root, keep_apps=1, apply=True)
            self.assertEqual(applied["removed_count"], 2)
            self.assertTrue((art_root / "artifacts" / "saas.app").is_dir())
            self.assertTrue((art_root / "business-repo-moved").is_dir())
            self.assertFalse((art_root / "tmp-patch-old").exists())

            # 8. iOS set_app_preferences refuses silent global defaults write when plist missing
            no_plist_runner = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "not found")
            self.assertFalse(ios.set_app_preferences(cfg, ["AppLanguage=en"], runner=no_plist_runner)["ok"])

            # 9. Bridge timeout handling returns structured exit_code=124
            with mock.patch.object(bridge, "_RUN", side_effect=subprocess.TimeoutExpired(cmd=["x"], timeout=1)):
                t_res = bridge.run_story_e2e(files=["a.dart"], timeout=1)
                self.assertFalse(t_res["ok"])
                self.assertEqual(t_res["status"], "TIMEOUT")
                self.assertEqual(t_res["exit_code"], 124)


if __name__ == "__main__":
    unittest.main()
