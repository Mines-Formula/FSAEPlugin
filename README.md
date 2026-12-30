# FSAEPlugin

Use the Mines Formula wiki in local Codex CLI, Claude Code, or Gemini CLI. Connect to **Mines GlobalProtect** and stay connected while using the tools. Install the plugin for your agent below. Your usual agent sign-in and tool approvals apply. No Formula credentials or connection setup are needed.

**Rollout:** The team must enable and verify [the restricted HTTP route](docs/maintainers.md) before this version can connect.

## Codex CLI

```sh
codex plugin marketplace add Mines-Formula/FSAEPlugin
codex plugin add fsae-plugin@mines-formula
```

## Claude Code

```sh
claude plugin marketplace add Mines-Formula/FSAEPlugin
claude plugin install fsae-plugin@mines-formula
```

## Gemini CLI

```sh
gemini extensions install https://github.com/Mines-Formula/FSAEPlugin.git
```

## Verify and use

Start a new session or restart the agent if needed. Open `/mcp` and look for `formula` (possibly prefixed by the plugin name) with `wiki_search_pages`, `wiki_grep`, `wiki_browse_hierarchy`, and `wiki_read_page`. Try asking:

> What does the wiki say about DAQ checkout?

If the server is unavailable, reconnect GlobalProtect and start a fresh session. If that fails, send the agent name and error status to a maintainer. The plugin connects to `http://fsaelinux.mines.edu/mcp`. HTTP does not provide end-to-end encryption.
