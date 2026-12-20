import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

import notes_server
from notes_server import mcp, read, search


def test_loads_all_sample_notes():
    assert len(notes_server.NOTES) == 20


def test_search_finds_matching_note():
    matches = search("failover")
    names = [match["name"] for match in matches]
    assert names == ["incident-2026-03-db-failover"]


def test_search_is_case_insensitive():
    lower = search("redis")
    upper = search("REDIS")
    assert lower == upper
    assert len(lower) > 0


def test_search_returns_snippet_with_the_match():
    matches = search("handshake errors")
    assert len(matches) == 1
    assert "handshake errors" in matches[0]["snippet"]


def test_name_only_match_still_has_a_snippet():
    # "2026-11-10" is in the note's name but not its text.
    matches = search("2026-11-10")
    assert matches[0]["snippet"] == "# Team meeting, November 10"


def test_search_with_no_match_returns_empty_list():
    assert search("zzz-not-in-any-note") == []


def test_search_rejects_empty_query():
    with pytest.raises(ToolError):
        search("   ")


def test_search_rejects_very_long_query():
    with pytest.raises(ToolError):
        search("a" * 201)


def test_read_returns_note_text():
    text = read("on-call")
    assert text.startswith("# On-call rotation")


def test_read_unknown_note_fails():
    with pytest.raises(ToolError):
        read("does-not-exist")


@pytest.mark.parametrize("name", ["../../etc/passwd", "../notes_server", "on-call.md", "/etc/hosts"])
def test_read_refuses_paths(name):
    with pytest.raises(ToolError):
        read(name)


@pytest.mark.anyio
async def test_mcp_client_sees_both_tools():
    async with Client(mcp) as client:
        result = await client.list_tools()
    names = sorted(tool.name for tool in result.tools)
    assert names == ["read", "search"]


@pytest.mark.anyio
async def test_mcp_client_gets_error_result_for_unknown_note():
    async with Client(mcp) as client:
        result = await client.call_tool("read", {"name": "does-not-exist"})
    assert result.is_error
    assert "no note named" in result.content[0].text
