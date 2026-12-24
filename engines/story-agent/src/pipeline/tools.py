"""story-agent 有界工具层：常量区 + 子进程封装 + 账本 + TAPD story 侧拉取 + 教训检索降级。

模式照抄 bugfix-agent/src/pipeline/tools.py：有界子进程、显性失败、账本同 stage 重写保兄弟节。
红线：不做任何写操作（git/TAPD 写一律不存在于本模块）。
"""
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
AI_KB = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, os.pardir, os.pardir))
STORY_AGENT_ROOT = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir))
PIPELINE_SCRIPTS = os.path.join(AI_KB, "pipeline")
BRIDGE = os.path.expanduser("~/.codex/bin/agent-bridge")
TAPD_STORY_SH = os.path.join(STORY_AGENT_ROOT, "scripts", "tapd-story.sh")
CHECKPOINT_DB = os.path.expanduser("~/.agents/story-agent/checkpoints.sqlite")
RUNS_DIR = os.path.join(AI_KB, "private", "reports", "pipeline-runs")
LESSONS_DIR = os.path.join(AI_KB, "private", "lessons")


def sh(cmd, timeout=120):
    """有界子进程：超时/非零退出都转成显性 RuntimeError，禁止吞失败。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"工具超时({timeout}s): {' '.join(map(str, cmd))}") from e
    if r.returncode != 0:
        raise RuntimeError(
            f"工具失败(rc={r.returncode}): {' '.join(map(str, cmd))}\n{(r.stderr or r.stdout)[-500:]}")
    return r.stdout


def safe_id(raw):
    """run_id 白名单净化（照抄 bugfix-agent：防路径穿越）。"""
    s = str(raw or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", s) or ".." in s:
        raise RuntimeError(f"非法 run_id: {raw!r}")
    return s


def run_dir_of(ledger_path):
    return os.path.dirname(os.path.abspath(ledger_path))


def ledger_init(run_id, title=""):
    """创建 private/reports/pipeline-runs/<run_id>/stages.md，返回账本路径。"""
    rid = safe_id(run_id)
    d = os.path.join(RUNS_DIR, rid)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "stages.md")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# RUN {rid} {title}\n\n> story-agent 账本：没有记录 = 没有发生。判定链路产物见本目录。\n")
    return path


def ledger_write(path, stage, lines):
    """追加 `## <stage>` 节；同 stage 重跑只替换最后一次出现的旧节且保住兄弟节。"""
    with open(path, encoding="utf-8") as f:
        content = f.read()
    header = f"## {stage}"
    idx = content.rfind(f"\n{header}\n")
    if idx >= 0:
        head = content[:idx + 1]
        rest = content[idx + 1:]
        nxt = rest.find("\n## ", len(header) + 1)
        tail = rest[nxt + 1:] if nxt >= 0 else ""
        content = head + tail
    block = header + "\n" + "\n".join(lines) + "\n"
    content = content.rstrip("\n") + "\n\n" + block
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


# ---- TAPD story 侧只读拉取（全部经 tapd-story.sh / tapd-api.sh，有界 60s）----

def _tapd_json(out):
    """空/非 JSON 输出必须显性失败为 RuntimeError（S0 各拉取点按 notes 降级；
    JSONDecodeError 不是 RuntimeError，首单联调 2026-10-16 曾致整个 run 炸掉）。"""
    import json
    import re
    s = (out or "").strip()
    if not s:
        raise RuntimeError("TAPD 返回空输出，无法解析为 JSON")
    # tapd-api.sh 的 req() 用 -w "\n%{http_code}" 取状态码，但末行未真正剥离，
    # 纯 JSON 后可能跟一行 HTTP 状态码（2026-11-03 实测形如 "...}\n200"）。
    # 只剥离“整行纯三位状态码”尾巴，避免吞掉正文内容。
    s = re.sub(r"\n\d{3}$", "", s).strip()
    try:
        return json.loads(s)
    except ValueError as e:
        raise RuntimeError(f"TAPD 返回非 JSON 输出: {e}") from e


def tapd_story(story_id, ws):
    """需求单详情（tapd-api.sh story 已生产验证）。"""
    out = sh(["bash", os.path.join(BRIDGE, "tapd-api.sh"), "story", str(story_id),
              "--ws", str(ws), "--json"], timeout=60)
    return _tapd_json(out)


def tapd_comments(story_id, ws):
    """需求单评论列表（tapd-api.sh comments story 已生产验证）。"""
    out = sh(["bash", os.path.join(BRIDGE, "tapd-api.sh"), "comments", "story", str(story_id),
              "--ws", str(ws), "--json"], timeout=60)
    return _tapd_json(out)


def tapd_attachments(story_id, ws):
    """需求单附件列表（tapd-story.sh，端点待首单联调验证）。"""
    out = sh(["bash", TAPD_STORY_SH, "attachments", str(story_id), "--ws", str(ws)], timeout=60)
    return _tapd_json(out)


def tapd_relations(story_id, ws):
    """需求↔用例关联 story_tcase（tapd-story.sh，端点待首单联调验证）。"""
    out = sh(["bash", TAPD_STORY_SH, "relations", str(story_id), "--ws", str(ws)], timeout=60)
    return _tapd_json(out)


def tapd_tcases(ids, ws):
    """按 id 批量拉测试用例（tapd-story.sh，端点待首单联调验证）。"""
    if not ids:
        return {"data": []}
    out = sh(["bash", TAPD_STORY_SH, "tcases", *map(str, ids), "--ws", str(ws)], timeout=60)
    return _tapd_json(out)


# ---- 教训检索降级（rag-api.sh 属规划能力未落地，V1 用关键词 grep 09_Lessons）----

def lesson_search(keywords, limit=3):
    """关键词匹配 09_Lessons 文件名与首 60 行，返回 [{path, hit_line}]。
    降级实现：命中即挂 risk_refs；无命中返回空列表，不阻塞流程。"""
    hits = []
    kws = [k for k in (kw.strip() for kw in keywords) if len(k) >= 2][:5]
    if not kws:
        return hits
    for root, _dirs, files in os.walk(LESSONS_DIR):
        for fn in files:
            if not fn.endswith(".md"):
                continue
            p = os.path.join(root, fn)
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    head = f.read(8000)
            except OSError:
                continue
            text = fn + "\n" + head
            if any(k in text for k in kws):
                hits.append({"path": os.path.relpath(p, AI_KB), "keyword": next(k for k in kws if k in text)})
                if len(hits) >= limit:
                    return hits
    return hits
