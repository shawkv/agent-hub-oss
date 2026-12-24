"""有界工具调用层 — 一切外部调用必须有界、失败必须显性。

replay 模式：带副作用/网络/LLM 的调用被 fixture 里的既录事实替换；
确定性判定（gate-check.sh、分支正则、lesson 文件校验）始终真实执行——
回放的价值就在复验判定代码本身。
"""
import json
import os
import re
import subprocess

from .. import safepath

HERE = os.path.dirname(os.path.abspath(__file__))
AI_KB = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, os.pardir, os.pardir))
PIPELINE_SCRIPTS = os.path.join(AI_KB, "pipeline")
BRIDGE = os.path.expanduser("~/.codex/bin/agent-bridge")
CHECKPOINT_DB = os.path.expanduser("~/.agents/bugfix-agent/checkpoints.sqlite")

BRANCH_RE = re.compile(r"^(android|flutter)-bugfix-[0-9]+/")


def sh(cmd, timeout=120):
    """有界子进程：超时/非零退出都转成显式 RuntimeError，禁止吞失败。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"工具超时({timeout}s): {' '.join(map(str, cmd))}") from e
    if r.returncode != 0:
        raise RuntimeError(
            f"工具失败(rc={r.returncode}): {' '.join(map(str, cmd))}\n{(r.stderr or r.stdout)[-500:]}")
    return r.stdout


def tapd_bug(ticket_id, ws):
    """P0：TAPD 拉单（live）。返回原文，解析交给上层。"""
    return sh([f"{BRIDGE}/tapd-api.sh", "bug", str(ticket_id), "--ws", str(ws)], timeout=60)


def branch_is_compliant(name, bug_type):
    """条件10 同源逻辑：线上单必须 android-bugfix-<短ID>/ 或 flutter-bugfix-<短ID>/ 前缀（按修复仓库定前缀）。"""
    if bug_type != "online":
        return True, "非线上单"
    return bool(BRANCH_RE.match(name or "")), "(android|flutter)-bugfix-<短ID>/"


def gate_check(gate_input, run_dir):
    """P6：组装 gate-input.json → 跑 gate-check.sh（确定性判定，永不被 replay 替换）。"""
    # 内联防护：run_dir 须绝对路径且无 '..' 段（路径穿越高危修复）
    run_dir = os.path.normpath(str(run_dir or ""))
    if not os.path.isabs(run_dir) or ".." in run_dir.split(os.sep):
        raise ValueError(f"非法 run_dir: {run_dir!r}")
    os.makedirs(run_dir, exist_ok=True)
    path = os.path.join(run_dir, "gate-input.json")
    with open(path, "w") as f:
        json.dump(gate_input, f, ensure_ascii=False, indent=2)
    script = os.path.join(PIPELINE_SCRIPTS, "gate-check.sh")
    try:
        r = subprocess.run([script, path], capture_output=True, text=True, timeout=60)
        output = r.stdout
        verdict = "GO" if r.returncode == 0 else "NO-GO"
    except subprocess.TimeoutExpired:
        raise RuntimeError("gate-check.sh 超时(60s)")
    return {"verdict": verdict, "exit_code": r.returncode, "output": output,
            "input_path": path}


def ledger_init(run_id, ticket_title):
    """账本落盘目录：private/reports/pipeline-runs/<run_id>/stages.md（run_id 内联白名单净化）。"""
    # 内联防护：run_id 只允许 [A-Za-z0-9._-] 单段（路径穿越高危修复）
    if not re.fullmatch(r"[A-Za-z0-9._-]+", str(run_id or "")) or ".." in str(run_id):
        raise ValueError(f"非法 run_id: {run_id!r}")
    d = os.path.join(AI_KB, "private", "reports", "pipeline-runs", run_id)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "stages.md")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(f"# RUN {run_id} {ticket_title}\n\n> bugfix-agent v0.1 图化运行账本"
                    "（没有记录=没有发生）\n\n")
    return p


def ledger_write(path, stage, lines):
    """追加一节；同 stage 重跑只替换「最后一次」出现的旧节，不吞并相邻节
    （重试链上 NO-GO 处置等中间记录必须留痕——没有记录=没有发生）。"""
    marker = f"\n## {stage}\n"
    with open(path, "r+") as f:
        body = f.read()
        if marker in body:
            head, tail = body.rsplit(marker, 1)
            rest = tail.split("\n## ", 1)      # 旧节内容到下一个节标题为止
            body = head.rstrip() + "\n"
            if len(rest) > 1:                  # 旧节后面还有兄弟节，保住它们
                body += "\n## " + rest[1]
        f.seek(0)
        f.write(body + marker + "\n".join(lines) + "\n")
        f.truncate()


def lesson_check(rel_path):
    """条件11 同源逻辑：lesson 存在 + 规则化完整 + 落规则已勾（路径限制在 AI-KB 内）。"""
    if not rel_path:
        return {"passed": False, "reason": "lesson.path 为空"}
    p = safepath.safe_under(AI_KB, rel_path, "lesson.path")
    if not os.path.isfile(p):
        return {"passed": False, "reason": f"文件不存在: {rel_path}"}
    text = open(p, encoding="utf-8").read()
    if "## 规则化" not in text or "INSTEAD" not in text:
        return {"passed": False, "reason": "规则化段不完整（缺 WHEN/DON'T/INSTEAD）"}
    tail = text.split("## 是否已落规则")[-1]
    boxes = re.findall(r"- \[([ x])\]", tail)
    if not boxes:
        return {"passed": False, "reason": "无落规则检查框"}
    if "x" not in boxes:
        return {"passed": False, "reason": "落规则检查框全部未勾选"}
    return {"passed": True, "reason": f"{boxes.count('x')}/{len(boxes)} 已落"}


def worktree_for_branch(repo, branch):
    """按分支定位 linked worktree（AGENTS.md 纪律：AI 修复在独立 worktree）。
    1082501 实测教训：execute 若在主工作区跑 add/commit，会把用户 Android Studio
    工作区的脏文件提交到用户分支（本次被 pre-commit 钩子拦截，未遂）。"""
    try:
        out = sh(["git", "-C", str(repo), "worktree", "list", "--porcelain"],
                 timeout=30)
    except Exception:
        return None
    cur = {}
    for ln in out.splitlines() + [""]:
        if not ln.strip():
            wt = cur.get("worktree")
            br = (cur.get("branch") or "").removeprefix("refs/heads/")
            if wt and br == branch:
                return wt
            cur = {}
            continue
        k, _, v = ln.partition(" ")
        cur[k] = v
    return None


def write_ops_commands(state):
    """P8：组装写操作命令序列（只在闸门② approved 后可达/可执行）。"""
    branch = state["branch"]["name"]
    repo = git_repo_dir(state["project"]["repo_path"])
    wt = worktree_for_branch(repo, branch)
    if wt:
        repo = wt
    t = state["ticket"]
    return [
        ["git", "-C", repo, "add", "-A"],
        ["git", "-C", repo, "commit", "-m",
         f"fix({t.get('short_id', '')}): {t.get('title', '')[:50]}"],
        ["git", "-C", repo, "push", "origin", branch],
        ["python3", f"{BRIDGE}/../gitlab_mr_automation.py", "open-mr"],
    ]


def git_repo_dir(repo_path):
    """仓库目录解析：main-app 类项目 .git 在 <root>/host（profile repo.git_dir）。
    根目录可能存在损坏的空 .git（1082501 实测：目录存在但 rev-parse 失败），
    因此以 git rev-parse 实测有效为准，无效回退 host/。"""
    import subprocess
    from pathlib import Path

    def _valid(d):
        try:
            r = subprocess.run(["git", "-C", str(d), "rev-parse", "--git-dir"],
                               capture_output=True, timeout=15)
            return r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    root = Path(repo_path)
    if _valid(root):
        return str(root)
    host = root / "host"
    if _valid(host):
        return str(host)
    return str(root)


# ============ P9 提测表自动化（打通 bug 流水线最后一公里） ============

DEFECT_CAUSE_DEFAULT = "软件类 > 前端类 > merchant-app功能bug"
ONLINE_SUBMIT_STATUS = "acknowledged"      # 线上单：已提测（线上）
ITERATION_SUBMIT_STATUS = "resolved"       # 迭代单：已解决交测

# 线上单流转（unconfirmed→acknowledged）表单必填字段（TAPD workflows/all_transitions 实时定义；
# 关联需求=BugStoryRelation_relative_id 走 relations API，见 story_relation 特殊键）
ONLINE_REQUIRED_FIELDS = ("current_owner", "custom_field_12", "custom_field_14",
                          "custom_field_23", "custom_field_38", "custom_field_10",
                          "custom_field_31", "custom_field_32", "custom_field_40",
                          "custom_field_24")


def _clip(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def git_blame_intro_date(repo_path, rel_file, branch=None):
    """修复文件最早提交日期（git log --follow 取首条 %ad），作为问题代码引入时间默认值。

    1086235 实测坑：repo_path 可能是模块目录/带 host/ 的 main-app 布局，
    且 diff_audit 里的文件路径带模块前缀——逐级剥前缀重试，取到即用；
    全部失败返回 ""（由闸门③必填检查显性暴露，禁止静默缺字段）。"""
    repo = git_repo_dir(repo_path)
    if branch:
        wt = worktree_for_branch(repo, branch)
        if wt:
            repo = wt
    parts = str(rel_file).strip().split("/")
    candidates = []
    while parts:
        candidates.append("/".join(parts))
        parts = parts[1:]
    for cand in candidates:
        try:
            out = sh(["git", "-C", repo, "log", "--follow", "--date=short",
                      "--format=%ad", "--", cand], timeout=30)
        except Exception:
            continue
        dates = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if dates:
            return min(dates)
    return ""


NO_RELATED_STORY = "无关联需求"
# 工作区占位需求「无关联需求（流程必填使用，请勿删除）」——找不到引入需求的单关联它，
# 流转表单必填红框即满足（1085547 口径，用户 2026-11-02 确认；该需求为已拒绝态，详情页
# 「需求」页签会显示"暂无需求"属正常过滤现象，关联是否生效以 relations 回读为准）
NO_RELATED_STORY_ID = "1000000001"


def story_url(ws, story_id):
    """TAPD 需求详情页链接（与官方 MCP 的 URL 拼法一致）。"""
    return f"https://tickets.example.com/{ws}/prong/stories/view/{story_id}"


def _story_keywords(title, summary=""):
    """从工单标题/根因摘要提取需求搜索关键词，返回 (完整词, 滑窗词)。

    1085726 误关联复盘：租户名/工单号/运维群等元数据词会命中同租户的一切需求，
    必须剔除（含与描述粘连时的子串剥离，租户名单见 stop，可续补）；
    只保留描述性功能词 + 3 字滑窗兜底。"""
    meta_pat = re.compile(
        r"\d+[A-Za-z]?\d*|-+[A-Za-z]\d|Bug转需求|产品设计|安卓开发|UI设计|需求评审|测试环境"
        r"|主管对接群|运维群|适配|专项|定制|内测|灰度|迭代|V\d+|v\d+")
    stop = {"中云出行", "迅美出行", "小城共享出行", "坦途出行", "ExampleApp出行", "氢马儿",
            "虾米电单车", "那海智行", "安康出行", "牡单行", "喜宝达", "呼吁出行"}
    text = f"{title or ''} {summary or ''}"
    raw = [t for t in re.split(r"[\s\-—_/\\【】\[\]（）()，,。.、:：;；!！?？\"'“”]+", text) if t]
    # 租户名常与描述粘连（如「中云出行绘制停车点时候」），先做子串剥离
    cleaned = []
    for t in raw:
        for s in stop:
            t = t.replace(s, "")
        t = t.strip()
        if len(t) >= 2 and t not in cleaned:
            cleaned.append(t)
    seen = []
    for t in cleaned:
        if meta_pat.search(t):
            continue
        seen.append(t)
    tokens = list(seen)
    # 描述 token 的 3 字滑窗兜底（长词在需求名里做 contains 匹配通常打不中，滑窗能凑出功能词；
    # 注意窗口必然是父 token 的子串，去重只按 seen 精确等值）。
    # 返回 (完整词, 滑窗词)：评分时完整词权重高（滑窗易误伤，见 find_related_story）
    for t in cleaned:
        if len(t) < 4:
            continue
        for i in range(len(t) - 2):
            w = t[i:i + 3]
            if not meta_pat.search(w) and w not in seen:
                seen.append(w)
    windows = [w for w in seen if w not in tokens]
    return tokens, windows[: max(0, 10 - len(tokens))]


def find_related_story(ws, title, summary="", since_days=None, created_before=None):
    """搜"引入该缺陷"的候选需求（只出候选，不直接关联——1085726 误关联复盘后改为人工确认制）。

    语义硬规则（用户 2026-11-01 确认）：
      1. 未开始/尚未落地的需求不可能是引入需求 → 候选创建时间必须早于缺陷引入时间（created_before）；
         引入需求可能是几年前的，不做"近期"年龄下限（since_days 仅测试用）；
      2. 租户名/工单号等元数据词不参与匹配（见 _story_keywords）；
      3. 子工作项（【Bug处理】【测试执行】等带 【】 前缀的衍生单）不是需求本体，同分时让位；
      4. 无确定候选就返回 None（闸门③显示「无关联需求」，候选仅供参考）。
    """
    import datetime
    cutoff = ""
    if since_days:
        cutoff = (datetime.date.today() - datetime.timedelta(days=since_days)).isoformat()
    boundary = str(created_before or "")[:10]
    tokens, windows = _story_keywords(title, summary)
    kws = (tokens + windows)[:10]
    if not kws:
        return None
    seen = {}

    def _search(kw):
        """单关键词搜索（TAPD 列表接口单次 3-150s，并发压墙钟）。"""
        try:
            out = sh([f"{BRIDGE}/tapd-api.sh", "stories", f"--name={kw}",
                      "--ws", str(ws), "--json"], timeout=150)
            data, _ = json.JSONDecoder().raw_decode(out)
            return data.get("data") or []
        except Exception:
            return []

    import concurrent.futures as _cf
    with _cf.ThreadPoolExecutor(max_workers=min(4, max(1, len(kws)))) as _pool:
        for rows in _pool.map(_search, kws):
            for row in rows:
                st = row.get("Story") or row
                sid = str(st.get("id") or "")
                name = str(st.get("name") or "")
                created = str(st.get("created") or "")[:10]
                if not sid or not name or sid in seen:
                    continue
                if cutoff and created < cutoff:
                    continue
                if boundary and created > boundary:       # 晚于缺陷引入时间 → 不可能是引入需求
                    continue
                if any(k in name for k in ("Bug转需求", "产品设计", "测试环境")):
                    continue                              # 衍生/设计类单不是代码引入载体
                # 评分：完整词命中=3 分，滑窗命中=1 分（滑窗太泛易误伤），阈值 ≥3
                score = sum(3 for k in tokens if k in name) + sum(1 for k in windows if k in name)
                seen[sid] = {"id": sid, "name": name, "created": created, "score": score}
    if not seen:
        return None
    best = max(seen.values(), key=lambda s: (s["score"], "【" not in s["name"], s["created"]))
    if best["score"] < 3:
        return None
    best["url"] = story_url(ws, best["id"])
    return best


def bug_story_targets(ws, bug_id):
    """回读缺陷已关联的需求 id 列表（官方专用端点 bugs/get_related_stories，精确过滤）。"""
    out = sh([f"{BRIDGE}/tapd-api.sh", "bug-related-stories", str(bug_id),
              "--ws", str(ws), "--json"], timeout=60)
    data, _ = json.JSONDecoder().raw_decode(out)
    return [str(r.get("story_id") or "") for r in (data.get("data") or []) if r.get("story_id")]


def link_bug_story(ws, bug_id, story_id, dry_run=True):
    """P9：缺陷关联需求（POST relations；已关联则幂等跳过）。dry_run=True 只回命令。"""
    if str(story_id) in bug_story_targets(ws, bug_id):
        return {"dry_run": False, "skipped": True, "story_id": str(story_id)}
    cmd = [f"{BRIDGE}/tapd-api.sh", "bug-link-story", str(bug_id), str(story_id), "--ws", str(ws)]
    if dry_run:
        return {"dry_run": True, "command": sh_safe_repr(cmd)}
    out = sh(cmd + ["--yes"], timeout=60)
    return {"dry_run": False, "output": out[-400:]}


def extract_story_id(val):
    """从 story id / 需求链接 / 复合值中提取纯数字需求 ID；解析不出返回 ""（显性失败）。"""
    m = re.search(r"stories/view/(\d+)", str(val))
    if m:
        return m.group(1)
    m = re.fullmatch(r"\s*(\d{6,})\s*", str(val))
    return m.group(1) if m else ""


def build_submission_fields(state):
    """从流水线状态生成提测表拟填字段（bug_type 分流；只生成默认值，闸门③人工确认/覆盖）。

    线上单流转（unconfirmed→acknowledged）必填字段以 TAPD workflows/all_transitions
    实时定义为准：12/14/23/38/10/31/32/40/24 + current_owner + 关联需求。
    关联需求语义（1085726 误关联复盘后定稿）：story_relation 默认「无关联需求」（submit_node
    落库为占位需求 1042760）；搜索只产出 story_candidate 候选供闸门③人工参考，人工核实为
    引入需求后把 story_relation 覆盖为需求 ID 才会真正关联。"""
    st = dict(state)
    ticket = st.get("ticket", {})
    bug_type = st.get("bug_type", "online")
    rc = st.get("root_cause", {}) or {}
    da = st.get("diff_audit", {}) or {}
    files = da.get("files") or []
    first_file = files[0] if files else ""
    owner = (ticket.get("owner") or st.get("submit_owner") or "").strip()
    fields = {}
    if bug_type == "online":
        intro = ""
        if first_file:
            try:
                intro = git_blame_intro_date(st["project"]["repo_path"], first_file,
                                             branch=(st.get("branch") or {}).get("name"))
            except Exception:
                intro = ""
        impact = _clip(
            ("涉及文件: " + "; ".join(files) + "。" if files else "")
            + _clip(da.get("summary", ""), 60), 100)
        story = None
        if st.get("mode") != "replay":      # 回放纪律：网络调用只进 live（git log 本地、无副作用，保留）
            try:
                story = find_related_story(st.get("ws", ""), ticket.get("title", ""),
                                           rc.get("summary", ""),
                                           created_before=intro or None)
            except Exception:
                story = None
        fields = {
            "current_owner": owner,
            "custom_field_12": "是",                   # 代码已合入test（P8 已 merge_test）
            "custom_field_14": intro,                  # 问题代码引入时间（流转表单必填）
            "custom_field_23": "是",                   # 是否经研发部排查/处理
            "custom_field_38": _clip(rc.get("summary", ""), 200),  # 缺陷根因
            "custom_field_10": "否",                   # 修复工单引入=无关联需求
            "custom_field_31": DEFECT_CAUSE_DEFAULT,   # 缺陷产生原因
            "custom_field_32": impact,                 # 代码影响范围
            "custom_field_40": "否",                   # 是否需更新小程序
            "custom_field_24": "无须更新",              # 加灰策略
            "target_status": ONLINE_SUBMIT_STATUS,
            # 关联需求默认「无关联需求」；story_candidate 只是给闸门③人工参考的候选，
            # 人工把 story_relation 改成需求 ID 才会真正关联（1085726 误关联复盘：宁缺勿错）
            "story_relation": NO_RELATED_STORY,
            "story_candidate": story,
        }
    else:
        fields = {
            "current_owner": owner,
            "custom_field_38": _clip(rc.get("summary", ""), 200),
            "target_status": ITERATION_SUBMIT_STATUS,
        }
    fields = {k: v for k, v in fields.items() if v}
    return fields


def tapd_bug_update(ws, ticket_id, fields, dry_run=True):
    """P9：更新 TAPD bug 字段/状态。dry_run=True 只返回命令不执行（写操作须 --yes 守卫）。
    target_status=流转目标、story_relation=关联需求（relations API）、story_candidate=候选
    （仅展示），均不进 bug-update。"""
    cmd = [f"{BRIDGE}/tapd-api.sh", "bug-update", str(ticket_id), "--ws", str(ws)]
    for k, v in fields.items():
        if k in ("target_status", "story_relation", "story_candidate"):
            continue
        cmd.append(f"{k}={v}")
    if dry_run:
        return {"dry_run": True, "command": sh_safe_repr(cmd)}
    out = sh(cmd + ["--yes"], timeout=60)
    return {"dry_run": False, "output": out[-800:]}


def sh_safe_repr(cmd):
    return " ".join("'" + str(c) + "'" for c in cmd)
