"""LLM 分析节点客户端 — 只产出结构化分析，路由与放行永不交给模型。

接入共享韧性内核 `engines/core/llm_client.py`：
- 支持 AGENT_LLM_PROVIDERS / GLM_API_KEY / OPENCODE_API_KEY 主备网关自动切换；
- 平衡括号 JSON 提取器替代脆弱正则；
- 无可用供应商时调用方降级为 interrupt 向驱动会话索要，不阻塞图。
"""
import os
import sys

_ENGINES_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _ENGINES_ROOT not in sys.path:
    sys.path.insert(0, _ENGINES_ROOT)

from core.llm_client import (  # noqa: E402
    DEFAULT_GLM_BASE_URL,
    DEFAULT_GLM_MODEL,
    chat_with_failover,
    extract_json_value,
    resolve_providers,
    summarize_wire,
)

BASE_URL = os.environ.get("GLM_BASE_URL", DEFAULT_GLM_BASE_URL)
MODEL = os.environ.get("GLM_MODEL", DEFAULT_GLM_MODEL)
FOUR_STATES = ("ROOT_CAUSE_CONFIRMED", "PARTIALLY_CONFIRMED", "SUSPECTED", "UNKNOWN")


def available():
    return bool(resolve_providers())


def wire_summary(path=None):
    """汇总 wire.jsonl：{calls, prompt_tokens, completion_tokens, total_tokens}；无记录返回 None。"""
    p = path or os.environ.get("BUGFIX_AGENT_WIRE", "")
    return summarize_wire(p)


DIAGNOSE_PROMPT = """你是「跨端客户端首席架构师」（15 年以上 Android/iOS/Flutter 一线研发经验，专责疑难 Bug 根因定位与稳定性治理）。只依据给定材料输出结论，不得编造；证据不足时降级 root_cause_state，禁止靠推测升级。
材料：
{material}

输出严格 JSON（不要 markdown 代码块）：
{{"root_cause_state": "<四态之一: ROOT_CAUSE_CONFIRMED|PARTIALLY_CONFIRMED|SUSPECTED|UNKNOWN>",
  "summary": "<根因一句话，指到代码/链路级>",
  "evidence_note": "<支撑该结论的证据清单，分号分隔>",
  "missing": "<尚缺什么证据才能升到 CONFIRMED；已 CONFIRMED 则写 无>"}}
注意：报错位置、页面表现、刷新/重试掩盖都不算根因。静态推断未闭环时禁止给 CONFIRMED。"""


def _extract_json(raw):
    """平衡括号提取第一个合法 JSON 对象；失败显式报错。"""
    return extract_json_value(raw, expected=dict)


def diagnose(material_text):
    """根因四态候选分析。返回 dict；解析失败显式抛错。"""
    content, _ = chat_with_failover(
        messages=[{"role": "user",
                   "content": DIAGNOSE_PROMPT.format(material=material_text[:8000])}],
        tag="diagnose",
        temperature=0.2,
        max_tokens=4000,   # 思考型模型：预算须覆盖 reasoning+正文
        wire_env="BUGFIX_AGENT_WIRE",
    )
    data = _extract_json(content)
    if data.get("root_cause_state") not in FOUR_STATES:
        raise ValueError(f"根因状态非法: {data.get('root_cause_state')}")
    return data


def review_note(diff_summary):
    """审查节点辅助：对 diff 摘要给出风险提示（结论仍由人/规则定）。"""
    content, _ = chat_with_failover(
        messages=[{"role": "user",
                   "content": "你是资深跨端客户端架构师，正在对修复 diff 做对抗式审查。"
                              "对以下修复 diff 摘要列出最多5条风险点"
                              "（崩溃/生命周期/线程/契约/资源/兼容/漏测），无风险输出[]：\n"
                              + diff_summary[:6000]}],
        tag="review_note",
        temperature=0.2,
        max_tokens=4000,
        wire_env="BUGFIX_AGENT_WIRE",
    )
    return content.strip()


def suggest_recovery(action, failure_detail, whitelist):
    """M2 自愈建议：只在白名单内选一个恢复动作（选择权受限，执行在代码）。"""
    content, _ = chat_with_failover(
        messages=[{"role": "user",
                   "content": f"设备自动化验证中，动作 {action} 失败：{failure_detail[:500]}\n"
                              f"只能回复以下之一（不要任何其他文字）：{' / '.join(whitelist)}"}],
        tag="suggest_recovery",
        temperature=0.1,
        max_tokens=2000,
        wire_env="BUGFIX_AGENT_WIRE",
    )
    return content.strip().strip("`\"' ")
