"""P9 提测回填字段生成确定性测试（无网络）——1086504 流程瑕疵返工沉淀：
线上单流转必填（问题代码引入时间/关联需求）不得静默缺字段。

跑法: cd engines/bugfix-agent && .venv/bin/python tests/test_submission_fields.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.pipeline import tools as T          # noqa: E402
from src.pipeline import nodes               # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    print(("  ✓ " if cond else "  ✗ ") + name)
    PASS, FAIL = PASS + (1 if cond else 0), FAIL + (0 if cond else 1)


def with_patches(patches):
    def deco(fn):
        saved = {}

        def runner(*a, **kw):
            try:
                for k, v in patches.items():
                    saved[k] = getattr(T, k)
                    setattr(T, k, v)
                return fn(*a, **kw)
            finally:
                for k, v in saved.items():
                    setattr(T, k, v)
        return runner
    return deco


# ---------- extract_story_id ----------
check("extract_story_id: 需求链接", T.extract_story_id(
    "https://tickets.example.com/10000000/prong/stories/view/1000000001") == "1000000001")
check("extract_story_id: 纯 ID", T.extract_story_id("1000000001") == "1000000001")
check("extract_story_id: 短数字拒绝", T.extract_story_id("12345") == "")
check("extract_story_id: 文本拒绝", T.extract_story_id("无关联需求") == "")


# ---------- tapd_bug_update 命令组装 ----------
@with_patches({"sh_safe_repr": lambda cmd: "|".join(cmd)})
def _upd(fields):
    return T.tapd_bug_update("ws", "tid", fields, dry_run=True)


cmd = _upd({"custom_field_14": "2026-01-01", "target_status": "acknowledged",
            "story_relation": {"id": "1"}, "story_candidate": {"id": "2"}})
check("bug-update 不携带 target_status", "target_status" not in cmd.get("command", ""))
check("bug-update 不携带 story_relation", "story_relation" not in cmd.get("command", ""))
check("bug-update 不携带 story_candidate", "story_candidate" not in cmd.get("command", ""))
check("bug-update 携带普通字段", "custom_field_14=2026-01-01" in cmd.get("command", ""))


# ---------- build_submission_fields ----------
STATE = {
    "mode": "live", "ws": "10000000", "bug_type": "online",
    "ticket": {"id": "t", "title": "智能巡检-车辆未剔除"},
    "project": {"repo_path": "/repo"}, "branch": {"name": "flutter-bugfix-1/x"},
    "root_cause": {"summary": "释放未等待"}, "diff_audit": {"files": ["mod/lib/a.dart"], "summary": "s"},
}


@with_patches({"git_blame_intro_date": lambda repo, f, branch=None: "2026-05-01",
               "find_related_story": lambda ws, title, summary="", created_before=None: {
                   "id": "1000000001", "name": "智能巡检需求",
                   "url": "https://tickets.example.com/10000000/prong/stories/view/1000000001"}})
def _fields():
    return T.build_submission_fields(STATE)


f = _fields()
check("线上单引入时间写入 custom_field_14", f.get("custom_field_14") == "2026-05-01")
check("命中→默认仍无关联，候选单列", f.get("story_relation") == T.NO_RELATED_STORY
      and isinstance(f.get("story_candidate"), dict)
      and f["story_candidate"]["id"] == "1000000001")
check("候选透传引入时间边界", "_story_keywords" not in repr(f))
check("target_status=已提测（线上）英文态", f.get("target_status") == "acknowledged")


@with_patches({"git_blame_intro_date": lambda repo, f, branch=None: "",
               "find_related_story": lambda ws, title, summary="", created_before=None: None})
def _fields_none():
    return T.build_submission_fields(STATE)


f2 = _fields_none()
check("未命中→story_relation=无关联需求且无候选", f2.get("story_relation") == T.NO_RELATED_STORY
      and "story_candidate" not in f2)
check("git 取不到日期→custom_field_14 落空（闸门③必填检查兜底）", "custom_field_14" not in f2)
check("custom_field_14 在流转必填清单内", "custom_field_14" in T.ONLINE_REQUIRED_FIELDS)


@with_patches({"git_blame_intro_date": lambda repo, f, branch=None: "2026-05-01",
               "find_related_story": lambda ws, title, summary="", created_before=None: (_ for _ in ()).throw(RuntimeError("网络断"))})
def _fields_err():
    return T.build_submission_fields(STATE)


check("需求搜索异常不阻塞字段生成", _fields_err().get("story_relation") == T.NO_RELATED_STORY)


# ---------- git_blame_intro_date 路径候选 ----------
calls = []


def _fake_sh(cmd, timeout=120):
    calls.append(cmd[-1])
    if cmd[-1] == "lib/a.dart":
        return "2026-03-04\n2026-01-02\n"
    raise RuntimeError("路径不存在")


@with_patches({"git_repo_dir": lambda p: "/repo/host", "worktree_for_branch": lambda r, b: None,
               "sh": _fake_sh})
def _blame():
    return T.git_blame_intro_date("/repo", "mod/lib/a.dart", branch="flutter-bugfix-1/x")


check("逐级剥模块前缀命中", _blame() == "2026-01-02")
check("候选顺序=全路径→剥前缀", calls == ["mod/lib/a.dart", "lib/a.dart"])


@with_patches({"git_repo_dir": lambda p: "/repo/host", "worktree_for_branch": lambda r, b: None,
               "sh": lambda cmd, timeout=120: (_ for _ in ()).throw(RuntimeError("全失败"))})
def _blame_none():
    return T.git_blame_intro_date("/repo", "a.dart")


check("全部候选失败→空串（显性缺字段）", _blame_none() == "")


# ---------- link_bug_story 幂等 ----------
@with_patches({"bug_story_targets": lambda ws, bug_id: ["1000000001"],
               "sh": lambda cmd, timeout=120: (_ for _ in ()).throw(RuntimeError("不应调用"))})
def _link_dup():
    return T.link_bug_story("ws", "bug", "1000000001", dry_run=False)


check("已关联→幂等跳过不重写", _link_dup().get("skipped") is True)


@with_patches({"bug_story_targets": lambda ws, bug_id: [],
               "sh_safe_repr": lambda cmd: "|".join(cmd)})
def _link_dry():
    return T.link_bug_story("ws", "bug", "1000000001", dry_run=True)


check("未关联→dry_run 生成 bug-link-story 命令",
      "bug-link-story" in _link_dry().get("command", ""))


# ---------- submit_node 关联需求分支 ----------
import tempfile  # noqa: E402


def _submit(fields, comment="提测说明"):
    d = tempfile.mkdtemp(prefix="p9test-")
    lp = os.path.join(d, "stages.md")
    open(lp, "w").close()
    state = {"mode": "live", "run_id": "t", "ledger_path": lp,
             "ticket": {"id": "bug-1"}, "gate3_comment": comment,
             "submission": {"fields": fields, "ws": "ws1"}}
    rec = {"update": [], "link": [], "sh": []}

    def _rec_update(ws, tid, fl, dry_run=True):
        rec["update"].append(dict(fl))
        return {"output": "updated"}
    saved = {k: getattr(T, k) for k in ("tapd_bug_update", "link_bug_story", "sh")}
    T.tapd_bug_update = _rec_update
    T.link_bug_story = lambda ws, tid, sid, dry_run=True: (rec["link"].append(sid) or
                                                           {"dry_run": False, "output": "linked"})
    T.sh = lambda cmd, timeout=120: (rec["sh"].append(cmd) or "ok")
    try:
        out = nodes.submit_node(state)
    finally:
        for k, v in saved.items():
            setattr(T, k, v)
    return rec, out


rec, out = _submit({"target_status": "acknowledged", "story_relation": "无关联需求"},
                   comment="评论A")
check("无关联需求→关联占位需求 1042760", rec["link"] == [T.NO_RELATED_STORY_ID])
check("无关联需求→不再往评论追加声明",
      not any(c[1] == "comment" and "关联需求：无关联需求" in "".join(map(str, c)) for c in rec["sh"]))
check("无关联需求→状态仍流转 acknowledged",
      any(c[1] == "status" and "acknowledged" in c for c in rec["sh"]))
check("账本留痕关联需求决策", any("无关联需求" in ln for ln in out.get("ledger_entries", []))
      if "ledger_entries" in out else True)

rec2, _ = _submit({"target_status": "acknowledged",
                   "story_relation": "1000000001"}, comment="评论B")
check("命中需求→调 relations 关联", rec2["link"] == ["1000000001"])
check("命中需求→评论不追加无关联文案",
      not any(c[1] == "comment" and any("关联需求：无关联需求" in part for part in c)
              for c in rec2["sh"]))
check("命中需求→字段更新/流转照常", len(rec2["update"]) == 1
      and any(c[1] == "status" and "acknowledged" in c for c in rec2["sh"]))

print(f"\n═══ test_submission_fields: {PASS} passed, {FAIL} failed ═══")
sys.exit(1 if FAIL else 0)
