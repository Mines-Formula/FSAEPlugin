"""Streamable HTTP round trip and opt-in native Codex discovery."""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = Path("plugins/fsae-plugin/.mcp.json")


def run(*args, **kwargs):
    return subprocess.run(
        args, capture_output=True, text=True, timeout=30, check=True, **kwargs
    ).stdout.strip()


@pytest.fixture
def http_fixture(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    audit = tmp_path / "calls.jsonl"
    env = {**os.environ, "FSAE_FIXTURE_PORT": str(port), "FSAE_FIXTURE_AUDIT": str(audit)}
    with subprocess.Popen(
        [sys.executable, str(ROOT / "tests/fixture_backend.py")], env=env
    ) as proc:
        try:
            for _ in range(100):
                assert proc.poll() is None
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                pytest.fail("HTTP fixture did not start")
            yield SimpleNamespace(
                url=f"http://127.0.0.1:{port}/mcp",
                audit=lambda: audit.read_text(encoding="utf-8"),
            )
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def test_sdk_round_trip(http_fixture):
    async def check():
        async with streamable_http_client(http_fixture.url) as streams:
            async with ClientSession(streams[0], streams[1]) as client:
                init = await client.initialize()
                assert init.server_info.name == "Formula fixture"
                tools = await client.list_tools()
                names = {tool.name for tool in tools.tools}
                assert {"wiki_grep", "fixture_future_tool"} <= names
                query = {"phrase": "DAQ checkout", "limit": 1}
                first = await client.call_tool("wiki_grep", query)
                assert not first.is_error
                result = first.structured_content
                assert result["match_count"] == 3
                assert result["next_offset"] == 1
                # The client session outlives the fixture HTTP keep-alive.
                await asyncio.sleep(1.2)
                next_page = await client.call_tool(
                    "wiki_grep",
                    {
                        "phrase": "DAQ checkout",
                        "limit": 2,
                        "offset": result["next_offset"],
                        "snapshot_revision": result["snapshot_revision"],
                    },
                )
                assert len(next_page.structured_content["matches"]) == 2
                assert next_page.structured_content["next_offset"] is None
                empty = await client.call_tool("wiki_grep", {"phrase": "absent-from-fixture"})
                assert empty.structured_content["match_count"] == 0
                bad = await client.call_tool("wiki_grep", {"phrase": "DAQ", "offset": 1})
                assert bad.is_error
                for _ in range(20):
                    repeated = await client.call_tool("wiki_grep", query)
                    assert repeated.structured_content == result

    asyncio.run(asyncio.wait_for(check(), timeout=40))


def test_disconnect_does_not_replay_call(http_fixture):
    async def disconnect():
        async with streamable_http_client(http_fixture.url) as streams:
            async with ClientSession(streams[0], streams[1]) as client:
                await client.initialize()
                await client.call_tool("wiki_grep", {"phrase": "disconnect-fixture"})

    with pytest.RaisesGroup(httpx2.TransportError):
        asyncio.run(asyncio.wait_for(disconnect(), timeout=10))
    assert http_fixture.audit().count("disconnect-fixture") == 1


@pytest.mark.skipif(
    not (os.getenv("FSAE_TEST_CODEX") == "1" or os.getenv("FSAE_TEST_CODEX_DISCOVERY") == "1"),
    reason="opt-in Codex smoke test",
)
def test_clean_codex_plugin(http_fixture):
    fixture = http_fixture
    signed_in = os.getenv("FSAE_TEST_CODEX") == "1"
    with TemporaryDirectory(prefix="fsae-clean-codex-") as folder:
        temp = Path(folder)
        home = temp / "codex-home"
        home.mkdir()
        if signed_in:
            # Use the existing Codex sign-in in a clean profile, removed on exit.
            auth_source = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
            shutil.copyfile(auth_source, home / "auth.json")
        env = {**os.environ, "CODEX_HOME": str(home)}
        for name in ("FORMULA_MCP_TOKEN", "WIKIJS_API_TOKEN", "SSH_AUTH_SOCK"):
            env.pop(name, None)
        scratch = temp / "empty-project"
        scratch.mkdir()
        marketplace = temp / "marketplace"
        shutil.copytree(ROOT / ".agents", marketplace / ".agents")
        shutil.copytree(ROOT / "plugins", marketplace / "plugins")
        mcp_path = marketplace / PLUGIN
        config = json.loads(mcp_path.read_text())
        # Redirect only the endpoint to the isolated fixture.
        config["mcpServers"]["formula"]["url"] = fixture.url
        mcp_path.write_text(json.dumps(config), encoding="utf-8")
        run("codex", "plugin", "marketplace", "add", str(marketplace), env=env, cwd=scratch)
        run("codex", "plugin", "add", "fsae-plugin@mines-formula", env=env, cwd=scratch)
        config_file = (home / "config.toml").read_text(encoding="utf-8")
        assert "fsae-plugin@mines-formula" in config_file
        assert "[mcp_servers" not in config_file
        with (temp / "codex-stderr").open("w", encoding="utf-8") as stderr:
            asyncio.run(asyncio.wait_for(codex_turn(scratch, env, stderr, signed_in), timeout=120))
        if signed_in:
            audit = fixture.audit()
            assert any(json.loads(line)["name"] == "wiki_grep" for line in audit.splitlines())
            print(
                "Clean Codex installation produced a completed wiki_grep event and backend audit."
            )


async def codex_turn(scratch, env, stderr, signed_in):
    # The app-server interface lets the test answer one-time tool approval
    # prompts while keeping policy and plugin config intact.
    process = await asyncio.create_subprocess_exec(
        "codex",
        "app-server",
        "--stdio",
        cwd=scratch,
        env=env,
        stderr=stderr,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )

    async def send(**message):
        process.stdin.write(json.dumps(message).encode() + b"\n")
        await process.stdin.drain()

    async def receive():
        line = await process.stdout.readline()
        assert line, "Codex app-server closed its output"
        return json.loads(line)

    async def request(request_id, method, params):
        await send(id=request_id, method=method, params=params)
        while True:
            message = await receive()
            if message.get("id") == request_id:
                assert "error" not in message, message
                return message["result"]

    try:
        await request(1, "initialize", {"clientInfo": {"name": "fsae-fixture", "version": "1"}})
        await send(method="initialized")
        if not signed_in:
            status = await request(
                2,
                "mcpServerStatus/list",
                {
                    "serverName": "formula",
                    "detail": "toolsAndAuthOnly",
                    "cwd": str(scratch),
                },
            )
            formula = next(item for item in status["data"] if item["name"] == "formula")
            assert "wiki_grep" in formula["tools"], formula
            assert "fixture_future_tool" in formula["tools"], formula
            print("Clean Codex installation discovered the Formula tools over HTTP.")
            return
        thread = await request(
            2,
            "thread/start",
            {
                "cwd": str(scratch),
                "approvalPolicy": "on-request",
                "sandbox": "read-only",
            },
        )
        await send(
            id=3,
            method="turn/start",
            params={
                "threadId": thread["thread"]["id"],
                "input": [{"type": "text", "text": "What does the wiki say about DAQ checkout?"}],
            },
        )
        completed = []
        approvals = 0
        while True:
            event = await receive()
            assert "error" not in event, event
            method = event.get("method")
            params = event.get("params", {})
            if method == "mcpServer/elicitation/request":
                assert params["serverName"] == "formula", params
                assert params["_meta"]["codex_approval_kind"] == "mcp_tool_call", params
                assert "wiki_grep" in json.dumps(params), params
                approvals += 1
                await send(id=event["id"], result={"action": "accept"})
            elif method == "item/completed" and params["item"]["type"] == "mcpToolCall":
                completed.append(params["item"])
            elif method == "turn/completed":
                assert params["turn"]["status"] == "completed", params
                break
            elif method == "item/commandExecution/requestApproval":
                await send(id=event["id"], result={"decision": "decline"})
            elif method and "id" in event:
                pytest.fail(f"Unexpected approval request: {method}")
        assert approvals, "The fixture tool should require client approval"
        assert any(
            call["tool"] == "wiki_grep" and call["status"] == "completed" for call in completed
        ), json.dumps(completed)
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
