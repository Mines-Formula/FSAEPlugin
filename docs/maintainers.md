# Maintainer guide

The plugin uses native Streamable HTTP. Codex and Claude Code load `type: http` and `url` from the packaged `.mcp.json`. Gemini CLI loads `httpUrl` from its extension manifest. The clients send no Formula credentials.

`Agent -> http://fsaelinux.mines.edu/mcp -> restricted host proxy -> 127.0.0.1:8765/mcp -> container:8000/mcp -> Wiki.js`

The [server Compose service](https://github.com/Mines-Formula/FSAE-MCP-Servers/blob/main/compose.yml) already publishes only on loopback by default. The proxy replaces incoming Authorization with the internal bearer. The application checks it and uses its separate read-only Wiki.js credential. Keep both tokens on the server.

**Access decision:** Anyone with equivalent network reachability may invoke the tools and read everything visible to the wiki reader. GlobalProtect does not establish Formula membership or individual attribution. Plain HTTP lacks end-to-end encryption and integrity protection. A party on the path could read or alter queries, results or tool descriptions.

## Before distributing the plugin

The production proxy, network policy and route have not been verified. [The Nginx example](formula-mcp.nginx.conf) replaces the former bridge on a host with access to the loopback listener. It contains no network ACL of its own.

1. Confirm the actual proxy, active virtual host and restrictions with the server administrators. Verify that the existing network policy covers this exact route on every interface, including IPv6. If access controls are scoped to another location, apply the same approved restrictions to this location before enabling it. Stop if public access cannot be excluded. Preserve MFHome and other routes. Do not add a listener or a second proxy.
2. On the host, verify `curl -fsS --max-time 5 http://127.0.0.1:8765/healthz` and check that anonymous POSTs to the internal `/mcp` return 401. Confirm the actual loopback port. Keep both 8765 and container port 8000 private.
3. For Nginx, have the existing secret provisioning process install a private `formula-mcp-auth.inc` beside the main nginx.conf, outside the web root and source control. Restrict it to the master process (root-owned mode 0600 for a root master). It must contain one literal directive of this form:

   ```nginx
   proxy_set_header Authorization "Bearer REPLACE_WITH_INTERNAL_TOKEN";
   ```

   Substitute the current `FORMULA_MCP_TOKEN` from the server secret store in the protected file only. Use Nginx-safe quoting for the actual value (a base64url token needs no escaping). Never interpolate an untrusted value or use a shell command containing the token. Keep `WIKIJS_API_TOKEN` solely in the backend. Disable header logging, debug traces and configuration dumps (including `nginx -T`). Update the private include and reload the proxy in coordination with backend bearer rotations.
4. Include the example inside the existing restricted server block, outside any automatically loaded configuration glob. Adapt to the installed proxy if different. Validate the external Host before setting the upstream Host to the allowed loopback address. Leave Origin intact for backend validation. No change to `FORMULA_MCP_ALLOWED_HOST` is needed. Preserve Content-Type, Accept, MCP protocol and session headers, status codes and response bodies. Keep the 64 KiB limit and disable retries, caching and response buffering. Check inherited authentication, redirects and error pages for interference.
5. Validate the effective configuration with `nginx -t` or the installed proxy's equivalent. After approval, reload via the existing service procedure. Verify the checks below before merging or installing the new plugin. Keep the previous bridge available during rollout.

## Verify the route

From an authorized VPN client, expect HTTP 200 and a negotiated protocol version, without credentials:

```sh
curl -i --max-time 10 http://fsaelinux.mines.edu/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"route-check","version":"1"}}}'
```

Repeat with a dummy `Authorization: Bearer invalid` and expect the same success. An unapproved Origin must fail. Confirm the same endpoint is inaccessible from outside the authorized network. Verify MFHome still works. Follow the [member instructions](../README.md) in fresh profiles and check all four tools against a known published page.

| Symptom | Check |
| --- | --- |
| DNS error, refusal or timeout | VPN, DNS, firewall and proxy reachability |
| 404, redirect or HTML | Existing virtual host and exact /mcp route |
| 401 | Private include, bearer rotation and upstream authentication |
| 403 or 421 | Network policy, Origin and Host checks. Keep the allowlists narrow. |
| 400, 406 or 413 | JSON, protocol version, Accept header or 64 KiB request limit |
| 502 or 504 | Host loopback mapping, container health and upstream timeouts |
| Tools visible but wiki calls fail | Backend access to Wiki.js and reader permissions |

## Rollback

Remove only the new location, validate and reload. Restore the previous plugin revision through the marketplace or extension source and restart clients. The old plugin requires the retained bridge and previously provisioned keys. Members without those keys will have no access during rollback. Remove the unused private include securely after confirming rollback.

## Isolated validation

With Python 3.13, run:

```sh
python -m pip install -r requirements-test.txt
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

The SDK fixture runs on loopback. To exercise native installs, put Codex CLI on PATH, set `FSAE_TEST_CODEX_DISCOVERY=1` and point `FSAE_TEST_CLAUDE_CLI` and `FSAE_TEST_GEMINI_CLI` to the executables. Claude and Gemini use scripted model replies. The separate optional `FSAE_TEST_CODEX=1` test uses an existing Codex sign-in in a temporary profile and a live model.

The migration was also tested separately on an isolated Docker network with the Formula hostname mapped to Nginx, the existing MCP application and mocked Wiki.js responses. That check used dummy secrets and no published ports. It does not establish production reachability or VPN enforcement.
