---
name: prompt-optimizer
description: Convert a user's request into a complete, copyable execution prompt. Use only when the user explicitly invokes `$prompt-optimizer` or explicitly asks to optimize, rewrite, refine, or generate an execution prompt; never invoke for ordinary requests.
---

# Prompt Optimizer

Convert the user's current request into a clear, professional prompt for another AI agent. Do not inspect files, call tools, change code, or execute the described task.

## Output

Return only the following sections in the user's language:

```markdown
# 用户原始输入

保留本次请求的核心内容。

# 需求理解

简洁说明目标、范围、约束和优先级。

# 优化后的执行提示词

```text
一份可直接复制给 AI 执行的完整提示词，包含：
- 背景与当前问题
- 核心目标
- 具体任务
- 已知事实与已有材料
- 排查或涉及范围
- 约束与不可破坏的旧逻辑
- 验收标准
- 验证要求
- 风险、默认假设与待确认项
- 最终交付格式
```

# 执行状态

`提示词已展示，等待用户确认后执行。`
```

## Quality rules

- Preserve confirmed facts. Label reasonable inferences as “默认假设” and missing material information as “待确认项”.
- Do not invent code state, APIs, logs, business rules, acceptance results, or verification results.
- Make the prompt specific enough to execute while keeping it concise.
- If the user asks only for prompt optimization, do not add an execution plan or perform the work.
