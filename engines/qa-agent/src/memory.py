"""SQLite FTS5 + LIKE 混合检索测试记忆库（qa_memory.db）。

沿用 android-perf-lab/perf_agent/memory.py 的零外部依赖范式：
- 外部内容 FTS5 + 触发器同步
- CJK 中文采用 FTS5 MATCH 优先 + LIKE 子串兜底
- 6 张核心表：route_atlas / device_quirks / ui_heal_rules / blind_spot_rules / case_recipes / bug_escapes
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

_AGENT_HUB_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = Path(
    os.environ.get(
        "QA_MEMORY_DB",
        str(_AGENT_HUB_ROOT / "data" / "qa_memory.db"),
    )
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS route_atlas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    page_key TEXT NOT NULL,
    real_class TEXT NOT NULL,
    route_or_activity TEXT NOT NULL,
    nav_recipe_json TEXT NOT NULL,
    unique_anchor TEXT NOT NULL,
    last_verified_sha TEXT DEFAULT '',
    hit_count INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE(app_id, platform, page_key)
);

CREATE TABLE IF NOT EXISTS device_quirks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_model TEXT NOT NULL,
    quirk_key TEXT NOT NULL,
    detection_probe TEXT NOT NULL,
    workaround TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(device_model, quirk_key)
);

CREATE TABLE IF NOT EXISTS ui_heal_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id TEXT NOT NULL,
    screen_pattern TEXT NOT NULL,
    trigger_text TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    success_rate REAL NOT NULL DEFAULT 1.0,
    hit_count INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE(app_id, screen_pattern, trigger_text)
);

CREATE TABLE IF NOT EXISTS blind_spot_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    trigger_glob TEXT NOT NULL,
    check_spec TEXT NOT NULL,
    source_lesson TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id TEXT NOT NULL,
    feature_tag TEXT NOT NULL,
    case_signature TEXT NOT NULL UNIQUE,
    test_ir_json TEXT NOT NULL,
    mock_profile_json TEXT DEFAULT '{}',
    pass_count INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bug_escapes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tapd_id TEXT DEFAULT '',
    app_id TEXT NOT NULL,
    symptom TEXT NOT NULL,
    why_agent_missed TEXT NOT NULL,
    promoted_canary_id TEXT DEFAULT '',
    promoted_rule_id TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS bug_escapes_fts USING fts5(
    tapd_id, app_id, symptom, why_agent_missed,
    content='bug_escapes', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS bug_escapes_ai AFTER INSERT ON bug_escapes BEGIN
    INSERT INTO bug_escapes_fts(rowid, tapd_id, app_id, symptom, why_agent_missed)
    VALUES (new.id, new.tapd_id, new.app_id, new.symptom, new.why_agent_missed);
END;

CREATE TRIGGER IF NOT EXISTS bug_escapes_ad AFTER DELETE ON bug_escapes BEGIN
    INSERT INTO bug_escapes_fts(bug_escapes_fts, rowid, tapd_id, app_id, symptom, why_agent_missed)
    VALUES ('delete', old.id, old.tapd_id, old.app_id, old.symptom, old.why_agent_missed);
END;

CREATE TRIGGER IF NOT EXISTS bug_escapes_au AFTER UPDATE ON bug_escapes BEGIN
    INSERT INTO bug_escapes_fts(bug_escapes_fts, rowid, tapd_id, app_id, symptom, why_agent_missed)
    VALUES ('delete', old.id, old.tapd_id, old.app_id, old.symptom, old.why_agent_missed);
    INSERT INTO bug_escapes_fts(rowid, tapd_id, app_id, symptom, why_agent_missed)
    VALUES (new.id, new.tapd_id, new.app_id, new.symptom, new.why_agent_missed);
END;
"""

SEED_ROUTES = [
    (
        "sample-app",
        "flutter",
        "vehicle_info",
        "EbikeInfoDetailPage",
        "/vehicle_info",
        '["车辆列表","搜索车辆号","点击车辆详情","点击更多信息"]',
        "ebikeinfodetailpage_text_5",
        "",
    ),
    (
        "sample-app",
        "android",
        "vehicle_detail",
        "CarDetailActivity",
        "com.example.app.view.CarDetailActivity",
        '["我的","车辆列表","输入车辆号回车"]',
        "detail_car_vin",
        "",
    ),
]

SEED_DEVICE_QUIRKS = [
    (
        "V2219A",
        "static_thermal_sensor",
        "dumpsys thermalservice returns fixed value",
        "不以电池/主板温度单点判定性能异常，改看 FPS 与 PSS",
    ),
    (
        "hub-test",
        "gpu_swiftshader_blank_map",
        "dumpsys SurfaceFlinger | grep GLES shows SwiftShader",
        "重启实例加 -gpu host（Apple Silicon 走 Metal），勿改共享 AVD config.ini",
    ),
    (
        "MIUI",
        "input_tap_blocked",
        "adb shell input tap returns SecurityException / no effect",
        "3 秒能力探针失败即切模拟器或输出人工接力清单",
    ),
]

SEED_BLIND_SPOT_RULES = [
    (
        "BS-O1-REAL-ROUTE",
        "route",
        "*router*.dart",
        "核验路由映射真实创建的 Page/Activity/VC 类名，禁止凭同名文件推测",
        "TAPD-1294154:/vehicle_info->EbikeInfoDetailPage",
    ),
    (
        "BS-O2-CROSS-END-MODEL-SYMMETRY",
        "contract",
        "*.kt,*.swift,*.dart",
        "接口字段须在 Android(Model/toMap) + iOS(fromJson/toDictionary/NSCoding) + Flutter(_model) 对称齐备",
        "TAPD-1294154:iOS-EbikeDeviceInfo-missing-simCardNumber",
    ),
    (
        "BS-O3-CACHE-KEY-SINGLE-SOURCE",
        "cache",
        "*.kt,*.swift,*.dart",
        "新增/修改缓存 key 时必须全仓 grep 旧 key 的全部读写方（含 MethodChannel / H5 JS 桥）",
        "TAPD-1087089:setting_json-tenant-mismatch",
    ),
    (
        "BS-O4-STR-TRIM-AND-BOUNDARY",
        "boundary",
        "*.dart,*.kt,*.swift",
        "展示兜底函数应同时覆盖 null/空串/纯空格；数值字段防 0.5->Int 解析崩；长文本防按字符数截断",
        "TAPD-1294154:_str-no-trim / TAPD-1081400 / TAPD-1087576",
    ),
    (
        "BS-O5-NO-UI-SHELL-MOCK",
        "evidence",
        "*",
        "Mock 只允许网络层/回调层/payload_b64 注入数据，严禁改 UI 壳或自建假页面截图",
        "TAPD-1294154:mock-no-ui-change",
    ),
    (
        "BS-O6-NON-APP-SPLIT",
        "scope",
        "*.xlsx,*.md",
        "主动剥离中控上报/DB去重/批量导入覆盖等 NON_APP_CHAIN 及实体硬件 HUMAN_ONLY 用例，禁拿 Mock 冒充全链路通过",
        "TAPD-1294154:24-cases-split-8-non-app",
    ),
    (
        "BS-DINGTALK-SINGLE-IMAGE",
        "delivery",
        "*",
        "钉钉贴图前先清空目标格旧图，保留 K/L 列已有值，刷新后 canvas[1] 回读核验防双图并排",
        "TAPD-1294154:M4-double-thumbnail",
    ),
    (
        "BS-MOCK-TRIAGE-NO-COMMIT",
        "mock",
        "*",
        "自动识别高成本造数据用例走 T1/T2 零污染 Mock 提效；业务仓库内所有 Mock 数据和代码一律禁入提交，commit 前必须全量撤回并 Diff 复核",
        "USER-2026-12-22:qa-master-mock-no-commit",
    ),
    (
        "BS-HUMAN-STEP-AWARENESS",
        "execution",
        "*",
        "真机按用例逐步执行，全程同步觉知 logcat Crash/ERROR、意外弹窗、相邻字段错位、返回栈异常、中文残留及重复/循环请求",
        "USER-2026-12-22:qa-master-human-awareness",
    ),
]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


_REQUIRED_TABLES = frozenset(
    {
        "route_atlas",
        "device_quirks",
        "ui_heal_rules",
        "blind_spot_rules",
        "case_recipes",
        "bug_escapes",
        "bug_escapes_fts",
    }
)


def _fts_quote(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


class QAMemory:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=5000")
        existing = {
            row[0]
            for row in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        if not _REQUIRED_TABLES.issubset(existing):
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA_SQL)
            self.conn.commit()

    def __enter__(self) -> "QAMemory":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    def seed(self) -> dict[str, int]:
        now = _now()
        counts = {"routes": 0, "quirks": 0, "rules": 0}
        for row in SEED_ROUTES:
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO route_atlas
                   (app_id, platform, page_key, real_class, route_or_activity, nav_recipe_json, unique_anchor, last_verified_sha, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*row, now),
            )
            counts["routes"] += cur.rowcount
        for row in SEED_DEVICE_QUIRKS:
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO device_quirks
                   (device_model, quirk_key, detection_probe, workaround, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (*row, now),
            )
            counts["quirks"] += cur.rowcount
        for row in SEED_BLIND_SPOT_RULES:
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO blind_spot_rules
                   (rule_id, category, trigger_glob, check_spec, source_lesson, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (*row, now),
            )
            counts["rules"] += cur.rowcount
        self.conn.commit()
        return counts

    def record_escape(
        self,
        *,
        app_id: str,
        symptom: str,
        why_agent_missed: str,
        tapd_id: str = "",
        promoted_canary_id: str = "",
        promoted_rule_id: str = "",
    ) -> int:
        cur = self.conn.execute(
            """INSERT INTO bug_escapes
               (tapd_id, app_id, symptom, why_agent_missed, promoted_canary_id, promoted_rule_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (tapd_id, app_id, symptom, why_agent_missed, promoted_canary_id, promoted_rule_id, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def list_rules(self, enabled_only: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM blind_spot_rules"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY rule_id"
        return [dict(r) for r in self.conn.execute(sql).fetchall()]

    def query(self, term: str) -> dict[str, list[dict[str, Any]]]:
        q = term.strip()
        like = f"%{q}%"
        routes = [
            dict(r)
            for r in self.conn.execute(
                """SELECT * FROM route_atlas
                   WHERE page_key LIKE ? OR real_class LIKE ? OR route_or_activity LIKE ? OR app_id LIKE ?""",
                (like, like, like, like),
            ).fetchall()
        ]
        quirks = [
            dict(r)
            for r in self.conn.execute(
                """SELECT * FROM device_quirks
                   WHERE device_model LIKE ? OR quirk_key LIKE ? OR workaround LIKE ?""",
                (like, like, like),
            ).fetchall()
        ]
        rules = [
            dict(r)
            for r in self.conn.execute(
                """SELECT * FROM blind_spot_rules
                   WHERE rule_id LIKE ? OR category LIKE ? OR check_spec LIKE ? OR source_lesson LIKE ?""",
                (like, like, like, like),
            ).fetchall()
        ]
        escapes: list[dict[str, Any]] = []
        if q:
            try:
                escapes = [
                    dict(r)
                    for r in self.conn.execute(
                        """SELECT b.* FROM bug_escapes b
                           JOIN bug_escapes_fts f ON f.rowid = b.id
                           WHERE bug_escapes_fts MATCH ?""",
                        (_fts_quote(q),),
                    ).fetchall()
                ]
            except sqlite3.OperationalError:
                escapes = []
            if not escapes:
                escapes = [
                    dict(r)
                    for r in self.conn.execute(
                        """SELECT * FROM bug_escapes
                           WHERE tapd_id LIKE ? OR symptom LIKE ? OR why_agent_missed LIKE ?""",
                        (like, like, like),
                    ).fetchall()
                ]
        return {
            "routes": routes,
            "device_quirks": quirks,
            "blind_spot_rules": rules,
            "bug_escapes": escapes,
        }
