"""notes-server: an MCP tool server that searches and reads a folder of notes."""

import os
from pathlib import Path
from typing import TypedDict

import mcp_types
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from http_settings import listen_host, transport_security

NOTES_DIR = Path(__file__).parent / "notes"
MAX_QUERY_LENGTH = 200
MAX_SNIPPET_LENGTH = 120

# Every tool here only reads. Without these hints MCP clients must assume a
# tool may change or destroy data, and may ask a person before each call.
READ_ONLY = mcp_types.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

mcp = MCPServer("notes-server")


class NoteMatch(TypedDict):
    name: str
    snippet: str


def load_notes(notes_dir: Path) -> dict[str, str]:
    """Read every note once at startup, keyed by file name without ".md"."""
    notes = {}
    for path in sorted(notes_dir.glob("*.md")):
        notes[path.stem] = path.read_text(encoding="utf-8")
    return notes


# The note names in this dict are the only ones read() will ever return.
# Checking against a fixed set of names, instead of joining the caller's
# input onto a folder path, means a name like "../../etc/passwd" can't
# reach a file outside the notes folder.
NOTES = load_notes(NOTES_DIR)


def first_matching_line(text: str, query: str) -> str:
    for line in text.splitlines():
        if query in line.lower():
            return line.strip()[:MAX_SNIPPET_LENGTH]
    return ""


@mcp.tool(annotations=READ_ONLY)
def search(query: str) -> list[NoteMatch]:
    """Search the notes for a word or phrase (case insensitive).

    Returns the name of each matching note and the first line that matches.
    """
    cleaned = query.strip().lower()
    if not cleaned:
        raise ToolError("query must not be empty")
    if len(cleaned) > MAX_QUERY_LENGTH:
        raise ToolError(f"query must be at most {MAX_QUERY_LENGTH} characters")

    matches = []
    for name, text in NOTES.items():
        # Search the name too, so "on-call" finds the on-call note.
        if cleaned in name.lower() or cleaned in text.lower():
            snippet = first_matching_line(text, cleaned)
            if not snippet:
                # The match was in the name only, so show the note's title.
                snippet = text.splitlines()[0][:MAX_SNIPPET_LENGTH]
            matches.append(NoteMatch(name=name, snippet=snippet))
    return matches


@mcp.tool(annotations=READ_ONLY)
def read(name: str) -> str:
    """Return the full text of one note, by the name that search returns."""
    if name not in NOTES:
        raise ToolError(f"no note named {name!r}")
    return NOTES[name]


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> JSONResponse:
    # Says the process is up and serving HTTP. The notes are loaded at
    # startup, so if the process is up they are there.
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    mcp.run("streamable-http", host=listen_host(), port=port, transport_security=transport_security())
