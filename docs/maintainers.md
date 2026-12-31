# Maintainer guide

The plugin uses native Streamable HTTP. Codex and Claude Code load `type: http` and `url` from the packaged `.mcp.json`. Gemini CLI loads `httpUrl` from its extension manifest. The clients send no Formula credentials.

`Agent -> http://fsaelinux.mines.edu:8766/mcp -> Compose Nginx proxy -> formula-mcp:8000/mcp -> Wiki.js`

The proxy replaces incoming Authorization with the internal bearer at runtime.
The application validates it and uses its separate read-only Wiki.js credential.
Direct backend access stays on host loopback at port 8765.

**Access decision:** Anyone with equivalent network reachability may invoke the tools and read everything visible to the wiki reader. GlobalProtect does not establish Formula membership or individual attribution. Plain HTTP lacks end-to-end encryption and integrity protection. A party on the path could read or alter queries, results or tool descriptions.

## Before distributing the plugin

Deploy the [server-side Compose proxy](https://github.com/Mines-Formula/FSAE-MCP-Servers#deploy-on-fsaelinux)
first. Port 8766 defaults to loopback. Confirm that the approved server address
is restricted to the authorized network before enabling it. This proxy leaves
MFHome on port 80. Production connectivity and access controls require verification.

## Verify the route

From an authorized VPN client, expect HTTP 200 and a negotiated protocol version, without credentials:

```sh
curl -i --max-time 10 http://fsaelinux.mines.edu:8766/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"route-check","version":"1"}}}'
```

Repeat with a dummy `Authorization: Bearer invalid` and expect the same success. An unapproved Origin must fail. Confirm the same endpoint is inaccessible from outside the authorized network. Verify MFHome still works. Follow the [member instructions](../README.md) in fresh profiles and check all four tools against a known published page.

| Symptom | Check |
| --- | --- |
| DNS error, refusal or timeout | VPN, DNS, firewall and proxy reachability |
| 404, redirect or HTML | Dedicated port 8766 and exact /mcp route |
| 401 | Matching server-side bearer in both containers |
| 403 or 421 | Network policy, Origin and Host checks. Keep the allowlists narrow. |
| 400, 406 or 413 | JSON, protocol version, Accept header or 64 KiB request limit |
| 502 or 504 | Compose DNS, backend health and upstream timeouts |
| Tools visible but wiki calls fail | Backend access to Wiki.js and reader permissions |

## Rollback

Stop the dedicated proxy and follow the server rollback instructions linked above.
Restore the previous plugin revision only if its port 80 route was working.
Otherwise keep the plugin disabled until the dedicated route is verified.

## Isolated validation

With Python 3.13, run:

```sh
python -m pip install -r requirements-test.txt
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

The SDK fixture runs on loopback. To exercise native installs, put Codex CLI on PATH, set `FSAE_TEST_CODEX_DISCOVERY=1` and point `FSAE_TEST_CLAUDE_CLI` and `FSAE_TEST_GEMINI_CLI` to the executables. Claude and Gemini use scripted model replies. The separate optional `FSAE_TEST_CODEX=1` test uses an existing Codex sign-in in a temporary profile and a live model.

The port 8766 migration was also tested on a local Docker network with the Formula hostname mapped to the Compose proxy, the existing MCP application and mocked Wiki.js responses. The test used dummy secrets and loopback-only host ports. It does not establish production reachability or VPN enforcement.
