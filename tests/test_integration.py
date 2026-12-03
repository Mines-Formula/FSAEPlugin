"""Opt-in validation against real OpenSSH and the independent MCP Python SDK."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from statistics import median
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError
from native_ssh_fixture import native_ssh

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = Path("plugins/fsae-plugin/.mcp.json")
IMAGE = "fsae-plugin-ssh-fixture"
pytestmark = pytest.mark.skipif(
    os.environ.get("FSAE_TEST_SSH") != "1",
    reason="set FSAE_TEST_SSH=1 for the isolated SSH fixture",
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


@contextmanager
def docker_ssh(inputs, key, token):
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

        def bridge_running():
            result = subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "pgrep",
                    "-f",
                    "^/usr/bin/python3 -I /opt/fsae-mcp/bridge.py$",
                ],
                capture_output=True,
                timeout=5,
                check=False,
            )
            assert result.returncode in (0, 1)
            return result.returncode == 0

        yield SimpleNamespace(
            user="fsae-mcp",
            port=run("docker", "port", container, "22/tcp").rsplit(":", 1)[1],
            identity=key,
            agent=None,
            host_key=host_key,
            audit=lambda: exec_in("cat", "/tmp/fixture-calls.jsonl"),
            bridge_running=bridge_running,
        )
        logs = subprocess.run(
            ["docker", "logs", container], capture_output=True, text=True, timeout=30, check=True
        )
        assert token not in logs.stdout + logs.stderr
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=30, check=False
        )


@pytest.fixture
def isolated_ssh(tmp_path):
    # Keep the macOS agent socket path within the Unix domain socket length limit.
    if sys.platform == "darwin":
        with TemporaryDirectory(prefix="fsae-", dir="/tmp") as location:
            yield from ssh_session(Path(location))
    else:
        yield from ssh_session(tmp_path)


def ssh_session(directory):
    inputs = directory / "inputs"
    inputs.mkdir()
    key = directory / "teammate"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
    shutil.copyfile(key.with_suffix(".pub"), inputs / "teammate.pub")
    token = token_urlsafe(40)
    token_file = inputs / "token"
    token_file.write_text(token, encoding="ascii")
    if sys.platform == "darwin":
        endpoint = native_ssh(ROOT, directory, key, token_file, run, wait_until)
    else:
        endpoint = docker_ssh(inputs, key, token)
    with endpoint as server:
        known_hosts = directory / "known_hosts"
        host_key = server.host_key
        known_hosts.write_text(f"formula-fixture {host_key}\n", encoding="ascii")
        empty = directory / "empty"
        empty.touch()

        def config(name, identity=server.identity, hosts=known_hosts):
            path = directory / name
            agent = f'    IdentityAgent "{server.agent}"\n' if server.agent else ""
            path.write_text(
                "Host fsaelinux.mines.edu\n"
                "    HostName 127.0.0.1\n"
                f"    Port {server.port}\n"
                "    HostKeyAlias formula-fixture\n"
                f'    IdentityFile "{identity.as_posix()}"\n'
                "    IdentitiesOnly yes\n"
                f'    UserKnownHostsFile "{hosts.as_posix()}"\n'
                f'    GlobalKnownHostsFile "{empty.as_posix()}"\n'
                f"{agent}",
                encoding="ascii",
            )
            return path

        command = json.loads((ROOT / PLUGIN).read_text())["mcpServers"]["formula"]
        args = command["args"]
        args[-2] = args[-2].replace("fsae-mcp@", f"{server.user}@", 1)

        def argv(config_file=None):
            return [command["command"], "-F", str(config_file or approved), *args]

        approved = config("ssh_config")
        yield SimpleNamespace(
            config=config,
            argv=argv,
            token=token,
            empty=empty,
            audit=server.audit,
            bridge_running=server.bridge_running,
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
        ([*approved[:-2], "-W", "127.0.0.1:8765", approved[-2]], "administratively prohibited"),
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
    audit = fixture.audit()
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
            wait_until(fixture.bridge_running)
            stdout, stderr = process.communicate(timeout=10)
            assert process.returncode == 0
            assert json.loads(stdout)["result"]["serverInfo"]["name"] == "Formula fixture"
            assert fixture.token.encode() not in stdout + stderr
            wait_until(lambda: not fixture.bridge_running())
        finally:
            if process.poll() is None:
                process.kill()


@pytest.mark.skipif(
    not (os.getenv("FSAE_TEST_CODEX") == "1" or os.getenv("FSAE_TEST_CODEX_DISCOVERY") == "1"),
    reason="opt-in Codex smoke test",
)
def test_clean_codex_plugin(isolated_ssh):
    fixture = isolated_ssh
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
            asyncio.run(
                asyncio.wait_for(codex_turn(scratch, env, stderr, fixture, signed_in), timeout=120)
            )
        assert fixture.token not in (temp / "codex-stderr").read_text(encoding="utf-8")
        if signed_in:
            audit = fixture.audit()
            assert any(json.loads(line)["name"] == "wiki_grep" for line in audit.splitlines())
            print(
                "Clean Codex installation produced a completed wiki_grep event and backend audit."
            )


async def codex_turn(scratch, env, stderr, fixture, signed_in):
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
            print("Clean Codex installation discovered the Formula tools over SSH.")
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
