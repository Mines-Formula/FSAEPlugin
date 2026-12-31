# FSAEPlugin

**Connect to Mines GlobalProtect**, then run the commands for your agent to install the Formula wiki tools.

## Install in Codex CLI

```sh
codex plugin marketplace add Mines-Formula/FSAEPlugin
codex plugin add fsae-plugin@mines-formula
```

## Install in Claude Code

```sh
claude plugin marketplace add Mines-Formula/FSAEPlugin
claude plugin install fsae-plugin@mines-formula
```

## Install in Gemini CLI

```sh
gemini extensions install https://github.com/Mines-Formula/FSAEPlugin.git
```

**Rollout prerequisite** — The team must enable and verify [the restricted HTTP route](docs/maintainers.md) before this version can connect.

## Verify and use

Stay connected to GlobalProtect. Your usual agent sign-in and tool approvals apply. No additional Formula credentials or configuration are needed.

Start a new session or restart the agent if needed. Open `/mcp` and look for `formula` (possibly prefixed by the plugin name) with `wiki_search_pages`, `wiki_grep`, `wiki_browse_hierarchy`, and `wiki_read_page`. Try asking:

> What does the wiki say about DAQ checkout?

If the server is unavailable, reconnect GlobalProtect and start a fresh session. If that fails, send the agent name and error status to a maintainer. The plugin connects to `http://fsaelinux.mines.edu:8766/mcp`. HTTP does not provide end-to-end encryption.
