import time

import anyio
import mcp_types as types
import pytest
from mcp import Client

import notes_server
import sql_server
from gateway_config import GatewayConfig, UpstreamServer
from gateway_server import Gateway
from seed_db import create_sample_db

pytestmark = pytest.mark.anyio


class FakeUpstream:
    """A stand-in tool server whose speed and failures the test controls."""

    def __init__(self, tool_names=("ping",), list_delay=0.0, call_delay=0.0, down=False, pages=1):
        self.tool_names = list(tool_names)
        self.list_delay = list_delay
        self.call_delay = call_delay
        self.down = down
        self.pages = pages
        self.list_requests = 0

    async def __aenter__(self):
        if self.down:
            raise ConnectionError("connection refused")
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def list_tools(self, cursor=None):
        self.list_requests += 1
        await anyio.sleep(self.list_delay)
        if cursor is None:
            page_number = 0
        else:
            page_number = int(cursor)
        tools = []
        for name in self.tool_names:
            tool_name = f"{name}{page_number}" if self.pages > 1 else name
            tools.append(types.Tool(name=tool_name, input_schema={"type": "object"}))
        next_page = page_number + 1
        next_cursor = str(next_page) if next_page < self.pages else None
        return types.ListToolsResult(tools=tools, next_cursor=next_cursor)

    async def call_tool(self, name, arguments):
        await anyio.sleep(self.call_delay)
        return types.CallToolResult(content=[types.TextContent(type="text", text=f"called {name}")])


def make_config(names, list_timeout=2.0, call_timeout=10.0):
    servers = []
    for name in names:
        servers.append(UpstreamServer(name=name, url=f"http://unused/{name}"))
    return GatewayConfig(servers=servers, list_timeout_seconds=list_timeout, call_timeout_seconds=call_timeout)


def make_gateway(upstreams, list_timeout=2.0, call_timeout=10.0):
    """upstreams maps a server name to a function that opens a connection to it."""
    config = make_config(list(upstreams), list_timeout, call_timeout)

    def connect(server):
        return upstreams[server.name]()

    return Gateway(config, connect=connect)


@pytest.fixture
def real_upstreams(tmp_path, monkeypatch):
    """notes-server and sql-server, reached in memory."""
    db_path = tmp_path / "sample.db"
    create_sample_db(db_path)
    monkeypatch.setattr(sql_server, "DB_PATH", db_path)
    return {
        "notes": lambda: Client(notes_server.mcp),
        "sql": lambda: Client(sql_server.mcp),
    }


async def test_lists_all_four_tools_with_server_prefix(real_upstreams):
    gateway = make_gateway(real_upstreams)
    tools = await gateway.list_tools()
    names = sorted(tool.name for tool in tools)
    assert names == ["notes_read", "notes_search", "sql_list_tables", "sql_query"]


async def test_descriptions_and_input_schemas_pass_through(real_upstreams):
    gateway = make_gateway(real_upstreams)
    tools = await gateway.list_tools()
    query_tool = None
    for tool in tools:
        if tool.name == "sql_query":
            query_tool = tool
    assert "Only SELECT is allowed" in query_tool.description
    assert query_tool.input_schema["properties"]["sql"]["type"] == "string"


async def test_call_reaches_notes_server(real_upstreams):
    gateway = make_gateway(real_upstreams)
    await gateway.list_tools()
    result = await gateway.call_tool("notes_read", {"name": "on-call"})
    assert not result.is_error
    assert result.content[0].text.startswith("# On-call rotation")


async def test_call_reaches_sql_server(real_upstreams):
    gateway = make_gateway(real_upstreams)
    await gateway.list_tools()
    result = await gateway.call_tool("sql_query", {"sql": "SELECT COUNT(*) AS n FROM orders"})
    assert not result.is_error
    assert result.structured_content["rows"] == [[40]]


async def test_tool_errors_from_a_server_pass_through(real_upstreams):
    gateway = make_gateway(real_upstreams)
    await gateway.list_tools()
    result = await gateway.call_tool("sql_query", {"sql": "DELETE FROM orders"})
    assert result.is_error
    assert "only SELECT queries are allowed" in result.content[0].text


async def test_call_works_without_listing_first(real_upstreams):
    gateway = make_gateway(real_upstreams)
    result = await gateway.call_tool("sql_list_tables", {})
    assert not result.is_error


@pytest.mark.parametrize("name", ["notes_nope", "nope", "notes_", "_search", "weather_get", "notes", ""])
async def test_unknown_tools_get_a_clear_error(real_upstreams, name):
    gateway = make_gateway(real_upstreams)
    await gateway.list_tools()
    result = await gateway.call_tool(name, {})
    assert result.is_error
    assert "unknown tool" in result.content[0].text


async def test_server_down_at_start_is_left_out_and_others_work(real_upstreams):
    upstreams = {"notes": real_upstreams["notes"], "sql": lambda: FakeUpstream(down=True)}
    gateway = make_gateway(upstreams)
    tools = await gateway.list_tools()
    names = sorted(tool.name for tool in tools)
    assert names == ["notes_read", "notes_search"]
    result = await gateway.call_tool("notes_search", {"query": "deploy"})
    assert not result.is_error


async def test_server_that_goes_down_gives_clear_error_and_others_keep_working(real_upstreams):
    sql_state = {"down": False}

    def connect_sql():
        if sql_state["down"]:
            return FakeUpstream(down=True)
        return real_upstreams["sql"]()

    gateway = make_gateway({"notes": real_upstreams["notes"], "sql": connect_sql})
    await gateway.list_tools()
    sql_state["down"] = True

    tools = await gateway.list_tools()
    names = sorted(tool.name for tool in tools)
    # The old list is kept, so the agent still sees sql's tools...
    assert "sql_query" in names
    # ...and calling one says plainly that the server is down.
    result = await gateway.call_tool("sql_query", {"sql": "SELECT 1"})
    assert result.is_error
    assert "sql server is unavailable" in result.content[0].text

    other = await gateway.call_tool("notes_read", {"name": "on-call"})
    assert not other.is_error


async def test_slow_server_does_not_slow_down_the_tool_list(real_upstreams):
    upstreams = {"notes": real_upstreams["notes"], "slow": lambda: FakeUpstream(list_delay=5)}
    gateway = make_gateway(upstreams, list_timeout=0.3)
    started = time.monotonic()
    tools = await gateway.list_tools()
    elapsed = time.monotonic() - started
    names = sorted(tool.name for tool in tools)
    assert names == ["notes_read", "notes_search"]
    assert elapsed < 1.0


async def test_servers_are_asked_at_the_same_time():
    upstreams = {
        "one": lambda: FakeUpstream(list_delay=0.5),
        "two": lambda: FakeUpstream(list_delay=0.5),
        "three": lambda: FakeUpstream(list_delay=0.5),
    }
    gateway = make_gateway(upstreams)
    started = time.monotonic()
    tools = await gateway.list_tools()
    elapsed = time.monotonic() - started
    assert len(tools) == 3
    # One after another would take 1.5 seconds.
    assert elapsed < 1.0


async def test_slow_call_times_out_with_clear_error():
    gateway = make_gateway({"slow": lambda: FakeUpstream(call_delay=5)}, call_timeout=0.3)
    await gateway.list_tools()
    result = await gateway.call_tool("slow_ping", {})
    assert result.is_error
    assert "did not answer within 0.3 seconds" in result.content[0].text


async def test_tool_list_follows_pages():
    gateway = make_gateway({"paged": lambda: FakeUpstream(tool_names=["t"], pages=3)})
    tools = await gateway.list_tools()
    names = sorted(tool.name for tool in tools)
    assert names == ["paged_t0", "paged_t1", "paged_t2"]


async def test_endless_pages_are_cut_off():
    gateway = make_gateway({"endless": lambda: FakeUpstream(pages=1000)})
    tools = await gateway.list_tools()
    assert tools == []


async def test_unknown_tool_names_do_not_flood_the_servers():
    upstream = FakeUpstream()
    gateway = make_gateway({"one": lambda: upstream})
    await gateway.list_tools()
    for index in range(20):
        await gateway.call_tool(f"one_made_up_{index}", {})
    # One list for list_tools, at most one more for the unknown names.
    assert upstream.list_requests <= 2


async def test_empty_next_cursor_ends_the_list():
    class EmptyCursorUpstream(FakeUpstream):
        async def list_tools(self, cursor=None):
            self.list_requests += 1
            tool = types.Tool(name="t", input_schema={"type": "object"})
            return types.ListToolsResult(tools=[tool], next_cursor="")

    upstream = EmptyCursorUpstream()
    gateway = make_gateway({"one": lambda: upstream})
    tools = await gateway.list_tools()
    assert [tool.name for tool in tools] == ["one_t"]
    assert upstream.list_requests == 1


async def test_server_that_comes_back_appears_after_the_refresh_interval(real_upstreams):
    sql_state = {"down": True}

    def connect_sql():
        if sql_state["down"]:
            return FakeUpstream(down=True)
        return real_upstreams["sql"]()

    gateway = make_gateway({"notes": real_upstreams["notes"], "sql": connect_sql})
    first = await gateway.list_tools()
    assert "sql_query" not in [tool.name for tool in first]

    sql_state["down"] = False
    within_interval = await gateway.list_tools()
    assert "sql_query" not in [tool.name for tool in within_interval]

    gateway.min_refresh_interval_seconds = 0
    after_interval = await gateway.list_tools()
    assert "sql_query" in [tool.name for tool in after_interval]


async def test_calls_that_arrive_together_on_a_fresh_gateway_wait_for_the_tool_list():
    upstream = FakeUpstream(list_delay=0.2)
    gateway = make_gateway({"one": lambda: upstream})
    results = []

    async def call_once():
        result = await gateway.call_tool("one_ping", {})
        results.append(result)

    async with anyio.create_task_group() as group:
        for _ in range(20):
            group.start_soon(call_once)

    errors = []
    for result in results:
        if result.is_error:
            errors.append(result.content[0].text)
    assert errors == []
    # They waited for one shared refresh instead of each starting their own.
    assert upstream.list_requests == 1


async def test_every_tool_says_it_only_reads(real_upstreams):
    # Without these hints MCP clients must assume a tool may destroy data or
    # reach the outside world, and may ask a person before every call.
    gateway = make_gateway(real_upstreams)
    tools = await gateway.list_tools()
    assert len(tools) == 4
    for tool in tools:
        assert tool.annotations is not None, tool.name
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.destructive_hint is False, tool.name
        assert tool.annotations.open_world_hint is False, tool.name
