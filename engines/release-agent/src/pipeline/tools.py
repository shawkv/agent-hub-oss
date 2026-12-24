"""release-agent 有界工具层（模式照抄 story-agent/tools.py）。

红线：引擎自身不做 git/上传写操作——全部发版动作由既有 release_ub_eco.py
（真源 hub/skills/shareapp-ub-eco-weekly-release/scripts/）经有界子进程执行，
引擎只编排、守卫、记账。
"""
import hashlib
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
AI_KB = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, os.pardir, os.pardir))
RELEASE_ROOT = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir))
RELEASE_SCRIPT = os.path.join(AI_KB, "hub", "skills", "shareapp-ub-eco-weekly-release",
                              "scripts", "release_ub_eco.py")
CHECKPOINT_DB = os.path.expanduser("~/.agents/release-agent/checkpoints.sqlite")
RUNS_DIR = os.path.join(AI_KB, "private", "reports", "pipeline-runs")

PHASE_TIMEOUT = {"0": 600, "1": 900, "2": 1800, "3": 5400, "4": 3600}


def sh(cmd, timeout=600):
    """有界子进程：超时/非零退出转显性 RuntimeError，禁止吞失败。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"工具超时({timeout}s): {e.cmd}") from e
    return r


def safe_id(raw):
    s = str(raw or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", s) or ".." in s:
        raise RuntimeError(f"非法 run_id: {raw!r}")
    return s


def run_release_phase(p_from, p_to, extra_args=()):
    """执行既有 ub-eco 脚本的指定阶段（有界子进程，显性失败）。
    返回 {rc, output_tail}；rc!=0 不抛异常——由守卫判定（新鲜度阻断是正常业务态）。"""
    cmd = ["python3", RELEASE_SCRIPT, "--from-phase", str(p_from), "--to-phase", str(p_to),
           *map(str, extra_args)]
    timeout = max(PHASE_TIMEOUT.get(str(p_from), 600), PHASE_TIMEOUT.get(str(p_to), 600))
    r = sh(cmd, timeout=timeout)
    return {"rc": r.returncode, "output_tail": (r.stdout or "")[-4000:], "cmd": " ".join(cmd)}


def ledger_init(run_id, title=""):
    rid = safe_id(run_id)
    d = os.path.join(RUNS_DIR, rid)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "stages.md")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# RUN {rid} {title}\n\n> release-agent 账本：没有记录 = 没有发生。\n")
    return path


def ledger_write(path, stage, lines):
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
    content = content.rstrip("\n") + "\n\n" + header + "\n" + "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
