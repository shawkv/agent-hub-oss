"""Phase 2：历史真实缺陷 Canary 校准跑分器。

目的：确保每次升级 hunters / mock_triage / mitm_addon / evidence / dingtalk_sheet 时，
对已知历史缺陷样本的检出率始终 ≥ 90%（防止校验器退化或假绿回潮）。
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .dingtalk_sheet import CellWriteOp, validate_writeback_ops
from .evidence import (
    build_evidence_manifest,
    check_git_diff_clean_of_mock,
    enforce_verdict,
    evaluate_pair_verification,
    isolated_git_env,
)
from .fix_loop import FixLoopInput, decide_fix_loop_action
from .hunters import (
    hunt_boundary_risks,
    hunt_cjk_hardcode,
    hunt_model_symmetry,
    hunt_route_alias,
)
from .mitm_addon import DELETE_SENTINEL, QAMockAddon, apply_dot_patch
from .mock_triage import classify_case


def _run_canary(case_id: str, check_fn) -> dict[str, Any]:
    try:
        ok, detail = check_fn()
    except Exception as exc:
        ok, detail = False, f"exception: {exc}"
    return {"id": case_id, "detected": bool(ok), "detail": detail}


def run_all_canaries() -> dict[str, Any]:
    """执行 20 个历史真实缺陷 Canary 检测（全部仓库外临时目录运行，零副作用）。"""
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        # C01: O1 两段式路由解析（1294154 /vehicle_info -> EbikeInfoDetailPage）
        rdir = root / "router"
        rdir.mkdir()
        (rdir / "inspection_router.dart").write_text(
            "static const String vehicleInfo = '/vehicle_info';\ncase vehicleInfo:\n  return EbikeInfoDetailPage();\n",
            encoding="utf-8",
        )
        results.append(
            _run_canary(
                "C01_O1_two_step_route",
                lambda: (any("EbikeInfoDetailPage" in f.title for f in hunt_route_alias(rdir, "/vehicle_info")), "EbikeInfoDetailPage"),
            )
        )

        # C02: O1 同名未找到告警
        results.append(
            _run_canary(
                "C02_O1_missing_route_alert",
                lambda: (any(f.severity == "P1" for f in hunt_route_alias(rdir, "/non_exist")), "missing route flagged"),
            )
        )

        # C03: O2 iOS 缺失字段（1294154 EbikeDeviceInfo）
        ios_dir = root / "ios_model"
        ios_dir.mkdir()
        (ios_dir / "EbikeDeviceInfo.swift").write_text("class EbikeDeviceInfo { var version: String! }", encoding="utf-8")
        results.append(
            _run_canary(
                "C03_O2_ios_missing_field",
                lambda: (any(f.severity == "P0" for f in hunt_model_symmetry("simCardNumber", ios_root=ios_dir)), "P0 caught"),
            )
        )

        # C04: O2 Android 缺失字段
        and_dir = root / "and_model"
        and_dir.mkdir()
        (and_dir / "VehicleModel.kt").write_text("data class VehicleModel(val carId: String)", encoding="utf-8")
        results.append(
            _run_canary(
                "C04_O2_android_missing_field",
                lambda: (any(f.severity == "P0" for f in hunt_model_symmetry("simCardNumber", android_root=and_dir)), "P0 caught"),
            )
        )

        # C05: O2 Flutter 未消费字段
        flu_dir = root / "flu_lib"
        flu_dir.mkdir()
        (flu_dir / "detail_page.dart").write_text("class DetailPage {}", encoding="utf-8")
        results.append(
            _run_canary(
                "C05_O2_flutter_missing_field",
                lambda: (any(f.severity == "P0" for f in hunt_model_symmetry("simCardNumber", flutter_root=flu_dir)), "P0 caught"),
            )
        )

        # C06: O4 _str 未 trim（1294154）
        p_trim = root / "trim_page.dart"
        p_trim.write_text(
            "String _str(dynamic v) { final s = v?.toString() ?? ''; return s.isNotEmpty ? s : '--'; }",
            encoding="utf-8",
        )
        results.append(
            _run_canary(
                "C06_O4_str_no_trim",
                lambda: (any("trim()" in f.title for f in hunt_boundary_risks([p_trim])), "trim gap caught"),
            )
        )

        # C07: O4 字符硬截断（1087576）
        p_trunc = root / "trunc_page.dart"
        p_trunc.write_text("final x = label.substring(0, 6);", encoding="utf-8")
        results.append(
            _run_canary(
                "C07_O4_char_truncate",
                lambda: (any("截断" in f.title for f in hunt_boundary_risks([p_trunc])), "substring caught"),
            )
        )

        # C08: O5 海外中文硬编码（1085232/1085247）
        p_cjk = root / "sample-app_page.dart"
        p_cjk.write_text("final msg = '操作成功';", encoding="utf-8")
        results.append(
            _run_canary(
                "C08_O5_cjk_hardcode",
                lambda: (any("操作成功" in f.title for f in hunt_cjk_hardcode([p_cjk])), "CJK caught"),
            )
        )

        # C09: O5 注释中文不误报（负对照）
        p_comment = root / "comment_page.dart"
        p_comment.write_text("// 这是中文注释\nfinal msg = 'OK';\n", encoding="utf-8")
        results.append(
            _run_canary(
                "C09_O5_comment_no_false_positive",
                lambda: (len(hunt_cjk_hardcode([p_comment])) == 0, "clean"),
            )
        )

        # C10: 分流器剥离中控上报（1294154 TC-009）
        results.append(
            _run_canary(
                "C10_triage_non_app_report",
                lambda: (classify_case({"case_id": "TC-009", "title": "中控首次上报SIM"})["tier"] == "NON_APP_CHAIN", "NON_APP_CHAIN"),
            )
        )

        # C11: 分流器剥离硬件操作（HUMAN_ONLY）
        results.append(
            _run_canary(
                "C11_triage_human_only_ble",
                lambda: (classify_case({"case_id": "TC-H1", "title": "实体蓝牙开锁验证"})["tier"] == "HUMAN_ONLY", "HUMAN_ONLY"),
            )
        )

        # C12: 分流器识别 56 位超长并提取真实数字（无 \b 陷阱）
        def _c12():
            sample56 = "8986" + "01234567" * 6 + "8901"
            d = classify_case({
                "case_id": "TC-003",
                "title": "56位超长卡号",
                "precondition": f"导入56位SIM卡号{sample56}",
            })
            return d["tier"] == "T1_NETWORK_MOCK" and len(str(d["suggested_value"])) == 56, str(d["suggested_value"])
        results.append(_run_canary("C12_triage_56_digit_extract", _c12))

        # C13: 分流器识别前导零（1294154 TC-005）
        def _c13():
            d = classify_case({"case_id": "TC-005", "title": "含000卡号", "precondition": "卡号000012332112"})
            return d["tier"] == "T1_NETWORK_MOCK" and d["suggested_value"] == "000012332112", str(d["suggested_value"])
        results.append(_run_canary("C13_triage_leading_zero", _c13))

        # C14: mitm_addon 0.5 小数变异（1081400）
        def _c14():
            obj = {"data": {"price": 1}}
            apply_dot_patch(obj, {"data.price": 0.5})
            return obj["data"]["price"] == 0.5, "float injected"
        results.append(_run_canary("C14_mitm_float_mutation", _c14))

        # C15: mitm_addon 删键模拟字段缺失（1294154 首抓缺字段）
        def _c15():
            obj = {"data": {"simCardNumber": "123"}}
            apply_dot_patch(obj, {"data.simCardNumber": DELETE_SENTINEL})
            return "simCardNumber" not in obj["data"], "deleted"
        results.append(_run_canary("C15_mitm_delete_field", _c15))

        # C16: mitm_addon 命中上限熔断（防 Case 11 循环请求放大）
        def _c16():
            rf = root / "rules.json"
            rf.write_text(json.dumps({"rules": [{"id": "m1", "enabled": True, "endpoint": "/x", "method": "POST", "max_hits": 1, "patch": {"data.a": 1}}]}), encoding="utf-8")
            addon = QAMockAddon(rf)
            a1 = addon.mutate_response(method="POST", path="/x", body_text='{"data":{}}')[1]
            a2 = addon.mutate_response(method="POST", path="/x", body_text='{"data":{}}')[1]
            return a1 == "m1" and a2 is None, f"{a1}->{a2}"
        results.append(_run_canary("C16_mitm_circuit_breaker", _c16))

        # C17: verify_contract 零断言禁绿（使用真实契约字段 verdict/tests_passed/fails/asserts）
        results.append(
            _run_canary(
                "C17_verify_contract_zero_assert",
                lambda: (
                    enforce_verdict(
                        {"verdict": "PASS", "tests_passed": 0, "fails": 0, "asserts": 0},
                        returncode=0,
                        report_fresh=True,
                    ).get("verdict")
                    != "PASS",
                    "blocked zero assert",
                ),
            )
        )

        # C18: verify_contract 缺 Before-FAIL 封顶 94
        results.append(
            _run_canary(
                "C18_verify_contract_pair_cap",
                lambda: (evaluate_pair_verification({"bug_id": "1", "before_verdict": "PASS", "after_verdict": "PASS", "after_evidence_path": "a.png", "same_case_digest": "x", "real_env_probe_passed": True})["score_cap"] == 94, "capped at 94"),
            )
        )

        # C19: 钉钉回填保护列 + 双图并排拦截（1294154 M4 事故）
        def _c19():
            img = root / "ok.png"
            img.write_bytes(b"png")
            r = validate_writeback_ops([
                CellWriteOp("L4", "text", "测试通过"),
                CellWriteOp("M4", "image", str(img), clear_before_paste=False),
                CellWriteOp("M4", "image", str(img), clear_before_paste=True),
            ])
            return (not r["ok"]) and len(r["errors"]) >= 3, f"errors={len(r['errors'])}"
        results.append(_run_canary("C19_dingtalk_guard_block", _c19))

        # C20: 提交前拦截 Mock 残留（业务仓严禁提交 Mock）
        def _c20():
            repo = root / "biz"
            repo.mkdir()
            env = isolated_git_env()
            subprocess.check_call(["git", "init", "-q"], cwd=repo, env=env)
            subprocess.check_call(["git", "config", "user.email", "t@example.com"], cwd=repo, env=env)
            subprocess.check_call(["git", "config", "user.name", "t"], cwd=repo, env=env)
            f = repo / "Test.kt"
            f.write_text("class Test {}\n", encoding="utf-8")
            subprocess.check_call(["git", "add", "Test.kt"], cwd=repo, env=env)
            subprocess.check_call(["git", "commit", "-q", "-m", "init"], cwd=repo, env=env)
            f.write_text("class Test { val x = \"X-QA-Mock\" }\n", encoding="utf-8")
            return not check_git_diff_clean_of_mock(repo)["clean"], "residue blocked"
        results.append(_run_canary("C20_mock_residue_blocked", _c20))

        # C21: 未跟踪新增 Mock 文件也必须被拦截
        def _c21():
            repo = root / "biz_untracked"
            repo.mkdir()
            env = isolated_git_env()
            subprocess.check_call(["git", "init", "-q"], cwd=repo, env=env)
            subprocess.check_call(["git", "config", "user.email", "t@example.com"], cwd=repo, env=env)
            subprocess.check_call(["git", "config", "user.name", "t"], cwd=repo, env=env)
            (repo / "Main.kt").write_text("class Main {}\n", encoding="utf-8")
            subprocess.check_call(["git", "add", "Main.kt"], cwd=repo, env=env)
            subprocess.check_call(["git", "commit", "-q", "-m", "init"], cwd=repo, env=env)
            mock_dir = repo / "src" / "debug"
            mock_dir.mkdir(parents=True)
            (mock_dir / "E2eDebugMockReceiver.kt").write_text("class E2eDebugMockReceiver {}\n", encoding="utf-8")
            res = check_git_diff_clean_of_mock(repo)
            return not res["clean"] and res["hit_count"] >= 1, "untracked mock blocked"
        results.append(_run_canary("C21_untracked_mock_blocked", _c21))

        # C22: 子目录图片 SHA256 篡改不可静默跳过
        def _c22():
            ev = root / "ev_sub"
            sub = ev / "shots"
            sub.mkdir(parents=True)
            img = sub / "a.png"
            img.write_bytes(b"real-png")
            mf = ev / "evidence_manifest.json"
            build_evidence_manifest(ev, tapd_id="1", git_sha="abc", out_path=mf)
            img.write_bytes(b"tampered-png")
            r = validate_writeback_ops([CellWriteOp("M2", "image", str(img))], manifest_path=mf)
            return (not r["ok"]) and any("SHA256" in e for e in r["errors"]), "subdir sha caught"
        results.append(_run_canary("C22_dingtalk_subdir_sha_tamper_blocked", _c22))

        # C23: iOS decodeObject 存在但 encode 缺失不可误判对称
        def _c23():
            m_dir = root / "ios_encode"
            m_dir.mkdir()
            (m_dir / "EbikeDeviceInfo.swift").write_text(
                'class EbikeDeviceInfo {\n'
                '  var simCardNumber: String?\n'
                '  var other: String?\n'
                '  init(json: [String: Any]) { simCardNumber = json["simCardNumber"] as? String }\n'
                '  func toDictionary() -> [String: Any] { var dictionary = [String: Any](); dictionary["simCardNumber"] = simCardNumber; return dictionary }\n'
                '  required init?(coder aDecoder: NSCoder) { simCardNumber = aDecoder.decodeObject(forKey: "simCardNumber") as? String }\n'
                '  func encode(with aCoder: NSCoder) { aCoder.encode(other, forKey: "other") }\n'
                '}\n',
                encoding="utf-8",
            )
            fs = hunt_model_symmetry("simCardNumber", ios_root=m_dir)
            return any(f.severity == "P0" and "encode" in f.title for f in fs), "missing encode caught"
        results.append(_run_canary("C23_ios_encode_missing_caught", _c23))

        # C24: 空断言指纹禁止放行
        def _c24():
            d = decide_fix_loop_action(
                FixLoopInput(
                    bug_id="1",
                    round_num=0,
                    bug_class="A",
                    files_changed=1,
                    touches_shared_component=False,
                    frozen_assertion_digest="",
                    current_assertion_digest="",
                    mock_diff_clean=True,
                )
            )
            return d["action"] == "BLOCK_MISSING_ASSERTION_DIGEST" and not d["allow_next"], d["action"]
        results.append(_run_canary("C24_fix_loop_empty_digest_blocked", _c24))

    passed = sum(1 for r in results if r["detected"])
    total = len(results)
    rate = round(passed / total, 4) if total else 0.0
    return {
        "total": total,
        "detected": passed,
        "detection_rate": rate,
        "threshold_met": rate >= 1.0,
        "results": results,
    }
