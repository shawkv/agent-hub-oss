"""调试探针生命周期工具（V2 P1-5，源自 1270036 实战：探针两次险些入库）。

用途：
  1. check_staged / check_commit——提交前残留探针检查（临时日志调用入库即事故）
  2. 探针登记（registry）——探针的加/摘生命周期记录在 run 目录，供一条命令复现

探针标记默认 `xLog(`（临时调试日志约定 tag，可 --tag 扩展白名单）。
"""
import json
import os
import subprocess
import time

DEFAULT_TAGS = ("xLog(",)


def _git(args, cwd):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    return r.returncode, (r.stdout or ""), (r.stderr or "")


def _scan(text, tags):
    """返回 [(tag, 行内容)]。"""
    hits = []
    for line in text.splitlines():
        for tag in tags:
            if tag in line:
                hits.append((tag, line.strip()[:120]))
                break
    return hits


def check_staged(repo=".", tags=DEFAULT_TAGS):
    """暂存区残留探针检查。返回 (clean: bool, findings: [str])。"""
    rc, out, err = _git(["diff", "--cached", "-U0"], repo)
    if rc != 0:
        return False, [f"git diff 失败: {err[-200:]}"]
    findings = [f"[staged] {t} {line}" for t, line in _scan(out, tags)]
    return (not findings), findings


def check_commit(repo=".", sha="HEAD", tags=DEFAULT_TAGS):
    """已提交内容残留探针检查。"""
    rc, out, err = _git(["show", sha, "--unified=0", "--format="], repo)
    if rc != 0:
        return False, [f"git show 失败: {err[-200:]}"]
    findings = [f"[{sha}] {t} {line}" for t, line in _scan(out, tags)]
    return (not findings), findings


def register(run_dir, action, tag, location, judge=""):
    """探针生命周期登记（加/摘记录，一条命令复现的信息基础）。"""
    os.makedirs(run_dir, exist_ok=True)
    p = os.path.join(run_dir, "probe-registry.jsonl")
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "action": action, "tag": tag,
                            "location": location, "judge": judge}, ensure_ascii=False) + "\n")
    return p


def main():
    import argparse
    ap = argparse.ArgumentParser(prog="probe")
    ap.add_argument("--repo", default=".", help="仓库工作区路径")
    ap.add_argument("--tag", action="append", default=None,
                    help="探针标记（可多次，默认 xLog( ）")
    ap.add_argument("--staged", action="store_true", help="检查暂存区残留")
    ap.add_argument("--commit", help="检查指定 commit 残留")
    args = ap.parse_args()
    tags = tuple(args.tag) if args.tag else DEFAULT_TAGS
    if args.staged:
        clean, findings = check_staged(args.repo, tags)
    elif args.commit:
        clean, findings = check_commit(args.repo, args.commit, tags)
    else:
        ap.print_help()
        return 1
    for f_ in findings:
        print(f"❌ {f_}")
    print("✅ 无探针残留" if clean else f"阻断：{len(findings)} 处探针残留，摘除后再提交")
    return 0 if clean else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
