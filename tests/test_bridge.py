import io
import json
from http.client import HTTPResponse, RemoteDisconnected
from unittest.mock import Mock

import pytest

from server import bridge


def message(request_id=7, method="tools/call"):
    return {"jsonrpc": "2.0", "id": request_id, "method": method}


def as_line(value):
    return json.dumps(value).encode("utf-8") + b"\n"


def test_preserves_payload_and_negotiated_version():
    calls = [message(0, "initialize"), message(), message(8)]
    responses = [
        {"jsonrpc": "2.0", "id": 0, "result": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "id": 7, "result": {"structuredContent": {"next_offset": 2}}},
        {"jsonrpc": "2.0", "id": 8, "error": {"code": -32602, "message": "Invalid params"}},
    ]
    http = Mock()
    headers = []
    http.request.side_effect = lambda *args, **kwargs: headers.append(kwargs["headers"].copy())
    http.getresponse.side_effect = [json_response(response) for response in responses]
    output = io.BytesIO()
    assert bridge.relay(http, "fixture-bearer", io.BytesIO(b"".join(map(as_line, calls))), output)
    assert [json.loads(line) for line in output.getvalue().splitlines()] == responses
    assert "MCP-Protocol-Version" not in headers[0]
    assert headers[1]["MCP-Protocol-Version"] == "2025-11-25"
    assert headers[1]["Authorization"] == "Bearer fixture-bearer"
    assert http.close.call_count == len(calls)


def test_backend_disconnect_is_terminal_and_never_replayed(capsys):
    http = Mock()
    http.getresponse.side_effect = RemoteDisconnected("fixture-bearer")
    output = io.BytesIO()
    assert not bridge.relay(http, "fixture-bearer", io.BytesIO(as_line(message()) * 2), output)
    http.request.assert_called_once()
    assert json.loads(output.getvalue())["error"]["message"] == "Formula MCP backend unavailable."
    assert "fixture-bearer" not in output.getvalue().decode() + capsys.readouterr().err


def test_streamed_reply_preserves_notifications_and_negotiated_version():
    progress = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}}
    initialized = {"jsonrpc": "2.0", "id": 0, "result": {"protocolVersion": "2025-11-25"}}
    tool_error = {"jsonrpc": "2.0", "id": 7, "error": {"code": -32602, "message": "Invalid params"}}
    http = Mock()
    headers = []
    http.request.side_effect = lambda *args, **kwargs: headers.append(kwargs["headers"].copy())
    http.getresponse.side_effect = [
        event_stream(
            b"\xef\xbb\xbf: keepalive\r",
            b"\nid: cursor\r\ndata:\r\n\r\n",
            b"data: " + as_line(progress) + b"\n",
            b"event: message\rdata: {\rdata: " + as_line(initialized)[1:-1] + b"\r\r",
            complete=False,
        ),
        event_stream(b"data: " + as_line(tool_error) + b"\n"),
    ]
    output = io.BytesIO()
    source = io.BytesIO(as_line(message(0, "initialize")) + as_line(message()))

    assert bridge.relay(http, "fixture-bearer", source, output)
    assert [json.loads(line) for line in output.getvalue().splitlines()] == [
        progress,
        initialized,
        tool_error,
    ]
    assert headers[1]["MCP-Protocol-Version"] == "2025-11-25"


@pytest.mark.parametrize("reply_id", [7, 8])
def test_registered_format_is_advertised_and_uses_reply_validation(monkeypatch, reply_id):
    media_type = "application/x-fixture-rpc"

    def decode_fixture(response):
        yield response.read().decode("utf-16-le").encode("utf-8")

    monkeypatch.setitem(bridge.RESPONSE_HANDLERS, media_type, decode_fixture)
    reply = {"jsonrpc": "2.0", "id": reply_id, "result": {"text": "café"}}
    response = Mock(
        status=200,
        read=Mock(return_value=json.dumps(reply, ensure_ascii=False).encode("utf-16-le")),
        getheader=Mock(side_effect={"Content-Type": "Application/X-Fixture-RPC; v=1"}.get),
    )
    http = Mock(getresponse=Mock(return_value=response))
    output = io.BytesIO()

    success = bridge.relay(http, "fixture-bearer", io.BytesIO(as_line(message())), output)

    assert media_type in http.request.call_args.kwargs["headers"]["Accept"].split(", ")
    result = json.loads(output.getvalue())
    assert result["id"] == 7
    if reply_id == 7:
        assert success
        assert result == reply
    else:
        assert not success
        assert "unexpected JSON-RPC response" in result["error"]["message"]


@pytest.mark.parametrize(
    ("event", "detail"),
    [
        (b": keepalive\n\n", "ended without a JSON-RPC response"),
        (b'data: {"jsonrpc":"2.0","id":7,"result":{}}\n', "ended without a JSON-RPC response"),
        (b"data: fixture-bearer\n\n", "invalid JSON"),
        (b'data: {"jsonrpc":"2.0","id":8,"result":{}}\n\n', "unexpected JSON-RPC response"),
    ],
)
def test_invalid_event_stream_ends_session_without_replay(event, detail, capsys):
    http = Mock()
    http.getresponse.return_value = event_stream(event)
    output = io.BytesIO()

    assert not bridge.relay(http, "fixture-bearer", io.BytesIO(as_line(message()) * 2), output)
    failure = json.loads(output.getvalue())
    assert failure["id"] == 7
    assert detail in failure["error"]["message"]
    assert "fixture-bearer" not in output.getvalue().decode() + capsys.readouterr().err
    http.request.assert_called_once()


def test_http_failure_does_not_echo_backend_body(capsys):
    http = Mock()
    http.getresponse.return_value = Mock(status=401, read=Mock(return_value=b"fixture-bearer"))
    output = io.BytesIO()
    assert not bridge.relay(http, "fixture-bearer", io.BytesIO(as_line(message())), output)
    assert "HTTP 401" in json.loads(output.getvalue())["error"]["message"]
    assert "fixture-bearer" not in output.getvalue().decode() + capsys.readouterr().err


def test_accepted_notification_is_silent():
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    http = Mock()
    http.getresponse.return_value = Mock(status=202, read=Mock(return_value=b""))
    output = io.BytesIO()
    assert bridge.relay(http, "fixture-bearer", io.BytesIO(as_line(notification)), output)
    assert not output.getvalue()


@pytest.mark.parametrize("command", [None, "sh", "internal-sftp", "fsae-mcp-stdio extra"])
def test_other_ssh_commands_are_denied(monkeypatch, command):
    if command is None:
        monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    else:
        monkeypatch.setenv("SSH_ORIGINAL_COMMAND", command)
    assert bridge.main() == 126


def test_oversized_message_is_rejected_without_forwarding(capsys):
    http = Mock()
    source = io.BytesIO(b"x" * 65537 + b"\n")
    assert not bridge.relay(http, "fixture-bearer", source, io.BytesIO())
    http.request.assert_not_called()
    assert "64 KiB" in capsys.readouterr().err


def json_response(message):
    headers = {"Content-Type": "application/json"}
    return Mock(
        status=200,
        read=Mock(return_value=as_line(message)),
        getheader=Mock(side_effect=headers.get),
    )


def event_stream(*chunks, complete=True):
    wire = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: Text/Event-Stream; charset=utf-8\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
    )
    wire += b"".join(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n" for chunk in chunks)
    if complete:
        wire += b"0\r\n\r\n"
    response = HTTPResponse(Mock(makefile=Mock(return_value=io.BytesIO(wire))))
    response.begin()
    return response
