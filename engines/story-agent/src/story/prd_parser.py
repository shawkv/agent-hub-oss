"""prd_parser —— 输入 → 条款清单（A 档主力；B/C 档三角合成 V1.1 再补）。

防幻觉机械化：每条款 anchor 必须在原文中字符串命中（空白归一化），
失败 = 拒绝进清单、落「待人工确认」区——回验是代码，永不交给模型。
"""
import html as html_mod
import json
import os
import re

from ..pipeline import tools

# ---------------- HTML → 纯文本（保表格、保标题层级） ----------------

_TAG_BLOCK = re.compile(r"</?(p|div|br|h[1-6]|li|tr|table|section|blockquote)[^>]*>", re.I)
_TAG_CELL_OPEN = re.compile(r"<(td|th)[^>]*>", re.I)
_TAG_CELL_CLOSE = re.compile(r"</(td|th)>", re.I)


def html_to_text(raw_html):
    """HTML 富文本 → 结构化纯文本：块级标签断行，单元格以 | 连接保留表格。"""
    if not raw_html:
        return ""
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw_html or "", flags=re.S | re.I)
    s = _TAG_CELL_CLOSE.sub("", s)
    s = _TAG_CELL_OPEN.sub(" | ", s)
    s = _TAG_BLOCK.sub("\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_mod.unescape(s)
    s = re.sub(r"[ \t\u3000]+", " ", s)
    s = "\n".join(ln.lstrip(" |").lstrip() for ln in s.splitlines())
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def normalize_text(s):
    """空白归一化：anchor 回验用（全半角空白、换行差异不打回正确命中）。"""
    return re.sub(r"\s+", "", s or "")


def verify_anchor(anchor, *sources):
    """anchor 必须命中至少一个来源原文（空白归一化后子串匹配）。返回命中的来源名或 None。"""
    if not anchor:
        return None
    na = normalize_text(anchor)
    if len(na) < 4:            # 过短锚点命中无意义，直接拒
        return None
    for name, text in sources:
        if na and na in normalize_text(text):
            return name
    return None


# ---------------- 条款装配（抽取结果 → Clause schema） ----------------

def assemble_clauses(raw_clauses, doc_text, comment_text="", start_index=1, extra_sources=None):
    """LLM 抽取结果 → 完整 Clause；位置回验未命中 → pending_manual（禁止入清单）。
    extra_sources: [(来源名, 原文文本)]——附件文本等（来源名如 tapd_attachment:PRD.docx）。"""
    clauses, pending = [], []
    n = start_index
    srcs = [("tapd_description", doc_text)]
    if comment_text:
        srcs.append(("tapd_comment", comment_text))
    for extra_name, extra_text in extra_sources or []:
        srcs.append((extra_name, extra_text))
    for c in raw_clauses:
        if c.get("source_from") == "inferred":
            hit = "inferred"                             # inferred 条款锚点即自身陈述
        else:
            hit = verify_anchor(c.get("anchor", ""), *srcs)
        clause = {
            "clause_id": f"C-{n:03d}",
            "text": c["text"],
            "type": c["type"],
            "source": {"from": c.get("source_from", hit or "tapd_description"),
                       "locator": c.get("locator", ""),
                       "anchor": c.get("anchor", "")},
            "priority": c.get("priority", "P1"),
            "status": "draft",
            "design_refs": [],
            "risk_refs": [],
            "contract": "confirmed",
            "test_cases": [],
        }
        if hit is None:
            clause["verify_failed"] = True
            pending.append(clause)
        else:
            clauses.append(clause)
        n += 1
    return clauses, pending


def mount_risks(clauses, extra_keywords=()):
    """风险挂载降级实现：条款关键词 grep 09_Lessons，命中挂 risk_refs（不阻塞）。"""
    for c in clauses:
        kws = list(extra_keywords)
        for seg in re.split(r"[，。；、\s/]", c["text"]):
            seg = seg.strip()
            if 4 <= len(seg) <= 12:
                kws.append(seg)
        hits = tools.lesson_search(kws, limit=2)
        for h in hits:
            c["risk_refs"].append(f"lessons:{h['path']}")
    return clauses


# ---------------- 用例交叉核对（S1 内执行） ----------------

def _flatten(data, keys):
    """TAPD v2 响应可能是 data:[{Tcase:{...}}] / data:[{...}] / data:{...}，统一取列表。"""
    items = data.get("data", data) if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = [items]
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        if any(k in it for k in keys):
            out.append(it)
        else:                                  # {Tcase:{...}} 包装
            for v in it.values():
                if isinstance(v, dict) and any(k in v for k in keys):
                    out.append(v)
    return out


def flatten_tcases(api_json):
    return _flatten(api_json, ("title", "expectation", "steps"))


def flatten_relation_ids(api_json):
    """relations 响应 → 关联用例 id 列表（字段名随端点联调修正，兼容多形态）。"""
    rels = _flatten(api_json, ("tcase_id", "case_id", "to_id", "entity_id"))
    ids = []
    for r in rels:
        for k in ("tcase_id", "case_id", "to_id", "entity_id"):
            v = r.get(k)
            if v:
                ids.append(str(v))
                break
        else:
            ids.extend(str(x) for x in (r.get("tcases") or []) if x)
    seen, out = set(), []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def crosscheck(clauses, tcases, mapping_hint=None):
    """条款 × 用例映射（mapping_hint 由 GLM 提议或人工给，代码只验 ID 真实存在）。
    返回 {mapping, prd_only(条款无用例), case_only(用例无条款)}。"""
    clause_ids = {c["clause_id"] for c in clauses}
    tc_ids = {str(t.get("id", t.get("ID", ""))) for t in tcases}
    mapping = {}
    if mapping_hint:
        for tc, cls in mapping_hint.items():
            if str(tc) not in tc_ids:              # 幻觉用例 ID 拒绝进映射
                continue
            valid = [c for c in cls if c in clause_ids]
            if valid:
                mapping[str(tc)] = valid
    mapped_clauses = {c for v in mapping.values() for c in v}
    prd_only = sorted(clause_ids - mapped_clauses)
    case_only = sorted(tc_ids - set(mapping.keys()))
    return {"mapping": mapping, "prd_only": prd_only, "case_only": case_only}


# ---------------- 人审视图 ----------------

def render_review_md(clauses, pending, crosscheck_result, doc_title=""):
    lines = [f"# 条款人审视图 — {doc_title}", ""]
    lines.append(f"已入清单 {len(clauses)} 条；位置回验未命中（待人工确认，禁止直接采用）{len(pending)} 条。")
    lines.append("")
    lines.append("| ID | 条款 | 类型 | 来源 | 定位 | 优先级 | 风险 | 用例 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for c in clauses:
        lines.append(f"| {c['clause_id']} | {c['text']} | {c['type']} | {c['source']['from']} "
                     f"| {c['source']['locator']} | {c['priority']} "
                     f"| {'、'.join(c['risk_refs']) or '-'} | {'、'.join(c['test_cases']) or '-'} |")
    if pending:
        lines.append("")
        lines.append("## 待人工确认（anchor 未命中原文）")
        for c in pending:
            lines.append(f"- [{c['clause_id']}] {c['text']}（anchor 未命中：{c['source']['anchor'][:30]}…）")
    if crosscheck_result:
        lines.append("")
        lines.append("## 用例交叉核对")
        lines.append(f"- 条款无用例 {len(crosscheck_result['prd_only'])} 条：{', '.join(crosscheck_result['prd_only']) or '无'}"
                     f"（无关联测试用例的条款将由自测用例补位，标 self_generated）")
        lines.append(f"- 用例无条款 {len(crosscheck_result['case_only'])} 条：{', '.join(crosscheck_result['case_only']) or '无'}"
                     f"（PRD 缺口或用例多写 → 进评审包确认）")
    return "\n".join(lines) + "\n"


def dump_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


# ---------------- 附件下载与解析（300s 时效，立即本地化） ----------------

_URL_KEYS = ("url", "download_url", "attachment_url", "file_url")


def extract_file_text(path):
    """按扩展名解析附件文本：txt/md 直读、docx 用 python-docx（保表格）、pdf 用 pdftotext。"""
    import subprocess
    ext = os.path.splitext(path)[1].lower()
    if ext in (".txt", ".md"):
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    if ext == ".docx":
        from docx import Document
        d = Document(path)
        parts = [p.text for p in d.paragraphs if p.text]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return "\n".join(parts).strip()
    if ext == ".pdf":
        try:
            r = subprocess.run(["pdftotext", path, "-"], capture_output=True,
                               text=True, timeout=60)
        except OSError as e:
            raise RuntimeError(f"PDF 解析需 pdftotext（brew install poppler）: {e}")
        if r.returncode != 0:
            raise RuntimeError(f"pdftotext 解析失败: {(r.stderr or '')[-120:]}")
        return r.stdout.strip()
    raise RuntimeError(f"暂不支持解析 {ext or '未知类型'} 附件")


def load_attachment_texts(attachments, out_dir):
    """下载附件到 run 目录（立即本地化，防 300s 链接过期）并解析文本。
    逐条显性失败（error 字段），不阻塞主流程；replay 模式传 _local_path 跳过下载。"""
    import subprocess
    os.makedirs(out_dir, exist_ok=True)
    out = []
    for a in attachments or []:
        name = a.get("name") or a.get("filename") or f"attachment-{len(out) + 1}"
        rec = {"name": name, "text": "", "path": "", "error": ""}
        try:
            if a.get("_local_path"):                       # replay：既录本地文件
                rec["path"] = a["_local_path"]
            else:
                url = next((a[k] for k in _URL_KEYS if a.get(k)), "")
                if not url:
                    raise RuntimeError("响应中无下载链接字段（tapd-story.sh 端点待联调）")
                dest = os.path.join(out_dir, re.sub(r"[^\w.\-]+", "_", name) or "att.bin")
                r = subprocess.run(["curl", "-g", "-sS", "-f", "-L",
                                    "--connect-timeout", "10", "--max-time", "60",
                                    "-o", dest, url],
                                   capture_output=True, text=True, timeout=70)
                if r.returncode != 0:
                    raise RuntimeError(f"下载失败: {(r.stderr or r.stdout or '')[-120:]}")
                rec["path"] = dest
            rec["text"] = extract_file_text(rec["path"])
        except Exception as e:
            rec["error"] = str(e)
        out.append(rec)
    return out
