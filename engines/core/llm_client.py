"""统一多供应商 LLM 韧性客户端与严格 JSON 提取器。

解决历史痛点：
1. 三引擎（bugfix-agent / story-agent / e2e）模型网关配置割裂（智谱 1113 余额不足时无法自动切换 OpenCode 等备选网关）；
2. 脆弱的贪婪正则 `re.search(r"\\{.*\\}", raw, re.S)` 在思考链/多段文本含额外花括号时误解析；
3. 缺少统一的 Schema 强校验与可观测 wire.jsonl 记账。

配置优先级（全引擎通用，100% 向后兼容旧 GLM_* 环境变量）：
1. AGENT_LLM_PROVIDERS（JSON 数组，显式定义主备链）：
   [{"name":"opencode","base_url":"...","api_key_env":"OPENCODE_API_KEY","model":"...","headers":{...}}]
2. AGENT_LLM_BASE_URL + AGENT_LLM_API_KEY + AGENT_LLM_MODEL（单主端点覆盖）
3. GLM_API_KEY（配合 GLM_BASE_URL / GLM_MODEL，兼容历史脚本）
4. OPENCODE_API_KEY（自动补 OpenCode Go 兼容网关与 x-opencode-session 头作为主/备端点）
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

DEFAULT_GLM_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
DEFAULT_GLM_MODEL = "glm-5.3"
DEFAULT_OPENCODE_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
DEFAULT_OPENCODE_MODEL = "deepseek-v4.1-flash"


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    api_key: str
    model: str
    headers: dict[str, str] = field(default_factory=dict)
    timeout: int = 60


def resolve_providers(
    default_timeout: int = 60,
    prefer_glm_env: bool = True,
) -> list[ProviderSpec]:
    """按优先级解析当前可用的 LLM 供应商链（主 → 备）；密钥只从 env 读取，不落日志。"""
    providers: list[ProviderSpec] = []
    seen: set[tuple[str, str, str]] = set()

    def _add(spec: ProviderSpec) -> None:
        if not spec.api_key or not spec.base_url or not spec.model:
            return
        sig = (spec.base_url.rstrip("/"), spec.model, spec.name)
        if sig in seen:
            return
        seen.add(sig)
        providers.append(spec)

    # 1. 显式多供应商链 AGENT_LLM_PROVIDERS
    raw_chain = os.environ.get("AGENT_LLM_PROVIDERS", "").strip()
    if raw_chain:
        try:
            items = json.loads(raw_chain)
        except ValueError as exc:
            raise ValueError(f"AGENT_LLM_PROVIDERS 不是合法 JSON: {exc}") from exc
        if isinstance(items, list):
            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                key = str(item.get("api_key") or "").strip()
                if not key and item.get("api_key_env"):
                    key = os.environ.get(str(item["api_key_env"]), "").strip()
                _add(ProviderSpec(
                    name=str(item.get("name") or f"provider-{idx}"),
                    base_url=str(item.get("base_url") or "").strip(),
                    api_key=key,
                    model=str(item.get("model") or "").strip(),
                    headers={str(k): str(v) for k, v in (item.get("headers") or {}).items()},
                    timeout=int(item.get("timeout") or default_timeout),
                ))

    # 2. 统一单端点覆盖 AGENT_LLM_*
    agent_key = os.environ.get("AGENT_LLM_API_KEY", "").strip()
    agent_url = os.environ.get("AGENT_LLM_BASE_URL", "").strip()
    agent_model = os.environ.get("AGENT_LLM_MODEL", "").strip()
    if agent_key and agent_url and agent_model:
        extra_headers: dict[str, str] = {}
        if "opencode.ai" in agent_url:
            extra_headers["x-opencode-session"] = os.environ.get("OPENCODE_SESSION", "agent-hub").strip() or "agent-hub"
        _add(ProviderSpec(
            name="agent-env",
            base_url=agent_url,
            api_key=agent_key,
            model=agent_model,
            headers=extra_headers,
            timeout=default_timeout,
        ))

    # 3/4. GLM 与 OpenCode 兼容回退链
    glm_key = os.environ.get("GLM_API_KEY", "").strip()
    glm_spec = ProviderSpec(
        name="glm",
        base_url=os.environ.get("GLM_BASE_URL", DEFAULT_GLM_BASE_URL).strip() or DEFAULT_GLM_BASE_URL,
        api_key=glm_key,
        model=os.environ.get("GLM_MODEL", DEFAULT_GLM_MODEL).strip() or DEFAULT_GLM_MODEL,
        timeout=default_timeout,
    ) if glm_key else None

    oc_key = os.environ.get("OPENCODE_API_KEY", "").strip()
    oc_spec = ProviderSpec(
        name="opencode",
        base_url=os.environ.get("E2E_BASE_URL", DEFAULT_OPENCODE_BASE_URL).strip() or DEFAULT_OPENCODE_BASE_URL,
        api_key=oc_key,
        model=os.environ.get("E2E_MODEL", DEFAULT_OPENCODE_MODEL).strip() or DEFAULT_OPENCODE_MODEL,
        headers={"x-opencode-session": os.environ.get("OPENCODE_SESSION", "agent-hub").strip() or "agent-hub"},
        timeout=default_timeout,
    ) if oc_key else None

    order = (glm_spec, oc_spec) if prefer_glm_env else (oc_spec, glm_spec)
    for spec in order:
        if spec is not None:
            _add(spec)

    return providers


def extract_json_value(raw: str, expected: type | tuple[type, ...] | None = None) -> Any:
    """用标准 JSONDecoder.raw_decode 做平衡括号扫描，提取第一个合法的 JSON 对象或数组。

    相比贪婪正则 `r"\\{.*\\}"`，可安全跳过前后解释文本、markdown 代码块围栏及非 JSON 花括号片段。
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("LLM 返回为空（可能 max_tokens 被思考链耗尽）")

    # 优先尝试 markdown ```json ... ``` 围栏内容，失败再回落全文扫描
    candidates: list[str] = []
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", text, re.I):
        block = m.group(1).strip()
        if block:
            candidates.append(block)
    candidates.append(text)

    decoder = json.JSONDecoder()
    expected_types: tuple[type, ...] | None = None
    if expected is not None:
        expected_types = expected if isinstance(expected, tuple) else (expected,)

    for cand in candidates:
        # 若期望 dict/list，限定起始符号提升命中精度
        starts = ("{", "[")
        if expected_types == (dict,):
            starts = ("{",)
        elif expected_types == (list,):
            starts = ("[",)
        idx = 0
        n = len(cand)
        while idx < n:
            ch = cand[idx]
            if ch in starts:
                try:
                    val, _ = decoder.raw_decode(cand, idx)
                except ValueError:
                    idx += 1
                    continue
                if expected_types is None or isinstance(val, expected_types):
                    return val
            idx += 1

    raise ValueError(f"LLM 未输出有效 JSON（期望={expected}）: {text[:200]}")


def record_wire_usage(wire_env: str, tag: str, provider: ProviderSpec, rsp: Any, duration_s: float) -> None:
    """将 token 用量与耗时追加写入 wire.jsonl；核算异常绝不阻断主流程。"""
    try:
        path = os.environ.get(wire_env, "").strip()
        if not path:
            return
        usage = getattr(rsp, "usage", None)
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tag": tag,
            "fn": tag,
            "provider": provider.name,
            "model": provider.model,
            "duration_s": round(duration_s, 2),
            "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0,
            "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0,
            "total_tokens": int(getattr(usage, "total_tokens", 0) or 0) if usage else 0,
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def summarize_wire(path: str | None) -> dict[str, int] | None:
    """汇总 wire.jsonl：{calls, prompt_tokens, completion_tokens, total_tokens}。"""
    if not path or not os.path.exists(path):
        return None
    tot = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            tot["calls"] += 1
            p = int(d.get("prompt_tokens", 0) or 0)
            c = int(d.get("completion_tokens", 0) or 0)
            t = int(d.get("total_tokens", 0) or (p + c))
            tot["prompt_tokens"] += p
            tot["completion_tokens"] += c
            tot["total_tokens"] += t
    return tot


def _default_invoke(provider: ProviderSpec, messages: list[dict], temperature: float,
                    max_tokens: int, extra_body: dict | None = None) -> Any:
    from openai import OpenAI
    kw: dict[str, Any] = {}
    if provider.headers:
        kw["default_headers"] = provider.headers
    client = OpenAI(base_url=provider.base_url, api_key=provider.api_key, timeout=provider.timeout, **kw)
    call_kw: dict[str, Any] = {}
    if extra_body:
        call_kw["extra_body"] = extra_body
    return client.chat.completions.create(
        model=provider.model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        **call_kw,
    )


def chat_with_failover(
    messages: list[dict],
    tag: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 4000,
    extra_body: dict | None = None,
    wire_env: str = "",
    default_timeout: int = 60,
    providers: Sequence[ProviderSpec] | None = None,
    invoker: Callable[..., Any] | None = None,
) -> tuple[str, ProviderSpec]:
    """按主备供应商链执行一次对话调用：前一个端点失败（超时/鉴权/余额不足/网络错）自动切换下一个。"""
    chain = list(providers) if providers is not None else resolve_providers(default_timeout=default_timeout)
    if not chain:
        raise RuntimeError("无可用 LLM 供应商：请配置 AGENT_LLM_PROVIDERS / GLM_API_KEY / OPENCODE_API_KEY")

    fn = invoker or _default_invoke
    errors: list[str] = []
    for spec in chain:
        t0 = time.time()
        try:
            rsp = fn(spec, messages, temperature, max_tokens, extra_body)
            content = (rsp.choices[0].message.content or "") if getattr(rsp, "choices", None) else ""
            if not content.strip():
                raise ValueError(f"provider={spec.name} 返回空正文")
            if wire_env:
                record_wire_usage(wire_env, tag, spec, rsp, time.time() - t0)
            return content, spec
        except Exception as exc:
            errors.append(f"{spec.name}({spec.model}): {type(exc).__name__}: {str(exc)[:180]}")

    raise RuntimeError("全部 LLM 供应商调用失败: " + " | ".join(errors))
