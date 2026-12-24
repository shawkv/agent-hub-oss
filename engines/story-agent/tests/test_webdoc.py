"""在线文档抓取工具单测（无网络：只测 URL 识别/清洗与失败路径）。
跑法: .venv/bin/python tests/test_webdoc.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.pipeline import webdoc  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


print("== is_doc_url ==")
check("钉钉", webdoc.is_doc_url("https://alidocs.dingtalk.com/i/nodes/abc"))
check("飞书", webdoc.is_doc_url("https://xxx.feishu.cn/docx/yyy"))
check("语雀", webdoc.is_doc_url("https://www.yuque.com/u/doc/abc"))
check("普通网页不是", not webdoc.is_doc_url("https://www.baidu.com/s?wd=x"))
check("空串不是", not webdoc.is_doc_url(""))
check("子域后缀不误判", not webdoc.is_doc_url("https://notdingtalk.com/i/nodes/abc"))

print("== find_doc_urls ==")
text = ("PRD https://alidocs.dingtalk.com/i/nodes/abc，另见 "
        "https://www.baidu.com/x 和 https://xxx.feishu.cn/docx/yyy。"
        "重复 https://alidocs.dingtalk.com/i/nodes/abc")
urls = webdoc.find_doc_urls(text)
check("只保留文档链接", len(urls) == 2, urls)
check("中文逗号被截断", urls[0].endswith("/abc"), urls[0])
check("中文句号被截断", urls[1].endswith("/yyy"), urls[1])
check("去重且保序", urls == ["https://alidocs.dingtalk.com/i/nodes/abc",
                            "https://xxx.feishu.cn/docx/yyy"], urls)

print("== strip_urls ==")
plain = webdoc.strip_urls("PRD https://alidocs.dingtalk.com/i/nodes/abc 结束")
check("链接被去掉", "dingtalk" not in plain, plain)
check("正文保留", "PRD" in plain and "结束" in plain, plain)

print("== fetch 失败路径 ==")
try:
    webdoc.fetch("https://alidocs.dingtalk.com/i/nodes/abc", "/tmp/wd-none", script="/nope/read-doc.mjs")
    check("缺脚本应报错", False)
except RuntimeError as e:
    check("缺脚本应报错", "web-doc-reader" in str(e), str(e))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)