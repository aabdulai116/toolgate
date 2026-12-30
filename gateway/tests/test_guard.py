"""Step 3 rules, tested through the gateway's real HTTP app: keys, tool
permissions, rate limits and the audit log."""

from contextlib import asynccontextmanager

import httpx2
import notes_server
import pytest
import sql_server
from audit_log import AuditLog
from gateway_config import GatewayConfig, UpstreamServer
from gateway_server import Gateway, Guard, build_app
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from policy import AgentPolicy, Policy, hash_key
from rate_limit import RateLimiter
from rate_limit import connect as connect_redis

pytestmark = pytest.mark.anyio

READER_KEY = "tg_test_reader_key"
ANALYST_KEY = "tg_test_analyst_key"
BASE_URL = "http://127.0.0.1:8000"
MCP_URL = BASE_URL + "/mcp"


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def milliseconds(self):
        return int(self.now * 1000)


class RecordingClient:
    """Wraps a real client and notes every tool call forwarded through it."""

    def __init__(self, server_name, client, forwarded_calls):
        self.server_name = server_name
        self.client = client
        self.forwarded_calls = forwarded_calls

    async def __aenter__(self):
        await self.client.__aenter__()
        return self

    async def __aexit__(self, *exc_info):
        return await self.client.__aexit__(*exc_info)

    async def list_tools(self, cursor=None):
        return await self.client.list_tools(cursor=cursor)

    async def call_tool(self, name, arguments):
        self.forwarded_calls.append(f"{self.server_name}_{name}")
        return await self.client.call_tool(name, arguments)


class Setup:
    """Everything one test needs: the app, its audit log and its clock."""

    def __init__(self, app, audit_log, clock, upstream_calls, gateway, policy, metrics, rate_limiter):
        self.app = app
        self.rate_limiter = rate_limiter
        self.metrics = metrics
        self.gateway = gateway
        self.policy = policy
        self.audit_log = audit_log
        self.clock = clock
        self.upstream_calls = upstream_calls

    def http_client(self, headers=None):
        transport = httpx2.ASGITransport(app=self.app)
        return httpx2.AsyncClient(transport=transport, base_url=BASE_URL, headers=headers)

    @asynccontextmanager
    async def mcp_client(self, key, mode="auto"):
        http = self.http_client(headers={"Authorization": f"Bearer {key}"})
        async with http:
            async with Client(streamable_http_client(MCP_URL, http_client=http), mode=mode) as client:
                yield client

    async def rows(self):
        return await self.audit_log.rows()


@pytest.fixture
async def setup(sql_server_on_test_shop, audit_database_url, redis_url):

    upstream_calls = []

    def connect(server):
        if server.name == "notes":
            client = Client(notes_server.mcp)
        else:
            client = Client(sql_server.mcp)
        return RecordingClient(server.name, client, upstream_calls)

    config = GatewayConfig(
        servers=[UpstreamServer("notes", "http://unused"), UpstreamServer("sql", "http://unused")],
        list_timeout_seconds=2,
        call_timeout_seconds=10,
    )
    reader = AgentPolicy(
        name="reader",
        key_hashes=(hash_key(READER_KEY),),
        tool_patterns=("notes_*",),
        calls_per_minute=3,
    )
    analyst = AgentPolicy(
        name="analyst",
        key_hashes=(hash_key(ANALYST_KEY),),
        tool_patterns=("notes_*", "sql_*"),
        calls_per_minute=60,
    )
    policy = Policy(agents=(reader, analyst))
    clock = FakeClock()
    audit_log = AuditLog(audit_database_url)
    gateway = Gateway(config, connect=connect)
    rate_limiter = RateLimiter(connect_redis(redis_url), clock_ms=clock.milliseconds)
    guard = Guard(gateway, audit_log, rate_limiter)
    app = build_app(guard, lambda: policy)
    # The MCP app starts its session manager in its lifespan, which the test
    # transport doesn't run on its own. It sits inside the connection age
    # and agent key middlewares.
    starlette_app = app.app.app
    async with starlette_app.router.lifespan_context(starlette_app):
        yield Setup(app, audit_log, clock, upstream_calls, gateway, policy, guard.metrics, rate_limiter)
    await audit_log.close()
    await rate_limiter.close()


def tool_names(listed):
    names = []
    for tool in listed.tools:
        names.append(tool.name)
    return sorted(names)


def tools_call_body(name, arguments):
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


# Keys


@pytest.mark.parametrize("mode", ["2026-07-28", "legacy"])
async def test_reader_sees_only_notes_tools(setup, mode):
    async with setup.mcp_client(READER_KEY, mode=mode) as client:
        listed = await client.list_tools()
    assert tool_names(listed) == ["notes_read", "notes_search"]


async def test_analyst_sees_all_four_tools(setup):
    async with setup.mcp_client(ANALYST_KEY) as client:
        listed = await client.list_tools()
    assert tool_names(listed) == ["notes_read", "notes_search", "sql_list_tables", "sql_query"]


async def test_missing_key_is_refused_and_audited(setup):
    async with setup.http_client() as http:
        response = await http.post(MCP_URL, json=tools_call_body("notes_search", {"query": "deploy"}))
    assert response.status_code == 401
    assert "missing key" in response.json()["error"]
    assert response.headers["www-authenticate"].startswith("Bearer")
    rows = (await setup.rows())
    assert len(rows) == 1
    assert rows[0]["agent"] is None
    assert rows[0]["tool"] == "notes_search"
    assert rows[0]["outcome"] == "blocked"
    assert rows[0]["reason"] == "missing key"
    assert setup.upstream_calls == []


async def test_wrong_key_is_refused_and_audited(setup):
    async with setup.http_client(headers={"Authorization": "Bearer tg_not_a_real_key"}) as http:
        response = await http.post(MCP_URL, json=tools_call_body("sql_query", {"sql": "SELECT 1"}))
    assert response.status_code == 401
    rows = (await setup.rows())
    assert rows[0]["reason"] == "wrong key"
    assert rows[0]["tool"] == "sql_query"
    assert setup.upstream_calls == []


@pytest.mark.parametrize(
    "header",
    [
        "Basic " + READER_KEY,
        "Bearer",
        "Bearer   ",
        READER_KEY,
        "Bearer " + READER_KEY.upper(),
        "Bearer " + READER_KEY + "x",
    ],
)
async def test_malformed_or_wrong_authorization_headers_are_refused(setup, header):
    async with setup.http_client(headers={"Authorization": header}) as http:
        response = await http.post(MCP_URL, json=tools_call_body("notes_search", {"query": "deploy"}))
    assert response.status_code == 401


async def test_bearer_scheme_name_is_not_case_sensitive(setup):
    http = setup.http_client(headers={"Authorization": "bearer " + READER_KEY})
    async with http:
        async with Client(streamable_http_client(MCP_URL, http_client=http)) as client:
            listed = await client.list_tools()
    assert tool_names(listed) == ["notes_read", "notes_search"]


async def test_requests_other_than_post_need_a_key_too(setup):
    async with setup.http_client() as http:
        response = await http.get(MCP_URL)
    assert response.status_code == 401
    assert (await setup.rows())[0]["method"] == "HTTP GET"


async def test_huge_refused_body_is_not_read_into_the_log(setup):
    body = tools_call_body("notes_search", {"query": "x" * 200_000})
    async with setup.http_client() as http:
        response = await http.post(MCP_URL, json=body)
    assert response.status_code == 401
    rows = (await setup.rows())
    assert rows[0]["method"] == "unknown"
    assert rows[0]["tool"] is None


async def test_refused_body_that_is_not_json_is_handled(setup):
    async with setup.http_client() as http:
        response = await http.post(MCP_URL, content=b"\xff\xfe not json")
    assert response.status_code == 401
    assert (await setup.rows())[0]["method"] == "unknown"


# Tool permissions


async def test_allowed_call_works_and_is_audited(setup):
    async with setup.mcp_client(READER_KEY) as client:
        result = await client.call_tool("notes_search", {"query": "failover"})
    assert not result.is_error
    rows = (await setup.rows())
    assert len(rows) == 1
    assert rows[0]["agent"] == "reader"
    assert rows[0]["method"] == "tools/call"
    assert rows[0]["tool"] == "notes_search"
    assert rows[0]["outcome"] == "allowed"
    assert rows[0]["reason"] is None
    assert rows[0]["input_bytes"] == len('{"query":"failover"}')
    assert rows[0]["duration_ms"] >= 0


@pytest.mark.parametrize("mode", ["2026-07-28", "legacy"])
async def test_blocked_tool_is_not_permitted_and_never_reaches_the_server(setup, mode):
    async with setup.mcp_client(READER_KEY, mode=mode) as client:
        result = await client.call_tool("sql_query", {"sql": "SELECT 1"})
    assert result.is_error
    assert "not permitted" in result.content[0].text
    assert setup.upstream_calls == []
    rows = (await setup.rows())
    assert rows[-1]["outcome"] == "blocked"
    assert rows[-1]["reason"] == "not permitted"
    assert rows[-1]["tool"] == "sql_query"


async def test_guessed_hidden_tools_get_the_same_answer_as_real_ones(setup):
    async with setup.mcp_client(ANALYST_KEY) as analyst:
        await analyst.list_tools()
    async with setup.mcp_client(READER_KEY) as reader:
        real = await reader.call_tool("sql_list_tables", {})
        made_up = await reader.call_tool("sql_drop_everything", {})
    assert real.is_error and made_up.is_error
    real_text = real.content[0].text.replace("sql_list_tables", "NAME")
    made_up_text = made_up.content[0].text.replace("sql_drop_everything", "NAME")
    assert real_text == made_up_text


async def test_unknown_tool_inside_an_allowed_pattern_is_audited_as_error(setup):
    async with setup.mcp_client(READER_KEY) as client:
        result = await client.call_tool("notes_nope", {})
    assert result.is_error
    assert "unknown tool" in result.content[0].text
    assert (await setup.rows())[-1]["outcome"] == "error"
    assert (await setup.rows())[-1]["reason"] == "unknown tool"


async def test_tool_error_is_audited_as_error(setup):
    async with setup.mcp_client(ANALYST_KEY) as client:
        result = await client.call_tool("sql_query", {"sql": "DROP TABLE orders"})
    assert result.is_error
    row = (await setup.rows())[-1]
    assert row["outcome"] == "error"
    assert row["reason"].startswith("tool error:")


async def test_tool_inputs_are_never_stored(setup):
    secret = "patient-name-Jane-Doe-555-0100"
    async with setup.mcp_client(ANALYST_KEY) as client:
        await client.call_tool("notes_search", {"query": secret})
        await client.call_tool("sql_query", {"sql": f"SELECT '{secret}' FROM nowhere"})
    for row in (await setup.rows()):
        for value in row.values():
            assert secret not in str(value)


# Rate limits


async def test_rate_limit_blocks_extra_calls_then_refills(setup):
    async with setup.mcp_client(READER_KEY) as client:
        for _ in range(3):
            result = await client.call_tool("notes_read", {"name": "glossary"})
            assert not result.is_error
        blocked = await client.call_tool("notes_read", {"name": "glossary"})
        assert blocked.is_error
        assert "rate limit reached" in blocked.content[0].text
        assert "slow down" in blocked.content[0].text
        # 3 calls per minute means one new token every 20 seconds.
        setup.clock.now += 20
        again = await client.call_tool("notes_read", {"name": "glossary"})
        assert not again.is_error
    reasons = []
    for row in (await setup.rows()):
        reasons.append(row["reason"])
    assert reasons == [None, None, None, "rate limited", None]


async def test_blocked_calls_use_up_tokens_too(setup):
    async with setup.mcp_client(READER_KEY) as client:
        for _ in range(3):
            await client.call_tool("sql_query", {"sql": "SELECT 1"})
        result = await client.call_tool("notes_read", {"name": "glossary"})
    assert "rate limit reached" in result.content[0].text


async def test_rate_limits_are_kept_per_agent(setup):
    async with setup.mcp_client(READER_KEY) as reader:
        for _ in range(4):
            await reader.call_tool("notes_read", {"name": "glossary"})
    async with setup.mcp_client(ANALYST_KEY) as analyst:
        result = await analyst.call_tool("notes_read", {"name": "glossary"})
    assert not result.is_error


async def test_every_call_gets_exactly_one_audit_row(setup):
    async with setup.mcp_client(ANALYST_KEY) as client:
        await client.list_tools()
        await client.call_tool("notes_search", {"query": "deploy"})
        await client.call_tool("sql_list_tables", {})
        await client.call_tool("sql_nope", {})
    async with setup.http_client() as http:
        await http.post(MCP_URL, json=tools_call_body("notes_search", {"query": "x"}))
    outcomes = []
    for row in (await setup.rows()):
        outcomes.append((row["tool"], row["outcome"]))
    assert outcomes == [
        ("notes_search", "allowed"),
        ("sql_list_tables", "allowed"),
        ("sql_nope", "error"),
        ("notes_search", "blocked"),
    ]


async def test_guard_refuses_a_call_with_no_agent(setup, tmp_path):
    guard = Guard(Gateway(GatewayConfig([], 1, 1)), setup.audit_log, setup.rate_limiter)
    result = await guard.call_tool(None, "notes_search", {})
    assert result.is_error
    assert (await setup.rows())[-1]["reason"] == "missing key"
    assert await guard.list_tools(None) == []


class BrokenAuditLog:
    async def write(self, entry):
        raise OSError("disk full")

    async def rows(self):
        return []


async def test_refused_request_still_gets_401_when_the_audit_log_fails(setup):
    from auth import AgentKeyMiddleware

    key_middleware = setup.app.app
    middleware = AgentKeyMiddleware(key_middleware.app, key_middleware.rules, BrokenAuditLog(), setup.metrics)
    transport = httpx2.ASGITransport(app=middleware)
    async with httpx2.AsyncClient(transport=transport, base_url=BASE_URL) as http:
        response = await http.post(MCP_URL, json=tools_call_body("notes_search", {"query": "x"}))
    assert response.status_code == 401


# Step 5: Postgres audit log and health check


async def test_tool_name_with_nul_is_still_audited(setup):
    # Postgres text can't hold NUL. Before the fix the audit write failed, so
    # a call with this name left no row at all.
    async with setup.mcp_client(READER_KEY) as client:
        result = await client.call_tool("sql_query\x00", {})
    assert result.is_error
    rows = await setup.rows()
    assert len(rows) == 1
    assert rows[0]["outcome"] == "blocked"
    assert rows[0]["tool"] == "sql_query\\0"


async def test_healthz_needs_no_key_and_writes_no_audit_row(setup):
    async with setup.http_client() as http:
        response = await http.get(BASE_URL + "/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert await setup.rows() == []


async def test_healthz_path_doesnt_open_other_paths(setup):
    async with setup.http_client() as http:
        response = await http.post(BASE_URL + "/healthz/../mcp", json=tools_call_body("notes_search", {"query": "x"}))
    assert response.status_code in (401, 404)


async def test_calls_still_work_while_the_audit_database_is_down(setup):
    down = AuditLog("postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate")
    guard = Guard(setup.gateway, down, setup.rate_limiter)
    reader = setup.policy.find_agent(READER_KEY)
    result = await guard.call_tool(reader, "notes_search", {"query": "failover"})
    assert not result.is_error
    await down.close()


# Metrics (Step 10)


def metric(setup, name, labels):
    value = setup.metrics.registry.get_sample_value(name, labels)
    if value is None:
        return 0
    return value


def calls(setup, agent, tool, outcome):
    return metric(setup, "toolgate_tool_calls_total", {"agent": agent, "tool": tool, "outcome": outcome})


def blocked(setup, reason):
    return metric(setup, "toolgate_blocked_calls_total", {"reason": reason})


def upstream_errors(setup, server, kind):
    return metric(setup, "toolgate_upstream_errors_total", {"server": server, "kind": kind})


def timed(setup, tool):
    return metric(setup, "toolgate_tool_call_duration_seconds_count", {"tool": tool})


async def test_allowed_call_is_counted_and_timed(setup):
    async with setup.mcp_client(ANALYST_KEY) as client:
        await client.call_tool("notes_search", {"query": "failover"})
    assert calls(setup, "analyst", "notes_search", "allowed") == 1
    assert timed(setup, "notes_search") == 1


async def test_not_permitted_call_is_counted_as_blocked_and_not_timed(setup):
    async with setup.mcp_client(READER_KEY) as client:
        await client.call_tool("sql_query", {"sql": "SELECT 1"})
    assert blocked(setup, "not_permitted") == 1
    assert calls(setup, "reader", "sql_query", "blocked") == 1
    assert timed(setup, "sql_query") == 0


async def test_rate_limited_call_is_counted_as_blocked(setup):
    async with setup.mcp_client(READER_KEY) as client:
        for _ in range(4):
            await client.call_tool("notes_search", {"query": "x"})
    assert blocked(setup, "rate_limited") == 1
    assert calls(setup, "reader", "notes_search", "allowed") == 3


async def test_missing_and_wrong_keys_are_counted_as_bad_key(setup):
    async with setup.http_client() as http:
        await http.post(MCP_URL, json=tools_call_body("notes_search", {"query": "x"}))
    async with setup.http_client(headers={"Authorization": "Bearer tg_not_a_real_key"}) as http:
        await http.post(MCP_URL, json=tools_call_body("notes_search", {"query": "x"}))
    assert blocked(setup, "bad_key") == 2


async def test_healthz_is_not_counted_as_a_bad_key(setup):
    async with setup.http_client() as http:
        await http.get(BASE_URL + "/healthz")
    assert blocked(setup, "bad_key") == 0


async def test_made_up_tool_names_share_one_label(setup):
    # Each label value is a separate series in Prometheus's memory, so a
    # caller sending thousands of made-up names must not create thousands.
    async with setup.mcp_client(ANALYST_KEY) as client:
        for number in range(5):
            await client.call_tool(f"sql_made_up_{number}", {})
    assert calls(setup, "analyst", "unknown", "error") == 5
    for number in range(5):
        assert calls(setup, "analyst", f"sql_made_up_{number}", "error") == 0
    # The gateway never reached a tool server, so it isn't an upstream error.
    assert upstream_errors(setup, "sql", "unavailable") == 0
    assert timed(setup, "unknown") == 0


async def test_guessed_hidden_tool_is_labelled_unknown_too(setup):
    async with setup.mcp_client(READER_KEY) as client:
        await client.call_tool("sql_drop_everything", {})
    assert calls(setup, "reader", "unknown", "blocked") == 1


async def test_tool_error_is_counted_as_an_upstream_error(setup):
    async with setup.mcp_client(ANALYST_KEY) as client:
        await client.call_tool("sql_query", {"sql": "DROP TABLE orders"})
    assert calls(setup, "analyst", "sql_query", "error") == 1
    assert upstream_errors(setup, "sql", "tool_error") == 1
    assert timed(setup, "sql_query") == 1


async def test_server_that_is_down_is_counted_as_unavailable(setup):
    async with setup.mcp_client(ANALYST_KEY) as client:
        # Listing first fills the gateway's tool list, as in a running system.
        await client.list_tools()
        working_connect = setup.gateway.connect

        def connect(server):
            if server.name == "sql":
                raise ConnectionError("sql-server is scaled to zero")
            return working_connect(server)

        setup.gateway.connect = connect
        result = await client.call_tool("sql_query", {"sql": "SELECT 1"})
    assert result.is_error
    assert calls(setup, "analyst", "sql_query", "error") == 1
    assert upstream_errors(setup, "sql", "unavailable") == 1
    assert timed(setup, "sql_query") == 1


async def test_first_call_on_a_fresh_gateway_gets_its_real_tool_label(setup):
    # A fresh gateway hasn't fetched any tool lists yet. The label must come
    # from after the call, when the gateway has looked the tool up, or the
    # first calls after every restart would all be counted as "unknown".
    fresh = Gateway(setup.gateway.config, connect=setup.gateway.connect)
    guard = Guard(fresh, setup.audit_log, setup.rate_limiter)
    reader = setup.policy.find_agent(READER_KEY)
    await guard.call_tool(reader, "notes_search", {"query": "failover"})
    value = guard.metrics.registry.get_sample_value(
        "toolgate_tool_calls_total", {"agent": "reader", "tool": "notes_search", "outcome": "allowed"}
    )
    assert value == 1


async def test_metrics_still_count_while_the_audit_database_is_down(setup):
    down = AuditLog("postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate")
    guard = Guard(setup.gateway, down, setup.rate_limiter)
    reader = setup.policy.find_agent(READER_KEY)
    await guard.call_tool(reader, "notes_search", {"query": "failover"})
    value = guard.metrics.registry.get_sample_value(
        "toolgate_tool_calls_total", {"agent": "reader", "tool": "notes_search", "outcome": "allowed"}
    )
    assert value == 1
    await down.close()


async def test_calls_are_refused_while_redis_is_down(setup):
    # Without Redis nobody knows whether the agent is over its limit. The call
    # is refused, never sent on, and the refusal is audited and counted.
    down = RateLimiter(connect_redis("redis://127.0.0.1:1/0"))
    guard = Guard(setup.gateway, setup.audit_log, down, setup.metrics)
    analyst = setup.policy.find_agent(ANALYST_KEY)
    # So the call is counted under its real name, not "unknown".
    await setup.gateway.list_tools()
    result = await guard.call_tool(analyst, "notes_read", {"name": "glossary"})
    await down.close()
    assert result.is_error
    assert "can't check rate limits" in result.content[0].text
    assert setup.upstream_calls == []
    rows = await setup.rows()
    assert len(rows) == 1
    assert rows[0]["outcome"] == "error"
    assert rows[0]["reason"] == "rate limit check unavailable"
    assert setup.metrics.registry.get_sample_value("toolgate_rate_limit_errors_total") == 1
    calls = setup.metrics.registry.get_sample_value(
        "toolgate_tool_calls_total", {"agent": "analyst", "tool": "notes_read", "outcome": "error"}
    )
    assert calls == 1

