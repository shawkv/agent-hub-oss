"""在线文档抓取：钉钉/飞书/语雀等链接 → 本地 Markdown，供 S0/S1 当条款原文。

底层复用 ~/.agents/skills/web-doc-reader（Playwright + 已登录 profile）。
抓取失败一律抛错并带原因，禁止静默降级成空正文——空正文会让 S1 抽出零条款却不报错。
"""
import os
import re
import shutil
import subprocess

DOC_HOSTS = (
    "dingtalk.com", "feishu.cn", "larksuite.com", "larkoffice.com", "yuque.com",
    "notion.so", "notion.site", "docs.qq.com", "docs.google.com", "atlassian.net",
    "shimo.im", "kdocs.cn", "wps.cn", "mp.weixin.qq.com",
)
LOGIN_MARKERS = ("统一身份认证", "扫码登录", "请登录后查看", "登录后查看")
URL_RE = re.compile(r"https?://[^\s<>\"'）」】，。；、！？]+")
DEFAULT_SCRIPT = os.path.expanduser("~/.agents/skills/web-doc-reader/scripts/read-doc.mjs")
TIMEOUT = int(os.environ.get("WEBDOC_TIMEOUT", "300"))


def is_doc_url(url):
    """是否为受支持的在线文档链接（按域名后缀判断，避免误抓普通网页）。"""
    host = re.sub(r"^https?://", "", url or "").split("/")[0].lower().split(":")[0]
    return any(host == h or host.endswith("." + h) for h in DOC_HOSTS)


def find_doc_urls(text):
    """从 TAPD 描述 HTML / 纯文本里提取在线文档链接（去重、保持出现顺序）。"""
    seen, out = set(), []
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip(".,;:)]}>\"'，。；、）】")
        if url and url not in seen and is_doc_url(url):
            seen.add(url)
            out.append(url)
    return out


def strip_urls(text):
    """去掉链接后的正文——判断“正文是否只有一条外链”用它，不要用含 URL 的原始长度。"""
    return URL_RE.sub(" ", text or "")


def fetch(url, out_dir, script=None):
    """抓取一篇在线文档到 out_dir，返回 {md_path, title, chars, images}。

    out_dir 直接作为抓取输出目录（含 article.md 与 images/）。
    """
    script = script or os.environ.get("WEBDOC_SCRIPT") or DEFAULT_SCRIPT
    if not os.path.exists(script):
        raise RuntimeError(f"未安装 web-doc-reader（缺 {script}）")
    node = shutil.which("node")
    if not node:
        raise RuntimeError("未找到 node，无法抓取在线文档")

    os.makedirs(out_dir, exist_ok=True)
    cmd = [node, script, url, "--out", out_dir, "--headless", "--quiet"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"在线文档抓取超时（>{TIMEOUT}s）: {url}")

    md_path = os.path.join(out_dir, "article.md")
    if proc.returncode != 0 or not os.path.exists(md_path):
        tail = ((proc.stderr or "") + (proc.stdout or "")).strip()[-400:]
        raise RuntimeError(f"在线文档抓取失败（exit {proc.returncode}）: {tail}")

    with open(md_path, encoding="utf-8", errors="replace") as f:
        text = f.read()

    title = ""
    for line in text.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    if any(m in title for m in LOGIN_MARKERS):
        raise RuntimeError(
            f"在线文档需要登录（拿到的是登录页）: {url}；"
            f"先执行 `node {script} '{url}' --wait-login 180` 扫码一次")
    if len(text.strip()) < 200:
        raise RuntimeError(f"在线文档正文过短（{len(text)} 字符），疑似权限不足或未登录: {url}")

    img_dir = os.path.join(out_dir, "images")
    images = len([f for f in os.listdir(img_dir)]) if os.path.isdir(img_dir) else 0
    return {"md_path": md_path, "title": title, "chars": len(text), "images": images}


def note(info):
    """账本/评审包用的一行摘要。"""
    return (f"在线文档已抓取：{info.get('title') or '(无标题)'}"
            f"（{info.get('chars', 0)} 字，{info.get('images', 0)} 图）")