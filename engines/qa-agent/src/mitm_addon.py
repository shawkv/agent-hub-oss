"""Phase 1：仓库外零侵入 mitmproxy 响应变异插件。

用法（业务仓库零改动）：
    mitmdump -s src/mitm_addon.py --set qa_rules=/tmp/mock_rules.json --set qa_log=/tmp/mock_hits.jsonl

安全设计：
- 默认只匹配 enabled=true 的规则；
- 单规则命中超过 max_hits（默认 200）自动熔断放行，防循环请求放大；
- 响应头注入 X-QA-Mock: <rule_id> 便于采证留痕；
- 日志仅记录规则 ID、路径、状态码与命中字段路径，严禁写入鉴权头/Cookie/Token。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

DELETE_SENTINEL = "__DELETE__"
MAX_BODY_BYTES = 5 * 1024 * 1024  # 5 MB 上限，避免大响应解码吃爆内存


def apply_dot_patch(payload: dict[str, Any], patch: dict[str, Any]) -> list[str]:
    """按点路径变异 JSON dict（支持嵌套、null 赋值及 __DELETE__ 删键；不静默破坏非 dict 节点）。"""
    touched: list[str] = []
    for dot_key, value in patch.items():
        parts = [p for p in dot_key.split(".") if p]
        if not parts:
            continue
        cur: Any = payload
        for seg in parts[:-1]:
            if not isinstance(cur, dict):
                cur = None
                break
            if seg not in cur:
                if value == DELETE_SENTINEL:
                    cur = None
                    break
                cur[seg] = {}
            elif not isinstance(cur[seg], dict):
                # 严禁静默把 list/标量覆盖成 {} 破坏数据结构
                raise TypeError(f"cannot traverse non-dict segment '{seg}' in '{dot_key}'")
            cur = cur[seg]
        if not isinstance(cur, dict):
            continue
        leaf = parts[-1]
        if value == DELETE_SENTINEL:
            if leaf in cur:
                del cur[leaf]
                touched.append(f"-{dot_key}")
        else:
            cur[leaf] = value
            touched.append(f"={dot_key}")
    return touched


class QAMockAddon:
    """mitmproxy addon：无外部依赖即可做单测。"""

    def __init__(self, rules_path: Path | str | None = None, log_path: Path | str | None = None) -> None:
        self.rules_path = Path(rules_path) if rules_path else None
        self.log_path = Path(log_path) if log_path else None
        self.hit_counts: dict[str, int] = {}
        self.exhausted_rules: set[str] = set()
        self.parse_errors: int = 0
        self._rules_sig: tuple[int, int] | None = None
        self._rules_cache: list[dict[str, Any]] = []
        self._log_dir_ready = False
        self._log_fh: Any = None

    def _load_rules(self) -> list[dict[str, Any]]:
        if not self.rules_path or not self.rules_path.is_file():
            self._rules_sig = None
            self._rules_cache = []
            return []
        try:
            st = self.rules_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return []
        if sig == self._rules_sig:
            return self._rules_cache
        raw = json.loads(self.rules_path.read_text(encoding="utf-8"))
        rules = [
            {
                **r,
                "_method": str(r.get("method") or "").upper(),
                "_endpoint": str(r.get("endpoint") or ""),
                "_id": str(r.get("id") or "unnamed"),
                "_limit": int(r.get("max_hits") or 200),
            }
            for r in raw.get("rules", [])
            if r.get("enabled")
        ]
        self._rules_sig = sig
        self._rules_cache = rules
        return rules

    def _match_rules(self, method: str, path: str) -> list[dict[str, Any]]:
        m_upper = method.upper()
        matched: list[dict[str, Any]] = []
        for rule in self._load_rules():
            r_method = rule["_method"]
            r_ep = rule["_endpoint"]
            if r_method and r_method != m_upper:
                continue
            if not r_ep or r_ep not in path:
                continue
            matched.append(rule)
        return matched

    def _log_event(self, payload: dict[str, Any]) -> None:
        if not self.log_path:
            return
        if not self._log_dir_ready:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_dir_ready = True
        if self._log_fh is None or self._log_fh.closed:
            self._log_fh = self.log_path.open("a", encoding="utf-8", buffering=1)
        entry = {"ts": round(time.time(), 3), **payload}
        self._log_fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _log_hit(self, rule_id: str, path: str, touched: list[str]) -> None:
        self._log_event(
            {
                "event": "hit",
                "rule_id": rule_id,
                "path": path,
                "touched": touched,
                "hit": self.hit_counts.get(rule_id, 0),
            }
        )

    def close(self) -> None:
        if self._log_fh is not None and not self._log_fh.closed:
            self._log_fh.close()
        self._log_fh = None

    def summary(self) -> dict[str, Any]:
        """输出本轮 Mock 命中汇总（用于识别 0 命中未生效或熔断规则）。"""
        enabled_ids = [r["_id"] for r in self._load_rules()]
        untriggered = [rid for rid in enabled_ids if self.hit_counts.get(rid, 0) == 0]
        return {
            "enabled_rules": enabled_ids,
            "hit_counts": dict(self.hit_counts),
            "untriggered_enabled_rules": untriggered,
            "exhausted_rules": sorted(self.exhausted_rules),
            "parse_errors": self.parse_errors,
        }

    def mutate_response(
        self,
        *,
        method: str,
        path: str,
        body_text: str,
    ) -> tuple[str | None, str | None, list[str]]:
        """返回 (new_body_text, matched_rule_id, touched_keys)；未命中返回 (None, None, [])。"""
        candidates = self._match_rules(method, path)
        if not candidates:
            return None, None, []
        for rule in candidates:
            rid = rule["_id"]
            limit = rule["_limit"]
            hits = self.hit_counts.get(rid, 0)
            if hits >= limit:
                # 熔断保护：超限不再改包，但必须显式记日志告警
                if rid not in self.exhausted_rules:
                    self.exhausted_rules.add(rid)
                    self._log_event({"event": "exhausted", "rule_id": rid, "path": path, "limit": limit})
                continue
            try:
                data = json.loads(body_text)
            except json.JSONDecodeError:
                self.parse_errors += 1
                self._log_event({"event": "json_decode_error", "rule_id": rid, "path": path})
                return None, None, []
            if not isinstance(data, dict):
                self.parse_errors += 1
                self._log_event({"event": "non_dict_payload", "rule_id": rid, "path": path})
                return None, None, []
            try:
                touched = apply_dot_patch(data, rule.get("patch") or {})
            except TypeError as exc:
                self.parse_errors += 1
                self._log_event({"event": "patch_type_error", "rule_id": rid, "path": path, "error": str(exc)})
                return None, None, []
            if not touched:
                self._log_event({"event": "noop_patch", "rule_id": rid, "path": path})
                continue
            self.hit_counts[rid] = hits + 1
            self._log_hit(rid, path, touched)
            return json.dumps(data, ensure_ascii=False), rid, touched
        return None, None, []

    # --- mitmproxy hooks ---
    def load(self, loader: Any) -> None:
        loader.add_option("qa_rules", str, "", "Path to external mock_rules.json")
        loader.add_option("qa_log", str, "", "Path to external mock_hits.jsonl")

    def configure(self, updated: Any) -> None:
        from mitmproxy import ctx

        if "qa_rules" in updated and ctx.options.qa_rules:
            self.rules_path = Path(ctx.options.qa_rules)
            self._rules_sig = None
        if "qa_log" in updated and ctx.options.qa_log:
            self.close()
            self.log_path = Path(ctx.options.qa_log)
            self._log_dir_ready = False

    def done(self) -> None:
        self.close()

    def response(self, flow: Any) -> None:
        req = flow.request
        resp = flow.response
        if not resp:
            return
        # 先按 method/endpoint 过滤，未命中请求零解码（不读图片/JS/二进制响应体）
        candidates = self._match_rules(req.method, req.path)
        if not candidates:
            return
        ctype = str(resp.headers.get("content-type") or "").lower()
        if ctype and "json" not in ctype and "text" not in ctype:
            return
        raw_content = getattr(resp, "raw_content", None)
        if raw_content is not None and len(raw_content) > MAX_BODY_BYTES:
            self._log_event({"event": "skipped_large_body", "path": req.path, "bytes": len(raw_content)})
            return
        if not resp.text:
            return
        prev_exhausted = set(self.exhausted_rules)
        new_body, rid, _ = self.mutate_response(
            method=req.method,
            path=req.path,
            body_text=resp.text,
        )
        if new_body is not None and rid is not None:
            resp.text = new_body
            resp.headers["X-QA-Mock"] = rid
        elif self.exhausted_rules != prev_exhausted:
            newly = sorted(self.exhausted_rules - prev_exhausted)
            resp.headers["X-QA-Mock-Exhausted"] = ",".join(newly)


addons = [QAMockAddon()]
