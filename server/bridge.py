"""Forced SSH command for the Formula stateless JSON Streamable HTTP endpoint."""

import json
import os
import re
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path

COMMAND = "fsae-mcp-stdio"
TOKEN_FILE = Path("/etc/fsae-mcp/FORMULA_MCP_TOKEN")
MAX_REQUEST_BYTES = 64 * 1024  # The Formula HTTP server enforces the same limit.
VERSION_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class BridgeError(Exception):
    """A transport error safe to send to the client."""


def send(output, line):
    output.write(line.translate(None, b"\r\n") + b"\n")
    output.flush()


def post(http, body, headers, request):
    http.request("POST", "/mcp", body=body, headers=headers)
    response = http.getresponse()
    if response.status == 202 and "id" not in request:
        response.read()
        return None
    if response.status != 200:
        raise BridgeError(f"Formula MCP backend returned HTTP {response.status}.")
    if response.getheader("Mcp-Session-Id"):
        raise BridgeError("Formula MCP bridge requires stateless JSON responses.")
    content_type = response.getheader("Content-Type", "")
    if content_type.partition(";")[0].strip().lower() != "application/json":
        raise BridgeError("Formula MCP bridge requires stateless JSON responses.")
    payload = response.read()
    try:
        message = json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError):
        raise BridgeError("Formula MCP backend returned invalid JSON.") from None
    if (
        "id" not in request
        or not isinstance(message, dict)
        or message.get("jsonrpc") != "2.0"
        or "id" not in message
        or message["id"] != request["id"]
        or ("result" in message) == ("error" in message)
    ):
        raise BridgeError("Formula MCP backend returned an unexpected JSON-RPC response.")
    if request.get("method") == "initialize":
        result = message.get("result")
        version = result.get("protocolVersion") if isinstance(result, dict) else None
        if isinstance(version, str) and VERSION_PATTERN.fullmatch(version):
            headers["MCP-Protocol-Version"] = version
    return payload


def relay(http, token, source, output):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Connection": "close",
    }
    while line := source.readline(MAX_REQUEST_BYTES + 3):
        body = line.removesuffix(b"\n").removesuffix(b"\r")
        if len(body) > MAX_REQUEST_BYTES:
            print("Formula MCP bridge: request exceeds 64 KiB.", file=sys.stderr)
            return False
        try:
            request = json.loads(body.decode("utf-8"))
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError
        except (ValueError, RecursionError):
            print("Formula MCP bridge: invalid JSON-RPC input.", file=sys.stderr)
            return False
        try:
            payload = post(http, body, headers, request)
        except (OSError, HTTPException, BridgeError) as error:
            detail = (
                str(error) if isinstance(error, BridgeError) else "Formula MCP backend unavailable."
            )
            print(f"{detail} SSH session closed. No request was retried.", file=sys.stderr)
            if "id" in request:
                failure = {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "error": {"code": -32000, "message": detail},
                }
                send(output, json.dumps(failure).encode("utf-8"))
            return False
        finally:
            # Agent turns can be idle longer than the HTTP server's keep-alive.
            # Use a fresh loopback socket for each POST rather than retrying it.
            http.close()
        if payload is not None:
            send(output, payload)
    return True


def main():
    if os.environ.get("SSH_ORIGINAL_COMMAND") != COMMAND:
        print("This SSH account only accepts the Formula MCP bridge command.", file=sys.stderr)
        return 126
    try:
        token = TOKEN_FILE.read_text(encoding="ascii").strip()
        if len(token) < 32 or any(not 33 <= ord(char) <= 126 for char in token):
            raise ValueError
    except (OSError, ValueError):
        print("Formula MCP bridge: maintainer must configure the server bearer.", file=sys.stderr)
        return 1
    http = HTTPConnection("127.0.0.1", 8765, timeout=30)
    try:
        return 0 if relay(http, token, sys.stdin.buffer, sys.stdout.buffer) else 1
    except OSError:
        # The client can close its pipe while a backend call is in flight.
        return 1


if __name__ == "__main__":
    sys.exit(main())
