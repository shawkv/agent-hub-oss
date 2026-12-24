"""story-agent LLM 客户端：条款抽取（A 档）+ 歧义检测。

接入共享韧性内核 `engines/core/llm_client.py`：
- 支持 AGENT_LLM_PROVIDERS / GLM_API_KEY / OPENCODE_API_KEY 主备网关自动切换；
- 平衡括号 JSON 提取器替代脆弱正则；
- usage 落 $STORY_AGENT_WIRE，异常向上抛由节点降级 interrupt。
路由与放行永不交给模型：本模块只产出结构化分析，判定全部在图上代码。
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

CLAUSE_TYPES = ("feature", "boundary", "ui", "tracking", "permission", "release")
SOURCES = ("tapd_description", "tapd_attachment", "tapd_comment", "lanhu", "figma", "oral", "inferred")

EXTRACT_PROMPT = """你是「跨端客户端首席架构师」兼资深需求分析师（15 年以上经验，专责把 PRD 拆成开发可执行的原子条款：理解偏差 = 返工，合并行为 = 追溯失效）。把下面的 PRD 原文拆解成原子化条款（clause）。

【硬指令（违反任何一条 = 该条作废）】
1. 每条条款必须带 anchor 字段：原文中连续出现的片段（10~40 字），用于位置回验；anchor 不在原文中命中的条款会被程序直接丢弃。
2. 禁止把多个行为合并成一条：一个条款只描述一个页面/动作/状态的一个行为。
3. 禁止推测 PRD 未写的默认行为；确需标注推断时 type 照常给，但 source.from 填 "inferred"。
4. 输出后自检一轮：逐条确认 anchor 是原文连续子串，不是你改写过的。

【输出 JSON 数组，每项 schema】
{{
  "text": "条款文本（以开发者可执行的祈使句描述）",
  "type": "feature|boundary|ui|tracking|permission|release",
  "source_from": "tapd_description|tapd_attachment|tapd_comment|lanhu|figma|oral|inferred",
  "locator": "章节或段落定位（如 章节3.2·第4段 / 评论#5 / 附件《XX》第2节）",
  "anchor": "原文连续片段",
  "priority": "P0|P1|P2"
}}

【few-shot 示例（仅示范格式，不代表本单内容）】
原文片段：「3.2 站点列表 站点列表为空时展示空态插画与「去battery-swap」按钮，点击按钮跳转地图页。」
→ [{{"text":"站点列表为空时展示空态插画与「去battery-swap」按钮","type":"boundary","source_from":"tapd_description","locator":"章节3.2·第1段","anchor":"站点列表为空时展示空态插画","priority":"P0"}},
   {{"text":"空态「去battery-swap」按钮点击后跳转地图页","type":"feature","source_from":"tapd_description","locator":"章节3.2·第1段","anchor":"点击按钮跳转地图页","priority":"P0"}}]
原文片段：「埋点：battery-swap首页曝光时上报 sw_home_show。」
→ [{{"text":"battery-swap首页曝光时上报埋点 sw_home_show","type":"tracking","source_from":"tapd_description","locator":"埋点章节","anchor":"battery-swap首页曝光时上报 sw_home_show","priority":"P1"}}]

【PRD 原文】
{doc}

只输出 JSON 数组，不要输出其他文字。"""

AMBIGUITY_PROMPT = """你是资深跨端客户端架构师，正在做开发前的需求评审。对下面的每条条款，判断是否存在两种都合理的解读。
只输出真正可能影响实现的歧义；牵强附会的自筛掉。

【条款列表】
{clauses}

只输出 JSON 数组，每项：{{"clause_id": "...", "readings": ["解读A", "解读B"], "why": "为什么两种解读会导致不同实现"}}。无歧义输出 []。"""


def available():
    return bool(resolve_providers())


def wire_summary():
    tot = summarize_wire(os.environ.get("STORY_AGENT_WIRE"))
    if not tot:
        return ""
    return f"prompt={tot['prompt_tokens']} completion={tot['completion_tokens']}"


def _extract_json(raw):
    """平衡括号提取首个合法 JSON 值（数组或对象）。"""
    return extract_json_value(raw, expected=(list, dict))


def _chat(prompt, tag, max_tokens=6000):
    extra_body = None
    # 推理模型（glm-5.3 等）思考会烧穿 max_tokens 致正文为空；STORY_LLM_THINKING=disabled
    # 配合 GLM_MODEL=glm-4.5-air 实测 25.7s 出 41 条有效 JSON（首单联调 2026-10-16）
    thinking = os.environ.get("STORY_LLM_THINKING", "").strip()
    if thinking:
        extra_body = {"thinking": {"type": thinking}}
    timeout = int(os.environ.get("STORY_LLM_TIMEOUT", "60"))
    content, _ = chat_with_failover(
        messages=[{"role": "user", "content": prompt}],
        tag=tag,
        temperature=0.2,
        max_tokens=max_tokens,
        extra_body=extra_body,
        wire_env="STORY_AGENT_WIRE",
        default_timeout=timeout,
    )
    return content


def validate_clauses(data):
    """字段级校验：LLM 产出的条款结构不合格即抛（由节点降级处理）。"""
    if not isinstance(data, list):
        raise ValueError("条款抽取结果不是数组")
    out = []
    for i, c in enumerate(data):
        if not isinstance(c, dict) or not c.get("text") or not c.get("anchor"):
            raise ValueError(f"第 {i} 条缺 text/anchor")
        if c.get("type") not in CLAUSE_TYPES:
            if c.get("type") == "inferred":
                # 模型把 source 概念误填进 type（首单联调 2026-10-16）；按抽取 prompt 语义归位
                c["type"] = "feature"
                c["source_from"] = "inferred"
            else:
                raise ValueError(f"第 {i} 条 type 非法: {c.get('type')}")
        if c.get("source_from") not in SOURCES:
            c["source_from"] = "tapd_description"
        c.setdefault("locator", "")
        c.setdefault("priority", "P1")
        out.append(c)
    return out


def extract_clauses(doc_text):
    """A 档条款抽取：返回原始条款列表（未做位置回验——回验是图上代码，永不交给模型）。"""
    rsp = _chat(EXTRACT_PROMPT.format(doc=doc_text[:20000]), "extract_clauses")
    return validate_clauses(_extract_json(rsp))


def ambiguity_check(clauses):
    """对已确认条款做歧义检测，返回 [{clause_id, readings, why}]。"""
    lines = "\n".join(f"{c['clause_id']}: {c['text']}" for c in clauses)
    rsp = _chat(AMBIGUITY_PROMPT.format(clauses=lines), "ambiguity_check", max_tokens=3000)
    data = _extract_json(rsp)
    if not isinstance(data, list):
        raise ValueError("歧义检测结果不是数组")
    return [d for d in data if isinstance(d, dict) and d.get("clause_id") and d.get("readings")]
