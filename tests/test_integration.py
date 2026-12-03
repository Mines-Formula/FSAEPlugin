"""Opt-in validation against real OpenSSH and the independent MCP Python SDK."""

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from secrets import token_urlsafe
from statistics import median
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = Path("plugins/fsae-plugin/.mcp.json")
DESTINATION = "fsae-mcp@fsaelinux.mines.edu"
IMAGE = "fsae-plugin-ssh-fixture"
pytestmark = pytest.mark.skipif(
    os.environ.get("FSAE_TEST_SSH") != "1", reason="set FSAE_TEST_SSH=1 for the Docker SSH fixture"
)


def run(*args, **kwargs):
    return subprocess.run(
        args, capture_output=True, text=True, timeout=30, check=True, **kwargs
    ).stdout.strip()


def wait_until(probe):
    for _ in range(80):
        if result := probe():
            return result
        time.sleep(0.125)
    pytest.fail("SSH fixture did not reach the expected state")


@pytest.fixture
def isolated_ssh(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    key = tmp_path / "teammate"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
    shutil.copyfile(key.with_suffix(".pub"), inputs / "teammate.pub")
    token = token_urlsafe(40)
    (inputs / "token").write_text(token, encoding="ascii")
    container = run(
        "docker",
        "run",
        "-d",
        "-p",
        "127.0.0.1::22",
        "--mount",
        f"type=bind,source={inputs},target=/fixture-input,readonly",
        IMAGE,
    )
    try:

        def exec_in(*args):
            return run("docker", "exec", container, *args)

        def probe():
            try:
                exec_in(
                    "python",
                    "-c",
                    "import urllib.request; "
                    "urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=1)",
                )
                return exec_in("cat", "/etc/ssh/ssh_host_ed25519_key.pub")
            except subprocess.CalledProcessError:
                return ""

        try:
            host_key = wait_until(probe)
        except pytest.fail.Exception:
            logs = subprocess.run(
                ["docker", "logs", container],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            pytest.fail((logs.stdout + logs.stderr).replace(token, "[redacted]"))
        port = run("docker", "port", container, "22/tcp").rsplit(":", 1)[1]
        known_hosts = tmp_path / "known_hosts"
        known_hosts.write_text(f"formula-fixture {host_key}\n", encoding="ascii")
        empty = tmp_path / "empty"
        empty.touch()

        def config(name, identity=key, hosts=known_hosts):
            path = tmp_path / name
            path.write_text(
                "Host fsaelinux.mines.edu\n"
                "    HostName 127.0.0.1\n"
                f"    Port {port}\n"
                "    HostKeyAlias formula-fixture\n"
                f'    IdentityFile "{identity.as_posix()}"\n'
                "    IdentitiesOnly yes\n"
                f'    UserKnownHostsFile "{hosts.as_posix()}"\n'
                f'    GlobalKnownHostsFile "{empty.as_posix()}"\n',
                encoding="ascii",
            )
            return path

        command = json.loads((ROOT / PLUGIN).read_text())["mcpServers"]["formula"]

        def argv(config_file=None):
            return [command["command"], "-F", str(config_file or approved), *command["args"]]

        approved = config("ssh_config")
        yield SimpleNamespace(
            container=container, exec=exec_in, config=config, argv=argv, token=token, empty=empty
        )
        logs = subprocess.run(
            ["docker", "logs", container], capture_output=True, text=True, timeout=30, check=True
        )
        assert token not in logs.stdout + logs.stderr
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=30, check=False
        )


def test_real_ssh_restrictions_and_trust(isolated_ssh, tmp_path):
    fixture = isolated_ssh
    wrong_key = tmp_path / "wrong"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(wrong_key))
    unapproved = fixture.argv(fixture.config("unapproved", identity=wrong_key))
    unknown = fixture.argv(fixture.config("unknown_host", hosts=fixture.empty))
    approved = fixture.argv()
    tests = [
        (unapproved, "permission denied"),
        (unknown, "host key verification failed"),
        (approved[:-1], "only accepts the formula mcp bridge command"),
        ([*approved[:-1], "id"], "only accepts the formula mcp bridge command"),
        ([*approved[:-2], "-W", "127.0.0.1:8765", DESTINATION], "administratively prohibited"),
    ]
    for argv, detail in tests:
        result = subprocess.run(argv, input="", capture_output=True, text=True, timeout=15)
        assert result.returncode != 0
        assert not result.stdout
        assert detail in result.stderr.lower()
        assert fixture.token not in result.stderr


def raw_exchange(fixture, message):
    return subprocess.run(
        fixture.argv(), input=json.dumps(message) + "\n", capture_output=True, text=True, timeout=15
    )


def test_sdk_round_trip_and_disconnect(isolated_ssh, tmp_path):
    fixture = isolated_ssh
    stderr = tmp_path / "sdk-stderr"
    executable, *args = fixture.argv()
    executable = os.environ.get("FSAE_TEST_SDK_SSH", executable)
    timings = []

    async def check():
        start = time.perf_counter()
        with stderr.open("w", encoding="utf-8") as log:
            params = StdioServerParameters(command=executable, args=args)
            async with stdio_client(params, errlog=log) as (read, write):
                async with ClientSession(read, write) as client:
                    init = await client.initialize()
                    initialized = time.perf_counter()
                    assert init.server_info.name == "Formula fixture"
                    tools = await client.list_tools()
                    names = {tool.name for tool in tools.tools}
                    assert {"wiki_grep", "fixture_future_tool"} <= names
                    query = {"phrase": "DAQ checkout", "limit": 1}
                    first = await client.call_tool("wiki_grep", query)
                    print(
                        f"SSH + initialize: {(initialized - start) * 1000:.1f} ms, "
                        f"SSH + initialize + discovery + first call: "
                        f"{(time.perf_counter() - start) * 1000:.1f} ms"
                    )
                    assert not first.is_error
                    result = first.structured_content
                    assert result["match_count"] == 3
                    assert result["next_offset"] == 1
                    # The SSH session outlives the fixture HTTP keep-alive.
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
                        tick = time.perf_counter()
                        repeated = await client.call_tool("wiki_grep", query)
                        assert repeated.structured_content == result
                        timings.append((time.perf_counter() - tick) * 1000)
                    print(
                        f"20 calls on one SSH session: median {median(timings):.1f} ms, "
                        f"max {max(timings):.1f} ms"
                    )
                    with pytest.raises(MCPError, match="backend unavailable"):
                        await client.call_tool("wiki_grep", {"phrase": "disconnect-fixture"})

    asyncio.run(asyncio.wait_for(check(), timeout=40))
    assert fixture.token not in stderr.read_text()
    audit = fixture.exec("cat", "/tmp/fixture-calls.jsonl")
    assert audit.count("disconnect-fixture") == 1
    failure = raw_exchange(fixture, {"jsonrpc": "2.0", "id": 0, "method": "initialize"})
    assert failure.returncode == 1
    assert json.loads(failure.stdout)["error"]["message"] == "Formula MCP backend unavailable."
    assert fixture.token not in failure.stdout + failure.stderr


def test_ssh_and_bridge_exit_on_client_eof(isolated_ssh):
    fixture = isolated_ssh
    with subprocess.Popen(
        fixture.argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        try:
            request = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "clientInfo": {"name": "fixture", "version": "1"},
                    "capabilities": {},
                },
            }
            process.stdin.write(json.dumps(request).encode() + b"\n")
            process.stdin.flush()
            # Use the live server process as evidence that EOF is sent after SSH starts.
            wait_until(lambda: _bridge_pid(fixture))
            stdout, stderr = process.communicate(timeout=10)
            assert process.returncode == 0
            assert json.loads(stdout)["result"]["serverInfo"]["name"] == "Formula fixture"
            assert fixture.token.encode() not in stdout + stderr
            wait_until(lambda: not _bridge_pid(fixture))
        finally:
            if process.poll() is None:
                process.kill()


def _bridge_pid(fixture):
    try:
        return fixture.exec("pgrep", "-f", "^/usr/bin/python3 -I /opt/fsae-mcp/bridge.py$")
    except subprocess.CalledProcessError as error:
        assert error.returncode == 1
        return ""


@pytest.mark.skipif(os.environ.get("FSAE_TEST_CODEX") != "1", reason="opt-in signed-in Codex test")
def test_clean_codex_plugin_install_and_agent_call(isolated_ssh):
    fixture = isolated_ssh
    auth_source = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
    with TemporaryDirectory(prefix="fsae-clean-codex-") as folder:
        temp = Path(folder)
        home = temp / "codex-home"
        home.mkdir()
        # Use the existing Codex sign-in in a clean profile. The file is removed on exit.
        shutil.copyfile(auth_source, home / "auth.json")
        env = {**os.environ, "CODEX_HOME": str(home)}
        for name in ("FORMULA_MCP_TOKEN", "WIKIJS_API_TOKEN"):
            env.pop(name, None)
        scratch = temp / "empty-project"
        scratch.mkdir()
        marketplace = temp / "marketplace"
        shutil.copytree(ROOT / ".agents", marketplace / ".agents")
        shutil.copytree(ROOT / "plugins", marketplace / "plugins")
        mcp_path = marketplace / PLUGIN
        config = json.loads(mcp_path.read_text())
        # The only package change points the shipped command to the localhost fixture.
        config["mcpServers"]["formula"]["args"] = fixture.argv()[1:]
        mcp_path.write_text(json.dumps(config), encoding="utf-8")
        run("codex", "plugin", "marketplace", "add", str(marketplace), env=env, cwd=scratch)
        run("codex", "plugin", "add", "fsae-plugin@mines-formula", env=env, cwd=scratch)
        config_file = (home / "config.toml").read_text(encoding="utf-8")
        assert "fsae-plugin@mines-formula" in config_file
        assert "[mcp_servers" not in config_file
        with (temp / "codex-stderr").open("w", encoding="utf-8") as stderr:
            asyncio.run(asyncio.wait_for(codex_turn(scratch, env, stderr, fixture), timeout=120))
        assert fixture.token not in (temp / "codex-stderr").read_text(encoding="utf-8")
        audit = fixture.exec("cat", "/tmp/fixture-calls.jsonl")
        assert any(json.loads(line)["name"] == "wiki_grep" for line in audit.splitlines())
        print("Clean Codex installation produced a completed wiki_grep event and backend audit.")


async def codex_turn(scratch, env, stderr, fixture):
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
        assert fixture.token.encode() not in line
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
