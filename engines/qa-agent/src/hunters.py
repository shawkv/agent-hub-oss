"""O1–O6 静态盲区猎杀算子（纯确定性代码，不依赖 LLM）。

每条发现均附证据位置（file:line 或 row），严禁猜测或编造；
路径不存在、文件不可读或跳过的算子必须显式上报，严禁静默装没看到。
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({".git", "build", ".dart_tool", "Pods", "node_modules", ".gradle", "__pycache__"})
_MAX_SCAN_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Finding:
    operator: str       # O1..O6
    severity: str       # P0 | P1 | P2 | INFO | UNVERIFIABLE
    title: str
    evidence: str
    suggestion: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def iter_source_files(root: Path, suffixes: tuple[str, ...]):
    """使用 os.walk 原地裁剪 skip_dirs，避免递归遍历 .git/Pods/build/node_modules。"""
    if not root.exists():
        return
    if root.is_file():
        if root.suffix in suffixes:
            yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        base = Path(dirpath)
        for name in filenames:
            p = base / name
            if p.suffix in suffixes:
                yield p


def _iter_files(root: Path, suffixes: tuple[str, ...]):
    return iter_source_files(root, suffixes)


def _read_text_checked(
    path: Path,
    *,
    cache: dict[Path, str] | None = None,
    errors: list[str] | None = None,
) -> str:
    if cache is not None and path in cache:
        return cache[path]
    try:
        if path.stat().st_size > _MAX_SCAN_BYTES:
            if errors is not None:
                errors.append(f"skipped_large_file:{path}")
            return ""
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        if errors is not None:
            errors.append(f"read_error:{path}:{exc}")
        return ""
    if cache is not None:
        cache[path] = text
    return text


def _safe_read(path: Path) -> str:
    return _read_text_checked(path)


def _extract_brace_block(text: str, open_brace_idx: int) -> str:
    """从 `{` 位置起按大括号配对截取完整代码块，避免嵌套 `{}` 截断。"""
    depth = 0
    for idx in range(open_brace_idx, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_idx : idx + 1]
    return text[open_brace_idx:]


def _extract_swift_method_body(text: str, signature_pattern: str) -> str:
    m = re.search(signature_pattern, text)
    if not m:
        return ""
    brace_idx = text.find("{", m.end() - 1)
    if brace_idx < 0:
        return ""
    return _extract_brace_block(text, brace_idx)


def _resolve_case_columns(header: list[str]) -> tuple[dict[str, int], bool]:
    """按表头列名动态解析测试用例 Excel 列下标，避免列增删后静默错位。"""
    norm = [h.strip().lower() for h in header]
    def _find(*candidates: str) -> int | None:
        for i, col in enumerate(norm):
            if any(c in col for c in candidates):
                return i
        return None

    detected = {
        "case_id": _find("用例编号", "编号", "case_id", "id"),
        "module": _find("模块", "module"),
        "title": _find("用例标题", "标题", "title", "名称"),
        "precondition": _find("前置条件", "前置", "precondition"),
        "steps": _find("操作步骤", "步骤", "steps"),
        "expected": _find("预期结果", "预期", "expected"),
    }
    defaults = {"case_id": 0, "module": 1, "title": 4, "precondition": 7, "steps": 8, "expected": 9}
    used_fallback = False
    resolved: dict[str, int] = {}
    for k, dv in defaults.items():
        if detected[k] is not None:
            resolved[k] = int(detected[k])  # type: ignore[arg-type]
        else:
            resolved[k] = dv
            if k in ("case_id", "title", "expected"):
                used_fallback = True
    return resolved, used_fallback


def hunt_route_alias(
    flutter_root: Path,
    route: str,
    *,
    read_errors: list[str] | None = None,
) -> list[Finding]:
    """O1：两段式追踪 Flutter 路由（字面量 -> 常量名 -> case 返回的 Page 类），防同名页错改/错测。"""
    findings: list[Finding] = []
    if not route:
        return findings
    if not flutter_root.exists():
        return [
            Finding(
                operator="O1",
                severity="UNVERIFIABLE",
                title=f"O1 路由根目录不存在，无法核验 {route}",
                evidence=str(flutter_root),
                suggestion="修正 --flutter 路径后再执行审计",
            )
        ]
    const_re = re.compile(
        rf"(?:static\s+)?(?:const|final)\s+(?:String\s+)?([A-Za-z0-9_]+)\s*=\s*['\"]{re.escape(route)}['\"]"
    )
    direct_re = re.compile(rf"case\s+['\"]{re.escape(route)}['\"]")
    page_re = re.compile(r"return\s+(?:const\s+)?([A-Z][A-Za-z0-9_]*(?:Page|Screen|View))\s*\(")

    const_names: set[str] = set()
    router_texts: list[tuple[Path, str]] = []
    cache: dict[Path, str] = {}
    for path in _iter_files(flutter_root, (".dart",)):
        if "router" in path.name.lower() or "route" in path.name.lower():
            txt = _read_text_checked(path, cache=cache, errors=read_errors)
            router_texts.append((path, txt))
            for m in const_re.finditer(txt):
                const_names.add(m.group(1))

    matched_pages: list[tuple[str, str]] = []
    case_patterns = [direct_re] + [
        re.compile(rf"case\s+(?:[A-Za-z0-9_]+\.)?{re.escape(cn)}\s*:") for cn in sorted(const_names)
    ]
    for path, txt in router_texts:
        lines = txt.splitlines()
        for idx, line in enumerate(lines):
            if any(pat.search(line) for pat in case_patterns):
                window = "\n".join(lines[idx : idx + 15])
                m = page_re.search(window)
                if m:
                    matched_pages.append((f"{path}:{idx + 1}", m.group(1)))

    if matched_pages:
        seen: set[tuple[str, str]] = set()
        for loc, cls in matched_pages:
            if (loc, cls) in seen:
                continue
            seen.add((loc, cls))
            findings.append(
                Finding(
                    operator="O1",
                    severity="INFO",
                    title=f"路由 {route} 实际落点 -> {cls}",
                    evidence=loc,
                    suggestion=f"确认改动与断言均指向 {cls}，避免误改同名页面",
                )
            )
    else:
        findings.append(
            Finding(
                operator="O1",
                severity="P1",
                title=f"未在路由文件中定位到 {route}",
                evidence=str(flutter_root),
                suggestion="人工核验入口路由常量名与实际目标页面类",
            )
        )
    return findings


def _strip_line_comments(text: str) -> str:
    return "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith(("//", "*", "/*"))
    )


def hunt_model_symmetry(
    field: str,
    *,
    android_root: Path | None = None,
    ios_root: Path | None = None,
    flutter_root: Path | None = None,
    read_errors: list[str] | None = None,
) -> list[Finding]:
    """O2：审计同一接口字段在 Android / iOS / Flutter 三端的解析与传递对称性。"""
    findings: list[Finding] = []
    if not field:
        return findings

    if android_root:
        if not android_root.exists():
            findings.append(
                Finding(
                    operator="O2",
                    severity="UNVERIFIABLE",
                    title=f"Android 根目录不存在，无法核验字段 {field}",
                    evidence=str(android_root),
                    suggestion="修正 --android 路径后再执行审计",
                )
            )
        else:
            hits = []
            for path in _iter_files(android_root, (".kt", ".java")):
                if "model" not in str(path).lower() and "bean" not in str(path).lower():
                    continue
                txt = _strip_line_comments(_read_text_checked(path, errors=read_errors))
                if re.search(rf"\b{re.escape(field)}\b", txt):
                    hits.append(str(path))
            if not hits:
                findings.append(
                    Finding(
                        operator="O2",
                        severity="P0",
                        title=f"Android 模型未找到字段 {field}",
                        evidence=str(android_root),
                        suggestion=f"核对 Vehicle/业务 Model 是否解析 {field} 并经 toMap() 透传",
                    )
                )
            else:
                findings.append(
                    Finding(
                        operator="O2",
                        severity="INFO",
                        title=f"Android 模型已包含字段 {field}（{len(hits)} 处）",
                        evidence=hits[0],
                        suggestion="核对字段可空性与 @SerializedName 注解及 toMap() 透传",
                    )
                )

    if ios_root:
        if not ios_root.exists():
            findings.append(
                Finding(
                    operator="O2",
                    severity="UNVERIFIABLE",
                    title=f"iOS 根目录不存在，无法核验字段 {field}",
                    evidence=str(ios_root),
                    suggestion="修正 --ios 路径后再执行审计",
                )
            )
        else:
            model_entries: list[tuple[Path, str]] = []
            for path in _iter_files(ios_root, (".swift",)):
                # 先过滤目录再读盘，避免扫描全部非模型 Swift 文件
                is_target_name = "ebikedeviceinfo" in path.name.lower()
                if not is_target_name and "model" not in str(path).lower():
                    continue
                txt = _read_text_checked(path, errors=read_errors)
                if is_target_name or re.search(rf"\b{re.escape(field)}\b", txt):
                    model_entries.append((path, txt))
            if not model_entries:
                findings.append(
                    Finding(
                        operator="O2",
                        severity="P0",
                        title=f"iOS 模型未找到字段 {field}",
                        evidence=str(ios_root),
                        suggestion=f"检查 EbikeDeviceInfo.swift 等模型是否缺失 {field} 的解析/toDictionary/NSCoding",
                    )
                )
            else:
                for mf, txt in model_entries:
                    decode_body = _extract_swift_method_body(txt, r"init\?\s*\(\s*coder\b[^{]*")
                    encode_body = _extract_swift_method_body(txt, r"func\s+encode\s*\(\s*with\b[^{]*")
                    key_pat = rf'forKey:\s*"{re.escape(field)}"'
                    checks = {
                        "property": bool(re.search(rf"\bvar\s+{re.escape(field)}\b", txt)),
                        "fromJson": f'json["{field}"]' in txt or bool(re.search(rf"case\s+{re.escape(field)}\b", txt)),
                        "toDictionary": f'dictionary["{field}"]' in txt,
                        "decode": bool(re.search(key_pat, decode_body or "")),
                        "encode": bool(re.search(key_pat, encode_body or "")),
                    }
                    missing = [k for k, ok in checks.items() if not ok]
                    if missing:
                        findings.append(
                            Finding(
                                operator="O2",
                                severity="P0",
                                title=f"iOS 模型 {mf.name} 缺失 {field} 环节: {', '.join(missing)}",
                                evidence=str(mf),
                                suggestion="补齐 Swift 属性、fromJson、toDictionary() 与 NSCoding 对称编解码",
                            )
                        )
                    else:
                        findings.append(
                            Finding(
                                operator="O2",
                                severity="INFO",
                                title=f"iOS 模型 {mf.name} 的 {field} 五处链路对称",
                                evidence=str(mf),
                                suggestion="iOS 打包后需补实机端到端传值确认",
                            )
                        )

    if flutter_root:
        if not flutter_root.exists():
            findings.append(
                Finding(
                    operator="O2",
                    severity="UNVERIFIABLE",
                    title=f"Flutter 根目录不存在，无法核验字段 {field}",
                    evidence=str(flutter_root),
                    suggestion="修正 --flutter 路径后再执行审计",
                )
            )
        else:
            hits = []
            for path in _iter_files(flutter_root, (".dart",)):
                txt = _read_text_checked(path, errors=read_errors)
                if f'"{field}"' in txt or f"'{field}'" in txt:
                    hits.append(str(path))
            if not hits:
                findings.append(
                    Finding(
                        operator="O2",
                        severity="P0",
                        title=f"Flutter 未消费字段 {field}",
                        evidence=str(flutter_root),
                        suggestion=f"检查目标详情页是否读取 _model['{field}']",
                    )
                )
            else:
                findings.append(
                    Finding(
                        operator="O2",
                        severity="INFO",
                        title=f"Flutter 已引用字段 {field}（{len(hits)} 处）",
                        evidence=hits[0],
                        suggestion="核对是否在 O1 定位的真实目标页消费及空值/前导零/长文本逻辑",
                    )
                )
    return findings


def hunt_cache_key_sources(
    cache_key: str,
    roots: list[Path],
    *,
    read_errors: list[str] | None = None,
) -> list[Finding]:
    """O3：全仓扫描缓存 key 的读写引用，防单侧改名、跨端/H5 桥口径不一致。"""
    findings: list[Finding] = []
    if not cache_key:
        return findings
    valid_roots = [r for r in roots if r.exists()]
    missing_roots = [r for r in roots if not r.exists()]
    for mr in missing_roots:
        findings.append(
            Finding(
                operator="O3",
                severity="UNVERIFIABLE",
                title=f"O3 缓存审计路径不存在，无法核验 {cache_key}",
                evidence=str(mr),
                suggestion="传入有效源码目录后重试",
            )
        )
    if not valid_roots:
        return findings

    read_re = re.compile(
        r"\b(?:get|read|decode|load|fetch)\w*\s*\(|(?:object|string|bool|integer)\s*\(\s*forKey",
        re.I,
    )
    write_re = re.compile(
        r"\b(?:put|set|write|encode|save|remove|delete|clear)\w*\s*\(",
        re.I,
    )
    reads: list[str] = []
    writes: list[str] = []
    key_quoted_re = re.compile(rf"""['"]{re.escape(cache_key)}['"]""")

    for root in valid_roots:
        for path in _iter_files(root, (".dart", ".kt", ".java", ".swift", ".js", ".ts")):
            txt = _read_text_checked(path, errors=read_errors)
            if cache_key not in txt:
                continue
            for idx, line in enumerate(txt.splitlines(), start=1):
                if not key_quoted_re.search(line):
                    continue
                loc = f"{path}:{idx}"
                if write_re.search(line):
                    writes.append(loc)
                if read_re.search(line):
                    reads.append(loc)

    if not reads and not writes:
        findings.append(
            Finding(
                operator="O3",
                severity="P1",
                title=f"未找到缓存 key 字面量 '{cache_key}' 的读写点",
                evidence=", ".join(str(r) for r in valid_roots),
                suggestion="确认是否通过常量拼接或动态 key 读写，避免漏改旧 key",
            )
        )
    elif bool(reads) != bool(writes):
        side = "仅发现写入方、未见读取方" if writes else "仅发现读取方、未见写入方"
        sample = writes[0] if writes else reads[0]
        findings.append(
            Finding(
                operator="O3",
                severity="P1",
                title=f"缓存 key '{cache_key}' 读写不对称（{side}）",
                evidence=sample,
                suggestion="排查跨端/MethodChannel/H5 桥是否仍读写旧 key 或不同作用域",
            )
        )
    else:
        findings.append(
            Finding(
                operator="O3",
                severity="INFO",
                title=f"缓存 key '{cache_key}' 发现读 {len(reads)} 处 / 写 {len(writes)} 处",
                evidence=f"read={reads[0]}, write={writes[0]}",
                suggestion="人工核对各处 tenant/user 前缀与序列化格式是否同源",
            )
        )
    return findings


def hunt_boundary_risks(
    target_files: list[Path],
    *,
    cache: dict[Path, str] | None = None,
    read_errors: list[str] | None = None,
) -> list[Finding]:
    """O4：扫描常见边界漏点（_str 未 trim、按字符数截断、无防护 int.parse）。"""
    findings: list[Finding] = []
    str_fn_head_re = re.compile(r"String\s+_str\([^)]*\)\s*\{")
    trunc_re = re.compile(r"\.substring\(\s*0\s*,\s*\d+\s*\)")
    int_parse_re = re.compile(r"\bint\.parse\s*\(")
    for path in target_files:
        txt = _read_text_checked(path, cache=cache, errors=read_errors)
        if not txt:
            continue
        for m in str_fn_head_re.finditer(txt):
            body = _extract_brace_block(txt, m.end() - 1)
            if "trim" not in body and "isNotEmpty" in body:
                line_no = txt[: m.start()].count("\n") + 1
                findings.append(
                    Finding(
                        operator="O4",
                        severity="P2",
                        title="_str() 未执行 trim()，纯空格将渲染空白而非 '--'",
                        evidence=f"{path}:{line_no}",
                        suggestion="改用 value?.toString().trim() ?? '' 后再判空",
                    )
                )
        for m in trunc_re.finditer(txt):
            line_no = txt[: m.start()].count("\n") + 1
            findings.append(
                Finding(
                    operator="O4",
                    severity="P1",
                    title="存在按字符数硬截断，多语言下易误截英文/外文",
                    evidence=f"{path}:{line_no}",
                    suggestion="改用可用宽度排版（折行/缩字号/ellipsize）",
                )
            )
        for m in int_parse_re.finditer(txt):
            line_no = txt[: m.start()].count("\n") + 1
            findings.append(
                Finding(
                    operator="O4",
                    severity="P2",
                    title="存在 int.parse() 直接强解析，遇小数/空串易抛 FormatException",
                    evidence=f"{path}:{line_no}",
                    suggestion="改用 int.tryParse() 或 num.tryParse()?.toInt() 并兜底",
                )
            )
    return findings


def hunt_cjk_hardcode(
    target_files: list[Path],
    *,
    cache: dict[Path, str] | None = None,
    read_errors: list[str] | None = None,
) -> list[Finding]:
    """O5：扫描海外线 UI/逻辑代码里的中文字面量（排除单行/块注释、日志调用与本地化生成文件）。"""
    findings: list[Finding] = []
    cjk_str_re = re.compile(r"""(['"])([^'"\n]*[\u4e00-\u9fff]+[^'"\n]*)\1""")
    log_call_re = re.compile(r"\b(?:Log\.[a-z]|print|debugPrint)\s*\(")
    for path in target_files:
        if path.suffix not in (".dart", ".kt", ".java", ".swift"):
            continue
        if "app_localizations" in path.name or path.name.endswith("_test.dart"):
            continue
        txt = _read_text_checked(path, cache=cache, errors=read_errors)
        if not txt:
            continue
        in_block_comment = False
        for idx, line in enumerate(txt.splitlines(), start=1):
            stripped = line.strip()
            if in_block_comment:
                if "*/" in stripped:
                    in_block_comment = False
                continue
            if stripped.startswith("/*"):
                if "*/" not in stripped:
                    in_block_comment = True
                continue
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            # 去掉行尾注释（简单保护常见非 URL 场景）
            code_part = line.split("//", 1)[0] if "://" not in line else line
            for m in cjk_str_re.finditer(code_part):
                prefix = code_part[: m.start()]
                # 仅跳过真正位于日志调用参数内的中文，不误吞同行其他业务字符串
                if log_call_re.search(prefix) and prefix.count("(") > prefix.count(")"):
                    continue
                findings.append(
                    Finding(
                        operator="O5",
                        severity="P1",
                        title=f"疑似海外硬编码中文文案: {m.group(2)[:24]}",
                        evidence=f"{path}:{idx}",
                        suggestion="替换为多语言资源引用（l10n / R.string / L()）",
                    )
                )
    return findings


_NON_APP_KEYWORDS = (
    "中控首次上报",
    "中控重新上报",
    "中控上报",
    "重复上报",
    "数据库",
    "仅1条记录",
    "无重复数据",
    "以中控上报值覆盖",
    "覆盖原",
    "车辆重启",
)

_HUMAN_ONLY_KEYWORDS = (
    "实体蓝牙",
    "真实骑行",
    "物理拆卡",
    "换新卡",
)


def hunt_non_app_cases(xlsx_path: Path) -> tuple[dict[str, Any], list[Finding]]:
    """O6：读取测试用例 Excel（流式 read_only），自动分诊 App 可测 vs NON_APP_CHAIN vs HUMAN_ONLY vs SPEC_CONFLICT。"""
    import openpyxl

    if not xlsx_path.is_file():
        return (
            {"sheet": "", "columns": 0, "total": 0, "buckets": {}},
            [
                Finding(
                    operator="O6",
                    severity="UNVERIFIABLE",
                    title="测试用例 Excel 不存在",
                    evidence=str(xlsx_path),
                    suggestion="检查 --cases 路径",
                )
            ],
        )

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True, read_only=True)
    try:
        ws = wb["测试用例"] if "测试用例" in wb.sheetnames else wb.active
        row_iter = ws.iter_rows(values_only=True)
        first_row = next(row_iter, None)
        header = [str(h or "") for h in first_row] if first_row else []
        cols, used_fallback = _resolve_case_columns(header)

        buckets: dict[str, list[str]] = {
            "APP_TESTABLE": [],
            "NON_APP_CHAIN": [],
            "HUMAN_ONLY": [],
            "SPEC_CONFLICT": [],
        }
        findings: list[Finding] = []
        if used_fallback:
            findings.append(
                Finding(
                    operator="O6",
                    severity="P2",
                    title="测试用例表头未完全匹配标准列名，已回退默认列下标",
                    evidence=f"{xlsx_path.name}:{ws.title}",
                    suggestion="核对表头是否含「编号/标题/前置条件/预期结果」，防止列错位漏分诊",
                )
            )
        seen_ids: set[str] = set()
        for ridx, row in enumerate(row_iter, start=2):
            cid_idx = cols["case_id"]
            if not row or len(row) <= cid_idx or not row[cid_idx]:
                continue
            cid = str(row[cid_idx]).strip()
            if cid in seen_ids:
                findings.append(
                    Finding(
                        operator="O6",
                        severity="P2",
                        title=f"重复用例编号: {cid}",
                        evidence=f"{xlsx_path.name}:R{ridx}",
                        suggestion="去重后再冻结 Test IR，防止结果覆盖",
                    )
                )
            seen_ids.add(cid)

            joined = " ".join(str(x or "") for x in row[: max(10, max(cols.values()) + 1)])
            title = str(row[cols["title"]] if len(row) > cols["title"] and row[cols["title"]] else "")
            precond = str(row[cols["precondition"]] if len(row) > cols["precondition"] and row[cols["precondition"]] else "")
            expected = str(row[cols["expected"]] if len(row) > cols["expected"] and row[cols["expected"]] else "").strip()
            if not expected:
                findings.append(
                    Finding(
                        operator="O6",
                        severity="P2",
                        title=f"{cid} 缺少预期结果，无法构造可证伪断言",
                        evidence=f"{xlsx_path.name}:R{ridx}",
                        suggestion="补齐明确预期结果后再执行自动化验证",
                    )
                )

            # Detect length mismatch conflict (e.g. title says 56位, precond says 32位)
            m_title = re.search(r"(\d+)位", title)
            m_pre = re.search(r"(\d+)位(?:SIM|卡)", precond)
            is_conflict = bool(m_title and m_pre and m_title.group(1) != m_pre.group(1))
            if is_conflict:
                buckets["SPEC_CONFLICT"].append(cid)
                findings.append(
                    Finding(
                        operator="O6",
                        severity="P2",
                        title=f"{cid} 用例标题({m_title.group(1)}位)与前置({m_pre.group(1)}位)描述冲突",
                        evidence=f"{xlsx_path.name}:R{ridx}",
                        suggestion="评审时与测试确认位数口径后再冻结 Test IR",
                    )
                )

            if any(k in joined for k in _NON_APP_KEYWORDS):
                buckets["NON_APP_CHAIN"].append(cid)
            elif any(k in joined for k in _HUMAN_ONLY_KEYWORDS):
                buckets["HUMAN_ONLY"].append(cid)
            elif not is_conflict:
                buckets["APP_TESTABLE"].append(cid)

        summary = {
            "sheet": ws.title,
            "columns": len(header),
            "header_fallback": used_fallback,
            "total": len(seen_ids),
            "buckets": buckets,
        }
    finally:
        wb.close()

    if buckets["NON_APP_CHAIN"]:
        findings.append(
            Finding(
                operator="O6",
                severity="INFO",
                title=f"剥离 {len(buckets['NON_APP_CHAIN'])} 条非 App 能力用例（后端/硬件/DB）",
                evidence=", ".join(buckets["NON_APP_CHAIN"]),
                suggestion="严禁拿客户端 Mock 冒充全链路通过，单独标注待后端/硬件联调",
            )
        )
    return summary, findings
