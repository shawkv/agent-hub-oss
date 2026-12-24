"""qa-agent CLI 入口。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _collect_target_files(paths: list[str]) -> list[Path]:
    from .hunters import iter_source_files

    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out.extend(iter_source_files(p, (".dart", ".kt", ".java", ".swift")))
    return out


def cmd_seed(args: argparse.Namespace) -> int:
    from .memory import QAMemory

    with QAMemory(args.db) as mem:
        res = mem.seed()
        print(json.dumps({"db": str(mem.db_path), "inserted": res}, ensure_ascii=False, indent=2))
        return 0


def cmd_list_rules(args: argparse.Namespace) -> int:
    from .memory import QAMemory

    with QAMemory(args.db) as mem:
        rules = mem.list_rules()
        print(json.dumps({"count": len(rules), "rules": rules}, ensure_ascii=False, indent=2))
        return 0


def cmd_query(args: argparse.Namespace) -> int:
    from .memory import QAMemory

    with QAMemory(args.db) as mem:
        print(json.dumps(mem.query(args.term), ensure_ascii=False, indent=2))
        return 0


def cmd_record_escape(args: argparse.Namespace) -> int:
    from .memory import QAMemory

    with QAMemory(args.db) as mem:
        eid = mem.record_escape(
            app_id=args.app,
            symptom=args.symptom,
            why_agent_missed=args.why,
            tapd_id=args.tapd,
            promoted_canary_id=args.canary,
            promoted_rule_id=args.rule,
        )
        print(json.dumps({"id": eid, "db": str(mem.db_path)}, ensure_ascii=False))
        return 0


def cmd_audit(args: argparse.Namespace) -> int:
    from .hunters import (
        hunt_boundary_risks,
        hunt_cache_key_sources,
        hunt_cjk_hardcode,
        hunt_model_symmetry,
        hunt_non_app_cases,
        hunt_route_alias,
    )

    findings = []
    case_summary: dict[str, Any] | None = None
    read_errors: list[str] = []
    executed: list[str] = []
    skipped: list[str] = []
    file_cache: dict[Path, str] = {}

    flutter_root = Path(args.flutter) if args.flutter else None
    android_root = Path(args.android) if args.android else None
    ios_root = Path(args.ios) if args.ios else None

    if args.route and flutter_root:
        executed.append("O1")
        findings.extend(hunt_route_alias(flutter_root, args.route, read_errors=read_errors))
    else:
        skipped.append("O1")

    if args.field and (android_root or ios_root or flutter_root):
        executed.append("O2")
        findings.extend(
            hunt_model_symmetry(
                args.field,
                android_root=android_root,
                ios_root=ios_root,
                flutter_root=flutter_root,
                read_errors=read_errors,
            )
        )
    else:
        skipped.append("O2")

    cache_roots = [r for r in (android_root, ios_root, flutter_root) if r is not None]
    if args.cache_key and cache_roots:
        executed.append("O3")
        findings.extend(hunt_cache_key_sources(args.cache_key, cache_roots, read_errors=read_errors))
    else:
        skipped.append("O3")

    targets = _collect_target_files(args.scan_file or [])
    if targets:
        executed.append("O4")
        findings.extend(hunt_boundary_risks(targets, cache=file_cache, read_errors=read_errors))
        if args.check_cjk:
            executed.append("O5")
            findings.extend(hunt_cjk_hardcode(targets, cache=file_cache, read_errors=read_errors))
        else:
            skipped.append("O5")
    else:
        skipped.extend(["O4", "O5"])

    if args.cases:
        executed.append("O6")
        case_summary, case_findings = hunt_non_app_cases(Path(args.cases))
        findings.extend(case_findings)
    else:
        skipped.append("O6")

    p0_count = sum(1 for f in findings if f.severity == "P0")
    p1_count = sum(1 for f in findings if f.severity == "P1")
    p2_count = sum(1 for f in findings if f.severity == "P2")
    unverifiable_count = sum(1 for f in findings if f.severity == "UNVERIFIABLE")
    report = {
        "executed_operators": executed,
        "skipped_operators": skipped,
        "read_errors": read_errors,
        "case_summary": case_summary,
        "finding_count": len(findings),
        "p0_count": p0_count,
        "p1_count": p1_count,
        "p2_count": p2_count,
        "unverifiable_count": unverifiable_count,
        "findings": [f.to_dict() for f in findings],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    fail_on = args.fail_on
    if fail_on == "p0" and (p0_count > 0 or unverifiable_count > 0 or read_errors):
        return 1
    if fail_on == "p1" and (p0_count > 0 or p1_count > 0 or unverifiable_count > 0 or read_errors):
        return 1
    if fail_on == "unverifiable" and (unverifiable_count > 0 or read_errors):
        return 1
    return 0


def cmd_triage(args: argparse.Namespace) -> int:
    from .mock_triage import triage_xlsx

    out_rules = Path(args.out_rules) if args.out_rules else None
    report = triage_xlsx(
        Path(args.cases),
        endpoint=args.endpoint,
        target_field=args.field,
        method=args.method,
        out_rules_path=out_rules,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_check_clean_diff(args: argparse.Namespace) -> int:
    from .evidence import check_git_diff_clean_of_mock

    res = check_git_diff_clean_of_mock(Path(args.repo), base_ref=args.base)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["clean"] else 1


def cmd_manifest(args: argparse.Namespace) -> int:
    from .evidence import build_evidence_manifest

    apk = Path(args.apk) if args.apk else None
    out = Path(args.out) if args.out else None
    res = build_evidence_manifest(
        Path(args.dir),
        tapd_id=args.tapd,
        git_sha=args.sha,
        apk_path=apk,
        mock_tier=args.tier,
        out_path=out,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res["empty"] and not args.allow_empty:
        return 1
    return 0


def cmd_canary(args: argparse.Namespace) -> int:
    from .canary import run_all_canaries

    res = run_all_canaries()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["threshold_met"] else 1


def cmd_sheet_plan(args: argparse.Namespace) -> int:
    from .dingtalk_sheet import build_sheet_plan

    ops = json.loads(Path(args.ops_json).read_text(encoding="utf-8"))
    manifest = Path(args.manifest) if args.manifest else None
    plan = build_sheet_plan(
        ops,
        doc_node_id=args.doc,
        sheet_name=args.sheet,
        manifest_path=manifest,
    )
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0 if plan["validation"]["ok"] else 1


def cmd_sheet_apply(args: argparse.Namespace) -> int:
    from .dingtalk_exec import apply_sheet_plan

    plan = json.loads(Path(args.plan_json).read_text(encoding="utf-8"))
    res = apply_sheet_plan(
        plan,
        verify_png=Path(args.verify_png),
        dry_run=not args.apply,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


def cmd_fix_loop(args: argparse.Namespace) -> int:
    from .fix_loop import FixLoopInput, serialize_decision

    pair = json.loads(Path(args.pair_json).read_text(encoding="utf-8")) if args.pair_json else None
    inp = FixLoopInput(
        bug_id=args.bug_id,
        round_num=args.round,
        bug_class=args.bug_class,
        files_changed=args.files,
        touches_shared_component=args.shared,
        frozen_assertion_digest=args.frozen_digest,
        current_assertion_digest=args.current_digest,
        pair_record=pair,
        mock_diff_clean=not args.dirty_mock,
        verify_evidence_files=args.verify_files,
    )
    out = serialize_decision(inp)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["decision"]["action"] in ("VERIFIED", "AUTO_FIX_A") else 30


def cmd_dispatch_fix(args: argparse.Namespace) -> int:
    from .bridge import dispatch_bugfix
    from .fix_loop import FixLoopInput

    pair = json.loads(Path(args.pair_json).read_text(encoding="utf-8")) if args.pair_json else None
    inp = FixLoopInput(
        bug_id=args.bug_id,
        round_num=args.round,
        bug_class=args.bug_class,
        files_changed=args.files,
        touches_shared_component=args.shared,
        frozen_assertion_digest=args.frozen_digest,
        current_assertion_digest=args.current_digest,
        pair_record=pair,
        mock_diff_clean=not args.dirty_mock,
        verify_evidence_files=args.verify_files,
    )
    res = dispatch_bugfix(
        inp,
        replay_path=args.replay,
        ws=args.ws,
        dry_run=not args.apply,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return int(res.get("exit_code", 1))


def cmd_story_verify(args: argparse.Namespace) -> int:
    from .bridge import run_story_e2e

    res = run_story_e2e(
        files=args.files or None,
        ids=args.ids or None,
        tags=args.tags or None,
        platform=args.platform or None,
        out_dir=args.out or None,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _ios_config_from_args(args: argparse.Namespace) -> Any:
    from .ios_simulator import IOSSimConfig

    cfg = IOSSimConfig()
    mapping = {
        "worktree": "worktree",
        "project_subdir": "project_subdir",
        "flutter_project": "flutter_project",
        "flutter_bin": "flutter_bin",
        "sim_name": "simulator_name",
        "udid": "simulator_udid",
        "bundle_id": "bundle_id",
        "scheme": "scheme",
        "target": "target",
        "configuration": "configuration",
        "artifact_dir": "artifact_dir",
        "agent_device_bin": "agent_device_bin",
    }
    for attr, field_name in mapping.items():
        value = getattr(args, attr, None)
        if value:
            setattr(cfg, field_name, value)
    return cfg


def _add_ios_config_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--worktree", default="", help="iOS worktree root")
    parser.add_argument("--project-subdir", default="", help="project subdir, default iOS/inspections")
    parser.add_argument("--flutter-project", default="", help="Flutter project path used by the build")
    parser.add_argument("--flutter-bin", default="", help="fixed Flutter SDK binary path")
    parser.add_argument("--udid", default="", help="iOS simulator UDID")
    parser.add_argument("--sim-name", default="", help="iOS simulator device name")
    parser.add_argument("--bundle-id", default="", help="app bundle id")
    parser.add_argument("--scheme", default="", help="Xcode scheme")
    parser.add_argument("--target", default="", help="Xcode target / .xcodeproj name")
    parser.add_argument("--configuration", default="", help="build configuration")
    parser.add_argument("--artifact-dir", default="", help="artifact directory (agent-hub)")
    parser.add_argument("--agent-device-bin", default="", help="agent-device.mjs path")


def cmd_ios_env(args: argparse.Namespace) -> int:
    from .ios_simulator import preflight

    res = preflight(_ios_config_from_args(args))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_boot(args: argparse.Namespace) -> int:
    from .ios_simulator import ensure_booted

    res = ensure_booted(_ios_config_from_args(args))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_shutdown(args: argparse.Namespace) -> int:
    from .ios_simulator import shutdown

    res = shutdown(_ios_config_from_args(args))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_build(args: argparse.Namespace) -> int:
    from .ios_simulator import build_app

    cfg = _ios_config_from_args(args)
    log_dir = Path(args.log_dir) if args.log_dir else None
    res = build_app(
        cfg,
        mode=args.mode,
        build_pods=not args.skip_pods,
        log_dir=log_dir,
        jobs=args.jobs,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_install(args: argparse.Namespace) -> int:
    from .ios_simulator import ensure_booted, install_app

    cfg = _ios_config_from_args(args)
    boot = ensure_booted(cfg)
    if not boot.get("ok"):
        print(json.dumps({"ok": False, "boot": boot}, ensure_ascii=False, indent=2))
        return 1
    res = install_app(cfg, app_path=args.app or None)
    res["boot"] = boot
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_launch(args: argparse.Namespace) -> int:
    from .ios_simulator import ensure_booted, launch_app

    cfg = _ios_config_from_args(args)
    boot = ensure_booted(cfg)
    res = launch_app(cfg, bundle_id=args.bundle_id or "", args=args.launch_args or [])
    res["boot"] = boot
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if boot.get("ok") and res.get("ok") else 1


def cmd_ios_terminate(args: argparse.Namespace) -> int:
    from .ios_simulator import terminate_app

    cfg = _ios_config_from_args(args)
    res = terminate_app(cfg, bundle_id=args.bundle_id or "")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_screenshot(args: argparse.Namespace) -> int:
    from .ios_simulator import screenshot

    cfg = _ios_config_from_args(args)
    res = screenshot(cfg, args.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_prefs(args: argparse.Namespace) -> int:
    from .ios_simulator import ensure_booted, set_app_preferences

    cfg = _ios_config_from_args(args)
    boot = ensure_booted(cfg)
    if not boot.get("ok"):
        print(json.dumps({"ok": False, "boot": boot}, ensure_ascii=False, indent=2))
        return 1
    res = set_app_preferences(cfg, args.pref or [], bundle_id=args.bundle_id or "")
    res["boot"] = boot
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_act(args: argparse.Namespace) -> int:
    from .ios_simulator import agent_device

    cfg = _ios_config_from_args(args)
    res = agent_device(cfg, args.action_args or [], json_output=not args.no_json)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_flow(args: argparse.Namespace) -> int:
    from .ios_simulator import run_flow

    cfg = _ios_config_from_args(args)
    raw = args.steps
    steps_path = Path(raw)
    if steps_path.is_file():
        steps = json.loads(steps_path.read_text(encoding="utf-8"))
    else:
        steps = json.loads(raw)
    res = run_flow(
        cfg,
        steps,
        out_dir=args.out_dir or None,
        shutdown_after=args.shutdown_after,
        require_assertions=args.require_assertions,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_ios_cleanup(args: argparse.Namespace) -> int:
    from .ios_simulator import cleanup_temp_artifacts

    cfg = _ios_config_from_args(args)
    res = cleanup_temp_artifacts(
        cfg.artifacts,
        keep_apps=args.keep_apps,
        keep_logs_days=args.keep_logs_days,
        apply=args.apply,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qa-agent", description="QA-Master CLI")
    p.add_argument("--db", default=None, help="Override qa_memory.db path")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_seed = sub.add_parser("seed", help="Seed verified rules and routes")
    sp_seed.set_defaults(func=cmd_seed)

    sp_rules = sub.add_parser("list-rules", help="List enabled blind-spot rules")
    sp_rules.set_defaults(func=cmd_list_rules)

    sp_q = sub.add_parser("query", help="Search qa_memory.db")
    sp_q.add_argument("term")
    sp_q.set_defaults(func=cmd_query)

    sp_esc = sub.add_parser("record-escape", help="Record a bug escaped to human QA")
    sp_esc.add_argument("--tapd", default="")
    sp_esc.add_argument("--app", required=True)
    sp_esc.add_argument("--symptom", required=True)
    sp_esc.add_argument("--why", required=True)
    sp_esc.add_argument("--canary", default="")
    sp_esc.add_argument("--rule", default="")
    sp_esc.set_defaults(func=cmd_record_escape)

    sp_aud = sub.add_parser("audit", help="Run O1-O6 static blind-spot hunters")
    sp_aud.add_argument("--route", default="")
    sp_aud.add_argument("--field", default="")
    sp_aud.add_argument("--cache-key", default="", help="O3 cache key to audit read/write symmetry")
    sp_aud.add_argument("--android", default="")
    sp_aud.add_argument("--ios", default="")
    sp_aud.add_argument("--flutter", default="")
    sp_aud.add_argument("--scan-file", action="append", default=[])
    sp_aud.add_argument("--check-cjk", action="store_true")
    sp_aud.add_argument("--cases", default="")
    sp_aud.add_argument("--fail-on", choices=["none", "p0", "p1", "unverifiable"], default="p0")
    sp_aud.set_defaults(func=cmd_audit)

    sp_tri = sub.add_parser("triage", help="Auto-triage cases into T0/T1/T2/NON_APP/HUMAN and emit external mock_rules.json")
    sp_tri.add_argument("--cases", required=True)
    sp_tri.add_argument("--endpoint", default="")
    sp_tri.add_argument("--field", default="")
    sp_tri.add_argument("--method", default="POST")
    sp_tri.add_argument("--out-rules", default="")
    sp_tri.set_defaults(func=cmd_triage)

    sp_chk = sub.add_parser("check-clean-diff", help="Block commit if mock residue remains in business repo git diff/untracked")
    sp_chk.add_argument("--repo", required=True)
    sp_chk.add_argument("--base", default="HEAD")
    sp_chk.set_defaults(func=cmd_check_clean_diff)

    sp_man = sub.add_parser("manifest", help="Generate SHA256 evidence_manifest.json for screenshots and API captures")
    sp_man.add_argument("--dir", required=True)
    sp_man.add_argument("--tapd", default="")
    sp_man.add_argument("--sha", default="")
    sp_man.add_argument("--apk", default="")
    sp_man.add_argument("--tier", default="REAL_ENV")
    sp_man.add_argument("--out", default="")
    sp_man.add_argument("--allow-empty", action="store_true")
    sp_man.set_defaults(func=cmd_manifest)

    sp_can = sub.add_parser("canary", help="Run 20 historical defect Canary benchmarks (threshold >=90%)")
    sp_can.set_defaults(func=cmd_canary)

    sp_sp = sub.add_parser("sheet-plan", help="Validate DingTalk sheet writeback plan before pasting")
    sp_sp.add_argument("--doc", required=True)
    sp_sp.add_argument("--sheet", default="冒烟用例")
    sp_sp.add_argument("--ops-json", required=True)
    sp_sp.add_argument("--manifest", default="")
    sp_sp.set_defaults(func=cmd_sheet_plan)

    sp_sa = sub.add_parser("sheet-apply", help="Preview (default --dry-run) or execute validated DingTalk sheet plan")
    sp_sa.add_argument("--plan-json", required=True)
    sp_sa.add_argument("--verify-png", required=True)
    sp_sa.add_argument("--apply", action="store_true", help="Actually execute Chrome writes (default dry-run)")
    sp_sa.set_defaults(func=cmd_sheet_apply)

    sp_fl = sub.add_parser("fix-loop", help="Deterministic Phase 3 QA -> bugfix-agent gate router (exit 30 on gate/block)")
    sp_fl.add_argument("--bug-id", required=True)
    sp_fl.add_argument("--round", type=int, default=0)
    sp_fl.add_argument("--bug-class", default="A")
    sp_fl.add_argument("--files", type=int, default=1)
    sp_fl.add_argument("--shared", action="store_true")
    sp_fl.add_argument("--frozen-digest", required=True)
    sp_fl.add_argument("--current-digest", required=True)
    sp_fl.add_argument("--pair-json", default="")
    sp_fl.add_argument("--dirty-mock", action="store_true")
    sp_fl.add_argument("--verify-files", action="store_true", help="Verify pair evidence files exist and differ by SHA256")
    sp_fl.set_defaults(func=cmd_fix_loop)

    sp_df = sub.add_parser("dispatch-fix", help="Gate-checked subprocess dispatch to bugfix-agent (default --dry-run)")
    sp_df.add_argument("--bug-id", required=True)
    sp_df.add_argument("--round", type=int, default=0)
    sp_df.add_argument("--bug-class", default="A")
    sp_df.add_argument("--files", type=int, default=1)
    sp_df.add_argument("--shared", action="store_true")
    sp_df.add_argument("--frozen-digest", required=True)
    sp_df.add_argument("--current-digest", required=True)
    sp_df.add_argument("--pair-json", default="")
    sp_df.add_argument("--dirty-mock", action="store_true")
    sp_df.add_argument("--verify-files", action="store_true")
    sp_df.add_argument("--replay", default="")
    sp_df.add_argument("--ws", default="", help="Ticket workspace ID (defaults to TAPD_WORKSPACE_ID env)")
    sp_df.add_argument("--apply", action="store_true", help="Actually invoke bugfix-agent subprocess")
    sp_df.set_defaults(func=cmd_dispatch_fix)

    ios_parent = argparse.ArgumentParser(add_help=False)
    _add_ios_config_args(ios_parent)

    sp_iose = sub.add_parser("ios-env", parents=[ios_parent], help="iOS simulator environment preflight")
    sp_iose.set_defaults(func=cmd_ios_env)

    sp_iosb = sub.add_parser("ios-boot", parents=[ios_parent], help="Boot and wait for iOS simulator")
    sp_iosb.set_defaults(func=cmd_ios_boot)

    sp_ioss = sub.add_parser("ios-shutdown", parents=[ios_parent], help="Shutdown iOS simulator")
    sp_ioss.set_defaults(func=cmd_ios_shutdown)

    sp_iosbuild = sub.add_parser("ios-build", parents=[ios_parent], help="Build ManagerApp iOS for simulator")
    sp_iosbuild.add_argument("--mode", choices=["target", "workspace"], default="target")
    sp_iosbuild.add_argument("--skip-pods", action="store_true")
    sp_iosbuild.add_argument("--log-dir", default="")
    sp_iosbuild.add_argument("--jobs", type=int, default=0, help="Limit xcodebuild parallel jobs (0=auto half cores)")
    sp_iosbuild.set_defaults(func=cmd_ios_build)

    sp_iosi = sub.add_parser("ios-install", parents=[ios_parent], help="Boot (if needed) and install .app")
    sp_iosi.add_argument("--app", default="")
    sp_iosi.set_defaults(func=cmd_ios_install)

    sp_iosl = sub.add_parser("ios-launch", parents=[ios_parent], help="Boot (if needed) and launch app")
    sp_iosl.add_argument("launch_args", nargs="*")
    sp_iosl.set_defaults(func=cmd_ios_launch)

    sp_iost = sub.add_parser("ios-terminate", parents=[ios_parent], help="Terminate app on simulator")
    sp_iost.set_defaults(func=cmd_ios_terminate)

    sp_ioss_shot = sub.add_parser("ios-screenshot", parents=[ios_parent], help="Capture simulator screenshot")
    sp_ioss_shot.add_argument("--out", required=True)
    sp_ioss_shot.set_defaults(func=cmd_ios_screenshot)

    sp_iosp = sub.add_parser("ios-prefs", parents=[ios_parent], help="Seed app UserDefaults on simulated device")
    sp_iosp.add_argument("--pref", action="append", default=[], help="key=value, key=int:4, key=array:a,b")
    sp_iosp.set_defaults(func=cmd_ios_prefs)

    sp_iosa = sub.add_parser("ios-act", parents=[ios_parent], help="Run one agent-device action against the simulator")
    sp_iosa.add_argument("--no-json", action="store_true")
    sp_iosa.add_argument("action_args", nargs=argparse.REMAINDER)
    sp_iosa.set_defaults(func=cmd_ios_act)

    sp_iosf = sub.add_parser("ios-flow", parents=[ios_parent], help="Run declarative JSON UI flow on simulator")
    sp_iosf.add_argument("--steps", required=True, help="JSON file path or inline JSON array")
    sp_iosf.add_argument("--out-dir", default="")
    sp_iosf.add_argument("--shutdown-after", action="store_true", help="Shutdown simulator after flow to free RAM")
    sp_iosf.add_argument("--require-assertions", action="store_true", help="Fail if flow contains zero passing assertions")
    sp_iosf.set_defaults(func=cmd_ios_flow)

    sp_iosc = sub.add_parser("ios-cleanup", parents=[ios_parent], help="Inspect (default dry-run) or clean temp patch/log/stale .app artifacts")
    sp_iosc.add_argument("--keep-apps", type=int, default=2, help="Number of newest backup .app bundles to keep in artifacts/")
    sp_iosc.add_argument("--keep-logs-days", type=int, default=7, help="Retention days for *.log files")
    sp_iosc.add_argument("--apply", action="store_true", help="Actually move/delete allowlisted temp artifacts (default dry-run)")
    sp_iosc.set_defaults(func=cmd_ios_cleanup)

    sp_sv = sub.add_parser("story-verify", help="Invoke story-agent S5/S7 e2e_verify seam (EMPTY != PASS)")
    sp_sv.add_argument("--files", action="append", default=[])
    sp_sv.add_argument("--ids", action="append", default=[])
    sp_sv.add_argument("--tags", action="append", default=[])
    sp_sv.add_argument("--platform", default="")
    sp_sv.add_argument("--out", default="")
    sp_sv.set_defaults(func=cmd_story_verify)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
