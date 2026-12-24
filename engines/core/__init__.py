"""agent-hub 共享引擎内核（engines/core）。

设计目标：
1. 消灭三大引擎（bugfix-agent / story-agent / release-agent）复制粘贴式演进；
2. 把「防穿透路由」「平衡括号 JSON 校验」「主备 LLM 网关容错」「防假绿验证契约」沉淀为单一真源；
3. 零额外重型第三方依赖，任何引擎的现有 venv 与 CI 环境均可直接复用。
"""
