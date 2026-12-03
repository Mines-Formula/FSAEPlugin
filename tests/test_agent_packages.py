"""Opt-in CLI installs and tool calls with scripted, local model responses."""

import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from test_integration import PLUGIN, ROOT
from test_integration import isolated_ssh as isolated_ssh

QUESTION = "What does the wiki say about DAQ checkout?"
ARGUMENTS = {"phrase": "DAQ checkout"}
ANSWER = "The fixture says to verify sensor channels."
pytestmark = pytest.mark.skipif(os.getenv("FSAE_TEST_SSH") != "1", reason="requires SSH fixture")


def cli(args, cwd, env, bearer, stdin=""):
    result = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )
    assert bearer not in result.stdout + result.stderr
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout, result.stderr


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def configure_fixture(path, ssh):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["mcpServers"]["formula"]["args"] = ssh.argv()[1:]
    write_json(path, manifest)


def claude_events(request):
    usage = {"input_tokens": 10, "output_tokens": 10}
    messages = request["messages"]
    tool = next(
        (
            tool["name"]
            for tool in request.get("tools", [])
            if tool["name"].split("__")[-1] == "wiki_grep"
        ),
        None,
    )
    grep_result = "verifying sensor channels" in json.dumps(messages)
    content = (
        {"type": "text", "text": ANSWER if grep_result else "Missing Wiki result."}
        if grep_result or not tool
        else {"type": "tool_use", "id": "toolu_wiki_grep", "name": tool, "input": {}}
    )
    tool_use = content["type"] == "tool_use"
    yield (
        "message_start",
        {
            "message": {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": request["model"],
                "content": [],
                "usage": usage,
                "stop_reason": None,
                "stop_sequence": None,
            }
        },
    )
    text = content.pop("text", None)
    if text is not None:
        content["text"] = ""
    yield "content_block_start", {"index": 0, "content_block": content}
    if tool_use:
        yield (
            "content_block_delta",
            {
                "index": 0,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": json.dumps(ARGUMENTS),
                },
            },
        )
    else:
        yield "content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": text}}
    yield "content_block_stop", {"index": 0}
    yield (
        "message_delta",
        {
            "delta": {"stop_reason": "tool_use" if tool_use else "end_turn", "stop_sequence": None},
            "usage": usage,
        },
    )
    yield "message_stop", {}


def gemini_event(request):
    tool = next(
        (
            tool["name"]
            for group in request.get("tools", [])
            for tool in group.get("functionDeclarations", [])
            if tool["name"] in ("wiki_grep", "mcp_formula_wiki_grep")
        ),
        None,
    )
    grep_result = "verifying sensor channels" in json.dumps(request["contents"])
    part = (
        {"text": ANSWER if grep_result else "Missing Wiki result."}
        if grep_result or not tool
        else {"functionCall": {"name": tool, "args": ARGUMENTS}}
    )
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [part]},
                "finishReason": "STOP",
                "index": 0,
            }
        ]
    }


@contextmanager
def model_provider():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.startswith("/v1/messages"):
                records = [
                    f"event: {kind}\ndata: {json.dumps({'type': kind, **body})}\n\n"
                    for kind, body in claude_events(request)
                ]
            elif ":streamGenerateContent" in self.path:
                records = [f"data: {json.dumps(gemini_event(request))}\n\n"]
            else:
                self.send_error(404)
                return
            body = "".join(records).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=5)


@pytest.mark.parametrize(
    "agent",
    [
        pytest.param(
            agent,
            marks=pytest.mark.skipif(
                not os.getenv(f"FSAE_TEST_{agent.upper()}_CLI"),
                reason=f"opt-in {agent} CLI smoke test",
            ),
        )
        for agent in ("claude", "gemini")
    ],
)
def test_install_and_call_from_native_package(agent, isolated_ssh, tmp_path):
    executable = os.environ[f"FSAE_TEST_{agent.upper()}_CLI"]
    ssh = isolated_ssh
    package = tmp_path / "marketplace"
    package.mkdir()
    scratch = tmp_path / "empty-project"
    scratch.mkdir()
    home = tmp_path / "agent-home"
    home.mkdir()
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("ANTHROPIC_", "GOOGLE_", "GEMINI_", "CLAUDE_"))
        and key not in ("FORMULA_MCP_TOKEN", "WIKIJS_API_TOKEN")
    }

    def run(*args, stdin=""):
        return cli([executable, *args], scratch, env, ssh.token, stdin=stdin)

    with model_provider() as model:
        if agent == "claude":
            env.update(
                CLAUDE_CONFIG_DIR=str(home),
                ANTHROPIC_BASE_URL=model,
                ANTHROPIC_API_KEY="local-model-fixture",
                DISABLE_NON_ESSENTIAL_MODEL_CALLS="1",
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                ENABLE_TOOL_SEARCH="false",
            )
            shutil.copytree(ROOT / ".claude-plugin", package / ".claude-plugin")
            shutil.copytree(ROOT / "plugins", package / "plugins")
            configure_fixture(package / PLUGIN, ssh)
            run("plugin", "marketplace", "add", str(package))
            run("plugin", "install", "fsae-plugin@mines-formula")
            output, stderr = run(
                "--print",
                "--output-format",
                "json",
                "--model",
                "claude-sonnet-4-6",
                "--allowedTools",
                "mcp__plugin_fsae-plugin_formula__wiki_grep",
                "--",
                QUESTION,
            )
        else:
            env.update(
                GEMINI_CLI_HOME=str(home),
                GOOGLE_GEMINI_BASE_URL=model,
                GEMINI_API_KEY="local-model-fixture",
            )
            settings = home / ".gemini"
            settings.mkdir()
            write_json(
                settings / "settings.json",
                {
                    "security": {"auth": {"selectedType": "gemini-api-key"}},
                },
            )
            shutil.copyfile(ROOT / "gemini-extension.json", package / "gemini-extension.json")
            configure_fixture(package / "gemini-extension.json", ssh)
            run("extensions", "install", str(package), "--consent", stdin="y\n")
            inventory, inventory_stderr = run("mcp", "list")
            assert "formula" in inventory + inventory_stderr
            assert " - Connected" in inventory + inventory_stderr, inventory + inventory_stderr
            policy = home / "fixture.toml"
            policy.write_text(
                '[[rule]]\nmcpName = "formula"\ntoolName = "wiki_grep"\n'
                'decision = "allow"\npriority = 100\n',
                encoding="utf-8",
            )
            output, stderr = run(
                "--model",
                "gemini-2.5-flash",
                "--output-format",
                "json",
                "--prompt",
                QUESTION,
                "--policy",
                str(policy),
            )
    assert ANSWER in output, output + stderr
    calls = ssh.exec("cat", "/tmp/fixture-calls.jsonl")
    assert any(
        json.loads(line) == {"name": "wiki_grep", **ARGUMENTS} for line in calls.splitlines()
    )
    print(f"{agent} installed its native package and completed a real fixture wiki_grep call.")
