"""Forced SSH command for the Formula stateless Streamable HTTP endpoint."""

import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from http.client import HTTPConnection, HTTPException, HTTPResponse
from itertools import chain
from pathlib import Path

COMMAND = "fsae-mcp-stdio"
TOKEN_FILE = Path("/etc/fsae-mcp/FORMULA_MCP_TOKEN")
MAX_REQUEST_BYTES = 64 * 1024  # The Formula HTTP server enforces the same limit.
VERSION_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SSE_LINE_ENDING = re.compile(rb"\r\n?|\n")


class BridgeError(Exception):
    """A transport error safe to send to the client."""


def send(output, line):
    output.write(line.translate(None, b"\r\n") + b"\n")
    output.flush()


def decode_message(payload):
    try:
        return json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError):
        raise BridgeError("Formula MCP backend returned invalid JSON.") from None


def event_lines(response):
    pending = bytearray()
    after_cr = False
    while chunk := response.read1(8192):
        # A CRLF delimiter can straddle two HTTP chunks.
        lines = SSE_LINE_ENDING.split(chunk.removeprefix(b"\n") if after_cr else chunk)
        after_cr = chunk.endswith(b"\r")
        pending.extend(lines[0])
        if len(lines) > 1:
            yield bytes(pending)
            yield from lines[1:-1]
            pending = bytearray(lines[-1])


def json_payloads(response: HTTPResponse) -> Iterator[bytes]:
    yield response.read()


def sse_payloads(response: HTTPResponse) -> Iterator[bytes]:
    lines = event_lines(response)
    first_line = next(lines, b"").removeprefix(b"\xef\xbb\xbf")
    data = []
    event_type = b""
    for line in chain((first_line,), lines):
        if line:
            field, _, value = line.partition(b":")
            if field == b"data":
                data.append(value.removeprefix(b" "))
            elif field == b"event":
                event_type = value.removeprefix(b" ")
            continue

        payload = b"\n".join(data)
        if payload and event_type in (b"", b"message"):
            yield payload
        data.clear()
        event_type = b""


# Each handler yields complete UTF-8 JSON-RPC payloads in wire order.
RESPONSE_HANDLERS: dict[str, Callable[[HTTPResponse], Iterator[bytes]]] = {
    "application/json": json_payloads,
    "text/event-stream": sse_payloads,
}


def read_reply(payloads, request, output):
    for payload in payloads:
        message = decode_message(payload)
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            break
        method = message.get("method")
        if isinstance(method, str) and not message.keys() & {"id", "result", "error"}:
            send(output, payload)
            continue
        if (
            "method" not in message
            and "id" in message
            and message["id"] == request["id"]
            and ("result" in message) != ("error" in message)
        ):
            return payload, message
        break
    else:
        raise BridgeError("Formula MCP response body ended without a JSON-RPC response.")
    raise BridgeError("Formula MCP backend returned an unexpected JSON-RPC response.")


def post(http, body, headers, request, output):
    http.request("POST", "/mcp", body=body, headers=headers)
    with closing(http.getresponse()) as response:
        if response.status == 202 and "id" not in request:
            response.read()
            return None
        if response.status != 200:
            raise BridgeError(f"Formula MCP backend returned HTTP {response.status}.")
        if response.getheader("Mcp-Session-Id"):
            raise BridgeError("Formula MCP bridge requires a stateless backend.")
        content_type = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
        handler = RESPONSE_HANDLERS.get(content_type)
        if handler is None:
            raise BridgeError("Formula MCP backend returned an unexpected response format.")
        if "id" not in request:
            raise BridgeError("Formula MCP backend returned an unexpected JSON-RPC response.")
        payload, message = read_reply(handler(response), request, output)

    if request.get("method") == "initialize":
        result = message.get("result")
        version = result.get("protocolVersion") if isinstance(result, dict) else None
        if isinstance(version, str) and VERSION_PATTERN.fullmatch(version):
            headers["MCP-Protocol-Version"] = version
    return payload


def relay(http, token, source, output):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": ", ".join(RESPONSE_HANDLERS),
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
            payload = post(http, body, headers, request, output)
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
