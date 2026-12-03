import io
import json
from http.client import RemoteDisconnected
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
