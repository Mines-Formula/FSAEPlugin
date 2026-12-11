# Maintainer guide

## Provision an SSH bridge

The configuration targets Linux with OpenSSH and Python 3.10 or newer. Obtain explicit approval before changing the team host, SSH configuration, or credentials. Run the isolated tests below and validate the server setup on a separate approved endpoint first.

1. Create a dedicated `fsae-mcp` service account and group with `/bin/sh` for OpenSSH's forced-command dispatch. Give it no administrative access, no usable password, and a root-owned home with no files writable by the account. Follow local PAM/account policy so public-key authentication is allowed with password login disabled.
2. Install [the bridge](../server/bridge.py) as root-owned `/opt/fsae-mcp/bridge.py` with mode `0644` and a root-owned parent directory. Install [the SSH Match block](../server/sshd_config) in the SSH daemon configuration. Check effective configuration with `sshd -t` and `sshd -T -C user=fsae-mcp,host=localhost,addr=127.0.0.1` before reloading. Confirm the account uses public-key-only auth, the intended forced command and authorized keys file, and has forwarding, TTY, tunnels, and user startup scripts disabled. Verify that the daemon-wide `PermitUserEnvironment` is `no`, that accepted client environment names are limited to harmless locale settings, and that only team-approved keys can authenticate.
3. Create `/etc/fsae-mcp` as `root:fsae-mcp` with mode `0750`. Install the authorized keys file at `/etc/fsae-mcp/authorized_keys` as `root:fsae-mcp` with mode `0640`. Add each teammate's **public key only**. Prefix each key line with `restrict` as an additional per-key restriction. Remove its line when access is revoked.
4. Using the team's approved server-side secret provisioning process, retrieve the current Formula MCP bearer from Vaultwarden and put only that bearer in `/etc/fsae-mcp/FORMULA_MCP_TOKEN` as `root:fsae-mcp` with mode `0640`. This is a maintainer step at setup and whenever the backend bearer is rotated. Teammates only need SSH key provisioning. The separate Wiki.js API token stays in the backend. Keep both values out of commands, logs, the repo, and local plugin configuration.
5. Confirm the backend is bound to host loopback at `127.0.0.1:8765/mcp` using Formula's existing stateless JSON Streamable HTTP mode. Share the verified SSH host key or trusted fingerprint with teammates through the team's approved channel. A teammate's key or agent must be usable without prompts when the plugin starts.

The bridge accepts the exact SSH command `fsae-mcp-stdio`. It sends only POST requests to the fixed loopback MCP path, using Python's direct HTTP connection and no environment proxy or redirects. The backend can return JSON or stream its reply and request-scoped notifications as SSE. Use a stateless backend that completes each reply on its original POST and needs no calls back to the client. A session closes on stdin EOF or a transport failure. A request with an ambiguous outcome is never replayed.

To support another backend response format, register its lowercase media type in `RESPONSE_HANDLERS` in [the bridge](../server/bridge.py). Its handler takes an `HTTPResponse` and yields complete UTF-8 JSON-RPC messages as bytes in wire order. Raise `BridgeError` with a client-safe message for malformed format data. The registry drives both the advertised `Accept` header and response dispatch. The bridge handles validation, notification forwarding, and response cleanup for every handler.

## Run the isolated checks

Use a Python 3.13 environment (for example a virtual environment), Docker with Linux containers, and OpenSSH. The fixture builds its own SSH server and MCP SDK server. It binds an ephemeral port on local loopback and generates disposable keys and a bearer. It does not connect to campus infrastructure.

```sh
python -m pip install -r requirements-test.txt
python -m ruff check .
python -m ruff format --check .
docker build -t fsae-plugin-ssh-fixture -f tests/Dockerfile .
FSAE_TEST_SSH=1 python -m pytest -q -s
```

In PowerShell, use `$env:FSAE_TEST_SSH = '1'` on a separate line before running pytest. To include the clean-profile Codex CLI smoke test, also set `FSAE_TEST_CODEX=1` and run with an existing Codex CLI sign-in backed by `auth.json`. The test temporarily copies that sign-in to a separate local Codex home, launches a real agent with the checkout question, and verifies the `wiki_grep` event and backend audit. It uses a local marketplace whose SSH argument vector points to the fixture with an isolated `ssh_config`. CI runs without a Codex account and skips this opt-in smoke.

The Codex smoke test answers only the Formula fixture's tool approval. On Windows, if the independent Python SDK closes the stdio pipe with native Windows OpenSSH, set `FSAE_TEST_SDK_SSH` to a compatible OpenSSH executable such as the one included with Git for Windows. Codex uses the packaged `ssh` command on PATH.

To exercise Claude Code or Gemini CLI, set `FSAE_TEST_SSH=1` and set `FSAE_TEST_CLAUDE_CLI` or `FSAE_TEST_GEMINI_CLI` to the corresponding executable path. Run `python -m pytest -q -s tests/test_agent_packages.py`. Each test installs its native package into an isolated profile, redirects only the SSH endpoint to the fixture, and uses a local scripted model endpoint. The test approves only the fixture's `wiki_grep` tool and verifies the actual backend call. It needs no Claude or Gemini account.

The macOS CI job uses the runner's built-in OpenSSH and a temporary loopback SSH daemon on a disposable runner. The SSH client has only the public key file and authenticates through an isolated local agent. That job runs the independent SDK and both scripted model tests, plus an unsigned Codex package discovery test with `FSAE_TEST_CODEX_DISCOVERY=1`. The macOS fixture needs noninteractive `sudo` for its isolated daemon. You can run the default tests on a Mac without the SSH fixture by leaving `FSAE_TEST_SSH` unset.

The SDK test prints time to initialize, time to discovery and the first search, and repeated call latency over the same SSH connection. These timings characterize the fixture. For a real-wiki comparison on approved staging, initialize fresh sessions via direct Streamable HTTP and SSH-backed stdio on the same backend snapshot. Compare tool catalogs and `wiki_grep` structured results for the same queries and paginate using the returned snapshot revision and next offset. Record SSH startup separately from repeated calls. Keep direct-call credentials on the staging server.
