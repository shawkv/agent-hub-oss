# One Hub — AI 工具统一入口

> 目标：skill / agent / 工作流 / 记忆 / MCP 单一真源，所有 AI 工具自动生效。
> 迭代入口只有一个：本目录（AI-KB `hub/`，git 管理）。改完跑 `sync-ai-tools.sh`，各工具即生效。
> 设计原则：**源在 git，生效在链接，漂移靠校验。**

---

## 三层架构

![One Hub 三层同步架构](../docs/diagrams/one_hub_three_layer.svg)

| 层 | 位置 | 职责 | 版本管理 |
|---|---|---|---|
| 真源层 | `AI-KB/hub/` | 唯一手改入口 | git（人提交，AI 只准备） |
| 生效中枢 | `~/.agents/` | 工具原生扫描的活目录 | 由 sync 生成，禁止手改 |
| 工具薄入口 | 各工具 config 目录 | 生成文件：工具增量规则 + 共享规则 | 由 sync 生成，禁止手改 |

## 同步机制

- **入口文件（AGENTS.md/CLAUDE.md/QWEN.md/GEMINI.md）**：生成式——`适配模板（工具标题+增量规则）+ global-rules.md（共享规则）`。生成前自动备份旧文件为 `<原文件>.hub-bak-<日期>`，不删除任何东西。
- **备份归档区**：skills/agents 侧的备份统一移入 `~/.agents/hub-bak/<工具>-<目录>/`（v3.1 起）。**不放 skills 目录内**——`*.hub-bak-*` 留在 skills 目录会被 AI 客户端当作重复技能扫描加载（2026-08-20 曾积累 334 个）。入口文件的备份仍是同目录 `<文件>.hub-bak-<日期>`（单文件，无技能扫描问题）。
- **skills / agents / memory / mcp**：真源在 `hub/`，skills/agents 用 symlink 网络分发，memory 复制分发，mcp 按工具格式生成。
- **校验**：`sync-ai-tools.sh --check` 输出每个目标的漂移状态（同步/过期/缺失/手改），退出码 = 漂移数。
- **触发**：AI-KB git `post-commit` hook 已安装——**commit 即自动 `--apply + --check`，无需手动同步**。

## 接入新工具（步骤，零脚本改动）

**原则：新增工具/模型只改 `manifest.tsv` + 新建一个 extra 文件，不碰 `sync-ai-tools.sh`。**

以接入新工具 `newtool` 为例：

1. `rules/newtool-extra.md` 新建增量规则文件（工具标题内特殊说明）；
2. `manifest.tsv` 顶部 entries 段加一行：
   `newtool	~/.newtool/AGENTS.md	全局规则（NewTool · One Hub 生成）	newtool-extra.md`
3. 若该工具有自己的 skills 目录，`---skill_dirs---` 段加一行 `~/.newtool/skills`——**51 个技能自动获得 symlink**；
4. 若该工具支持 stdio MCP，`---mcp---` 段加一行 `newtool	~/.newtool/mcp.json`；
5. `sync-ai-tools.sh --apply && sync-ai-tools.sh --check` 全绿即接入完成。

技能无需按工具逐个配置：skill_dirs 加一行即全量生效；Kimi/Qwen 原生扫描 `~/.agents/skills` 中枢，无需在 manifest 出现。

## 已覆盖工具（v3）

| 工具 | 入口 | 技能 | MCP |
|---|---|---|---|
| Codex | `~/.codex/AGENTS.md` | symlink 中枢 | config.toml 待人工合并（生成物 `--check` 提示） |
| Claude | `~/.claude/CLAUDE.md` | symlink 中枢 | Claude Desktop `claude_desktop_config.json` 已生成 |
| Kimi CLI | `~/.kimi-code/AGENTS.md` | 原生扫中枢 | 待合并 |
| Qwen | `~/.qwen/QWEN.md` | 原生扫中枢 | settings.json 含密钥，禁止自动生成，人工维护 |
| Gemini | `~/.gemini/GEMINI.md` | 原生扫中枢 | `~/.gemini/settings.json` 已生成 |
| Cursor | 复用 Codex 入口 | symlink 中枢 | `~/.cursor/mcp.json` 已生成 |
| DeepSeek(DSH) | `~/.dsh/AGENTS.md` | 原生扫中枢 | 无 MCP，统一走 `~/.codex/bin` 桥接脚本 |
| Agnes | 项目 `.agnes/` 薄入口 | symlink 中枢 | config.yaml 待人工合并 |

## 目录

```text
hub/
├── README.md                  ← 本文件
├── manifest.yaml              ← 真源→目标 映射清单（sync 的输入）
├── rules/
│   ├── global-rules.md        ← 共享规则真源（合并自各工具旧入口）
│   └── <tool>-extra.md        ← 每工具增量规则
├── adapters/
│   └── <tool>/                ← 每工具模板与目录映射
└── sync-ai-tools.sh           ← 同步器（--apply / --check）
```
