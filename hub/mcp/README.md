# MCP 配置说明（One Hub）

真源：`mcp-servers.json`（tapd / jenkins / lanhu / playwright / context7），经 `sync-ai-tools.sh --apply` 写入 manifest 中 `---mcp---` 段的目标（cursor / gemini / claude_desktop），格式为顶层 `mcpServers`。

**Codex 是 TOML（`~/.codex/config.toml` 的 `[mcp_servers.*]`），sync 脚本不覆盖，手动维护。**

## ZCode（手动同步，2026-08-20）

**不要把 `~/.zcode/cli/config.json` 加进 manifest 的 mcp 段**：该文件还承载插件启停等状态，且用嵌套 `mcp.servers` 格式，与 sync 脚本的整文件覆写（顶层 `mcpServers`）不兼容。ZCode 的 MCP 变更手动维护，内容与 `mcp-servers.json` 保持一致即可。

当前已写入 `~/.zcode/cli/config.json` → `mcp.servers`：tapd、jenkins（含 Keychain 服务名 `codex-jenkins-mcp`）、lanhu、playwright。node_repl/computer-use 为 Codex/ChatGPT.app 专属，不迁移。

## GitLab 无 MCP

GitLab 操作走自建脚本 `~/.codex/bin/agent-bridge/gitlab-api.sh`（token 回退顺序：环境变量 → `~/.codex/gitlab.env`（当前不存在）→ `.zshrc` 的 export）。任何 AI 工具（含 ZCode）直接用 shell 调该脚本即可，不依赖 MCP。
