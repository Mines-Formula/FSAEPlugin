# FSAEPlugin

Use the Mines Formula wiki from Codex, Claude Code, or Gemini CLI. Once the team has provisioned your SSH access, install the plugin for your client, open a new session, and ask:

> What does the wiki say about DAQ checkout?

Your client discovers the Formula MCP tools during startup. It can search with `wiki_grep`, browse the hierarchy, search page titles and text, or read a page. Your client's normal tool approval settings apply.

## Install in local Codex

You need OpenSSH (`ssh`) on your local PATH, access to the campus network or VPN when required, and [noninteractive SSH access](#get-noninteractive-ssh-access) to the Formula bridge. A maintainer must deploy the bridge and authorize your public key before you can connect to the team wiki.

With a local Codex CLI that supports plugin marketplaces, run these as the installation:

```sh
codex plugin marketplace add Mines-Formula/FSAEPlugin
codex plugin add fsae-plugin@mines-formula
```

Then start a new Codex session. The plugin starts SSH on demand. You do not need to run a tunnel or setup command, obtain Docker access or an MCP bearer, or sign into a separate plugin account. Your normal Codex sign-in still applies.

## Install in Claude Code

Complete [SSH provisioning](#get-noninteractive-ssh-access) first. Add the Mines Formula marketplace and install the plugin:

```sh
claude plugin marketplace add Mines-Formula/FSAEPlugin
claude plugin install fsae-plugin@mines-formula
```

Start a new local Claude Code session and check `/mcp` for the Formula server. Claude Code uses the same SSH command as Codex. [Claude Code plugin installation](https://code.claude.com/docs/en/discover-plugins)

## Install in Gemini CLI

Complete [SSH provisioning](#get-noninteractive-ssh-access) first. Install the Formula extension and review the installation prompt:

```sh
gemini extensions install https://github.com/Mines-Formula/FSAEPlugin.git
```

Start a new local Gemini CLI session and check `/mcp` for the Formula server. The extension uses your usual Gemini CLI sign-in and local SSH access. On macOS or Linux, Gemini CLI can filter out `SSH_AUTH_SOCK`. If you use an agent there, add `IdentityAgent /absolute/path/to/agent.sock` under the Formula-specific SSH config below. Use the socket path from `printf '%s\n' "$SSH_AUTH_SOCK"` in the shell where `ssh-add -l` lists your key, and update it if your agent changes sockets. [Gemini CLI extensions](https://geminicli.com/docs/extensions/reference/) · [OpenSSH `IdentityAgent`](https://man.openbsd.org/ssh_config#IdentityAgent)

## Platform support

FSAEPlugin uses Apple's built-in OpenSSH on macOS. Follow the [macOS SSH setup](#macos-ssh-setup), then use the same installation instructions above for your client. The macOS CI job exercises the built-in SSH client with a local agent, tests Codex plugin discovery, and verifies Claude Code and Gemini CLI calls using scripted model responses. The Linux CI job runs the SSH fixture with the independent MCP Python SDK. Codex CLI, Claude Code, and Gemini CLI were also tested on Windows with native OpenSSH against an isolated MCP fixture. Other local clients that accept stdio MCP servers can use the configuration below. Hosted clients without access to your local SSH environment are outside scope.

## Get noninteractive SSH access

Complete this one-time provisioning before installing the plugin. The bridge uses the shared account name `fsae-mcp` and authenticates teammates with their individual SSH keys.

1. **Choose an SSH key.** Reuse a key approved for team use if you already have one. To create a dedicated key, make sure `$HOME/.ssh` exists and run this in PowerShell, Bash, or Zsh. Choose a passphrase and keep the private key on your machine. If the file already exists, keep it and use a different filename for a new key.

   ```sh
   ssh-keygen -t ed25519 -f "$HOME/.ssh/id_ed25519_fsae"
   ```

2. **Request bridge access.** Send a Mines Formula maintainer your **public key** file (for example, `id_ed25519_fsae.pub`) and ask them to authorize it for `fsae-mcp@fsaelinux.mines.edu`. A key that works for your personal Mines login still needs to be authorized for the bridge account. Ask the maintainer for a verified `known_hosts` entry for `fsaelinux.mines.edu` and add that line to `$HOME/.ssh/known_hosts`. If SSH reports a changed host key, confirm the change with the maintainer before updating the entry.

3. **Make your key available to OpenSSH.** If you use a passphrase, load your private key into your local SSH agent before opening Codex. Substitute the path to your existing key if you reused one. The passphrase prompt here unlocks your local key, and Codex can use it while the agent has it loaded.

   ```sh
   ssh-add "$HOME/.ssh/id_ed25519_fsae"
   ssh-add -l
   ```

   On Windows, use the OpenSSH Authentication Agent service. If it is disabled, follow Microsoft's setup instructions or ask your device administrator to enable it. On macOS or Linux, use your login session's SSH agent. If your shell has no agent, run `eval "$(ssh-agent -s)"` in Bash or Zsh before `ssh-add`, then launch Codex from that shell so it inherits the agent socket. [OpenSSH for Windows key management](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement) · [OpenSSH `ssh-add` manual](https://man.openbsd.org/ssh-add.1)

   If you use a dedicated key or have several identities in your agent, you can select the bridge key by appending this to `$HOME/.ssh/config`. For an existing key, adjust `IdentityFile` to match it.

   ```sshconfig
   Match host fsaelinux.mines.edu user fsae-mcp
       IdentityFile ~/.ssh/id_ed25519_fsae
       IdentitiesOnly yes
   ```

4. **Verify from the same environment where you’ll run Codex.** Join the campus network or VPN if required. Once the maintainer confirms provisioning, run this from the same shell you’ll use to start Codex:

   ```sh
   ssh -n -T -a -x -S none -o BatchMode=yes -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes -o PermitLocalCommand=no -o RemoteCommand=none -o ConnectTimeout=8 fsae-mcp@fsaelinux.mines.edu fsae-mcp-stdio
   ```

   A successful SSH check returns to the prompt with exit code `0` and no MCP output. Check `$LASTEXITCODE` in PowerShell or `$?` in Bash or Zsh immediately afterward. The command tests key access and bridge startup without opening an interactive shell or sending a wiki request. If it fails, see [Troubleshooting](#troubleshooting).

### macOS SSH setup

Use the login session's SSH agent and check that `command -v ssh` resolves to Apple's `/usr/bin/ssh` before launching your client. This matters when a package manager's OpenSSH appears first on your PATH. After the maintainer approves your public key and supplies the trusted host entry, add these lines to your Formula-specific `Match` block in `~/.ssh/config`:

```sshconfig
    AddKeysToAgent yes
    UseKeychain yes
```

Load the key with Apple's `ssh-add` and enter the private key passphrase in Terminal once to save it to your login keychain. Substitute your existing key path if needed.

```sh
/usr/bin/ssh-add --apple-use-keychain "$HOME/.ssh/id_ed25519_fsae"
/usr/bin/ssh-add -l
```

Run the batch-mode check above, then start Codex, Claude Code, or Gemini CLI from that macOS login session. If a client filters the agent socket, set `IdentityAgent` for just the Formula account as described in the Gemini section. The keychain holds your local SSH key passphrase. The Formula MCP bearer stays on the team server. [Apple OpenSSH and Keychain settings](https://developer.apple.com/library/archive/technotes/tn2449/_index.html)

## Use another local MCP client

Add the `formula` entry from [the plugin MCP configuration](plugins/fsae-plugin/.mcp.json) as a **stdio** server. In clients that accept an `mcpServers` object, the following is the portable subset:

```json
{
  "mcpServers": {
    "formula": {
      "command": "ssh",
      "args": [
        "-T", "-a", "-x", "-S", "none",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ClearAllForwardings=yes",
        "-o", "PermitLocalCommand=no",
        "-o", "RemoteCommand=none",
        "-o", "ConnectTimeout=8",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2",
        "fsae-mcp@fsaelinux.mines.edu",
        "fsae-mcp-stdio"
      ]
    }
  }
}
```

Pass each argument separately. Set the client's startup timeout to at least 20 seconds if configurable. If your host filters subprocess environment variables and you use a Unix SSH agent, allow it to inherit `SSH_AUTH_SOCK`. If the client runs with a different PATH, set `command` to its absolute path to OpenSSH. The independent MCP Python SDK has been tested using this command and argument vector against the fixture. Other clients use the same protocol but have their own configuration and approval controls.

## Troubleshooting

| Client log | What to check |
| --- | --- |
| `ssh` missing | OpenSSH needs to be available to the local client. If it uses a different PATH, configure its OpenSSH path. |
| `Permission denied (publickey)` | Ask the maintainer to confirm your key is authorized for the bridge. Check that your existing identity is available noninteractively and that the client can see your SSH agent. |
| `Host key verification failed` or host identification changed | Verify the current host key with the maintainer and update your trusted SSH host keys through the team's process. |
| Timeout, connection refused, or DNS failure | Verify campus or VPN connectivity and that the SSH endpoint is reachable. Report a continued failure to the maintainer. |
| Formula backend unavailable or HTTP 401 | The maintainer should check the loopback MCP service and compare the bridge's server-side bearer configuration with the container configuration. |
| Broken pipe or disconnected session | Start a new client session. A tool call interrupted by a disconnect may already have executed. The bridge never replays it. |

## Architecture and maintainers

`Local MCP stdio client → OpenSSH → forced bridge command → 127.0.0.1:8765/mcp`

The launcher is OpenSSH itself. Each MCP session uses one SSH process, with no local forwarding port. The forced command connects to the stateless Streamable HTTP backend and injects the bearer on the Linux host. It forwards tool discovery, results, and JSON-RPC errors from JSON or Server-Sent Events (SSE) responses. It also relays notifications sent on a request's event stream. Transport failures end the session. The [maintainer guide](docs/maintainers.md) covers the restricted account, key access, server deployment, and validation.

Protocol and package references. [MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [OpenAI plugin packaging](https://developers.openai.com/plugins/build/plugins) · [OpenAI local execution](https://developers.openai.com/plugins/deploy/desktop-only)
