---
name: cross-agent-handoff
description: '跨 Agent 会话交接/接力：额度用尽、长任务换工具、DSH↔Codex↔opencode↔Gemini 互相接手时使用。触发词：交接、接力、交给 codex、交给 opencode、换个 agent 继续、额度用完了、handoff、接手。'
---

# 跨 Agent 接力

## 选路线

| 目标 | 命令 |
|---|---|
| opencode CLI | `catchup fork deepseek --into opencode --model opencode-go/deepseek-v4.1-flash` |
| Codex CLI | `catchup fork deepseek --into codex` |
| **Codex 桌面端** | 下面「三步」 |
| 新 DSH 会话 | DSH Web UI 的 Fork；或 `catchup deepseek --last 20 --md > f.md`，新会话 `@f.md` |
| 只要结论、不要原文 | `deja handoff --harness deepseek --to <agent> --exec` |

`<src>` 取 `deepseek`(DSH) / `codex` / `opencode` / `claude` / `agy`(Gemini)；`<dst>` 同理。

## 前置（三条，别省）

1. **在项目目录执行**：catchup 默认取当前目录最新会话；别处用 `--dir <path>` 或 `catchup --all-dirs --list`。
2. **先落盘**：更新 `.agent/state.json` + `git commit`，再交接。文件是唯一无损载体。
3. **只带最近几轮**：`--last 20`；默认全量容易把新会话顶爆。

## Codex 桌面端（三步，已实测）

```bash
cd <项目> && catchup deepseek/1 --last 20 --md > /tmp/handoff.md
cat /tmp/handoff.md | codex exec --cd "$PWD" --skip-git-repo-check --sandbox read-only \
  "这是上一个 agent 的交接包。只做：①复述现状 ②下一步 ③不确定点。禁止改文件。"
open "codex://threads/<输出里的 session id>"
```

桌面端与 CLI 共用 `~/.codex/thread_history_1.sqlite`，`codex exec` 建的会话会出现在桌面端线程列表，`codex://threads/<id>` 直达。

## 坑（都踩过）

- **DSH 只能当 src**：`--into deepseek` 会报错。反向（Codex→DSH）用 `deja handoff --to deepseek`，或 `catchup fork codex` 产出 md 后在 DSH 里 `@`。
- **opencode 必带 `--model`**：默认是免费 tier `google/gemini-4-neon`，一跑就 0 额度。
- **codex 非 git 目录要 `--skip-git-repo-check`**；只读交接加 `--sandbox read-only`。
- **交接后第一句固定**：`先复述现状+列出不确定点，不要直接干活`，防止传话失真。
- 工具生成的 transcript 仍按 `lean-handoff` 的 3K 纪律裁剪后再注入。
