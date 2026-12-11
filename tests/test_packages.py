import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_claude_and_codex_marketplaces_package_the_same_server():
    claude = read_json(".claude-plugin/marketplace.json")
    codex = read_json(".agents/plugins/marketplace.json")
    (claude_entry,) = claude["plugins"]
    (codex_entry,) = codex["plugins"]
    package = Path(claude_entry["source"])

    assert claude["name"] == codex["name"]
    assert package == Path(codex_entry["source"]["path"])
    manifests = [
        read_json(package / platform / "plugin.json")
        for platform in (".claude-plugin", ".codex-plugin")
    ]
    assert {manifest["name"] for manifest in manifests} == {claude_entry["name"]}
    assert manifests[1]["mcpServers"] == "./.mcp.json"
    assert "mcpServers" not in manifests[0]  # Claude loads .mcp.json automatically.


def test_gemini_starts_the_same_stdio_server_with_default_client_approvals():
    codex = read_json("plugins/fsae-plugin/.mcp.json")["mcpServers"]["formula"]
    gemini = read_json("gemini-extension.json")["mcpServers"]["formula"]
    assert gemini == {key: codex[key] for key in ("command", "args")}
