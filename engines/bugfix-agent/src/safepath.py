"""路径边界净化 — State/journey 字段不得直通文件系统。

来源：Mimosa L3 门禁 2026-08-20 拦截 4 处路径穿越高危（tools.gate_check/ledger_init、
adb_actions.screenshot、nodes.finalize）。原则：一切来自 State 的路径分量先净化再用，
非法输入显式报错（失败要显性），绝不静默吞掉。
"""
import os
import re

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def safe_id(value, what="id"):
    """run_id/短ID 等单段标识符：白名单 [A-Za-z0-9._-]，禁路径分隔符与 ..。"""
    v = str(value or "")
    if not v or not _ID_RE.match(v) or ".." in v:
        raise ValueError(f"非法 {what}: {value!r}（仅允许 [A-Za-z0-9._-]，禁止路径穿越）")
    return v


def safe_filename(value, what="文件名"):
    """单段文件名：先 basename 化再过白名单。"""
    return safe_id(os.path.basename(str(value or "")).replace("/", "_").replace("\\", "_"), what)


def safe_under(base, rel, what="相对路径"):
    """把 rel 限制在 base 目录之内（normpath 后不得越界）。"""
    b = os.path.normpath(base)
    raw = str(rel or "")
    # 绝对路径先按真实路径归一再判定，兼容 AI-KB 这类软链接（<WORKSPACE>/AI-KB -> agent-hub）
    p = os.path.normpath(os.path.join(base, raw))
    if os.path.isabs(raw):
        p = os.path.realpath(p)
        b = os.path.realpath(b)
    if p != b and not p.startswith(b + os.sep):
        raise ValueError(f"非法 {what}: {rel!r} 越界 {b}")
    return p


def safe_outdir(value, what="输出目录"):
    """输出目录：必须绝对路径且不含 '..' 段。"""
    v = str(value or "")
    if not os.path.isabs(v) or ".." in v.split(os.sep):
        raise ValueError(f"非法 {what}: {v!r}（须绝对路径且不含 '..'）")
    return v
