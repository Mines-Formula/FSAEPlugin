"""Isolated Formula-shaped backend using the real MCP SDK and HTTP transport."""

import json
import os
from pathlib import Path
from secrets import compare_digest
from typing import Annotated

import uvicorn
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse

TOKEN = (
    Path(os.getenv("FSAE_FIXTURE_TOKEN_FILE", "/etc/fsae-mcp/FORMULA_MCP_TOKEN"))
    .read_text()
    .strip()
)
AUDIT = Path(os.getenv("FSAE_FIXTURE_AUDIT", "/tmp/fixture-calls.jsonl"))
ARTICLES = [
    "DAQ checkout begins by verifying sensor channels.",
    "Record the DAQ checkout results in the test log.",
    "After DAQ checkout, disconnect the bench supply.",
]
server = MCPServer(
    "Formula fixture",
    instructions="For questions about what the wiki says, start with wiki_grep.",
)


class GrepResult(BaseModel):
    matches: list[str]
    match_count: int
    next_offset: int | None
    snapshot_revision: str


@server.tool(structured_output=True)
def wiki_grep(
    phrase: str,
    limit: Annotated[int, Field(ge=0, le=50)] = 20,
    offset: Annotated[int, Field(ge=0)] = 0,
    snapshot_revision: str | None = None,
) -> GrepResult:
    """Find literal matches in the Mines Formula wiki fixture."""
    with AUDIT.open("a", encoding="utf-8") as audit:
        audit.write(json.dumps({"name": "wiki_grep", "phrase": phrase}) + "\n")
    if phrase == "disconnect-fixture":
        os._exit(77)  # Drop the HTTP connection after recording execution.
    if offset and snapshot_revision != "fixture-revision":
        raise ValueError("Use the same snapshot revision for every page.")
    matches = [article for article in ARTICLES if phrase.casefold() in article.casefold()]
    return GrepResult(
        matches=matches[offset : offset + limit],
        match_count=len(matches),
        next_offset=offset + limit if limit and offset + limit < len(matches) else None,
        snapshot_revision="fixture-revision",
    )


@server.tool()
def fixture_future_tool() -> str:
    """A tool added at the backend to verify discovery remains dynamic."""
    return "Discovered dynamically."


class Auth:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/mcp":
            supplied = dict(scope["headers"]).get(b"authorization", b"")
            if not compare_digest(supplied, f"Bearer {TOKEN}".encode()):
                await JSONResponse({"error": "Unauthorized"}, 401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


async def health(_: Request):
    return JSONResponse({"ok": True})


app = server.streamable_http_app(
    json_response=True,
    stateless_http=True,
    transport_security=TransportSecuritySettings(allowed_hosts=["127.0.0.1:*"]),
)
app.add_middleware(Auth)
app.add_route("/healthz", health, methods=["GET"])

if __name__ == "__main__":
    port = int(os.getenv("FSAE_FIXTURE_PORT", "8765"))
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, timeout_keep_alive=1)
