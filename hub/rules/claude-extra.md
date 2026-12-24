# Claude 增量规则（claude-extra.md）

- Claude 与 Codex 共用同一份本机私有工作流配置（`~/.claude/local-workflows` 是 symlink，指向 `~/.codex/local-workflows`）。
- 项目路径、仓库类型、构建命令维护在 `~/.claude/local-workflows/standardization/projects.json`；分支关系只维护在 `branch-matrix.json` 这一处。
- 同一项目目录下 `AGENTS.md` 与 `CLAUDE.md` 必须成对存在，核心规则一致；改一个必须同步另一个。
- 三端（Codex/Claude/Cursor）能力同步优先同源文件/软链/注册表；不能安全自动覆盖的配置输出检查报告人工确认。同步检查入口：`~/.claude/local-workflows/sync-three-clients/sync_three_clients.py`。
- 新教训优先写入模板和检查器，不靠口头记忆。
