"""ToolGate gateway: one MCP address in front of several MCP tool servers.

Agents see every server's tools with the server's name in front
(notes_search, sql_query). The gateway forwards each call to the server that
owns the tool and passes the answer back. It is an MCP server to the agent and
an MCP client to the tool servers at the same time.
"""

import logging
import os
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import mcp_types as types
import uvicorn
from audit_log import ALLOWED, BLOCKED, ERROR, AuditEntry, AuditLog, AuditLogError, check_connection
from audit_queue import AuditQueue
from auth import AgentKeyMiddleware, agent_from_scope, input_size
from connection_age import ConnectionAgeMiddleware
from gateway_config import ConfigError, GatewayConfig, UpstreamServer, load_config
from http_settings import listen_host, transport_security
from mcp import Client
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from metrics import UNKNOWN_TOOL, GatewayMetrics, MetricsError, metrics_port_from_setting, start_metrics_server
from policy import AgentPolicy, Policy
from rate_limit import RateLimiter, RateLimitError
from rate_limit import check_connection as check_redis
from rate_limit import connect as connect_redis
from rules import RulesError, RulesStore, refresh_seconds_from_setting
from starlette import routing
from starlette.requests import Request
from starlette.responses import JSONResponse

# The gateway talks to tool servers in the stateless MCP version, so each
# forwarded call stands on its own and no session has to be kept alive.
UPSTREAM_PROTOCOL_VERSION = "2026-07-28"

# Guards against a broken server that keeps returning a next page forever.
MAX_TOOL_LIST_PAGES = 20

# The gateway asks the tool servers for their tools at most this often.
MIN_REFRESH_INTERVAL_SECONDS = 5.0

REPO_ROOT = Path(__file__).parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "toolgate.yaml"

# Upstream error text can echo parts of the tool's inputs, so only this much
# of it goes into the audit log's reason column.
MAX_REASON_LENGTH = 200

# The metrics' name for each way forward_call can fail after picking a server.
UPSTREAM_ERROR_KINDS = {
    "timeout": "timeout",
    "rejected by tool server": "rejected",
    "tool server unavailable": "unavailable",
}

logger = logging.getLogger("toolgate.gateway")

ConnectFn = Callable[[UpstreamServer], AbstractAsyncContextManager[Any]]


@dataclass(frozen=True)
class Route:
    server: UpstreamServer
    tool_name: str


@dataclass(frozen=True)
class ForwardResult:
    result: types.CallToolResult
    # Why the gateway itself failed the call (unknown tool, server down,
    # timeout), or None when the call reached the tool server.
    gateway_error: str | None
    # The tool server the call was sent to, or None when no server owns the
    # tool and nothing was sent.
    server: str | None


def error_result(message: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=message)], is_error=True)


class Gateway:
    def __init__(self, config: GatewayConfig, connect: ConnectFn | None = None):
        self.config = config
        self.servers_by_name = {}
        for server in config.servers:
            self.servers_by_name[server.name] = server
        # Tests pass in their own connect function to reach servers in memory.
        if connect is None:
            self.connect = self.connect_http
        else:
            self.connect = connect
        # The last tool list each server sent. If a later refresh fails, the old
        # list is kept, so a server that goes down still shows its tools and a
        # call to one of them gets a clear "unavailable" error instead of
        # "unknown tool".
        self.tools_by_server: dict[str, list[types.Tool]] = {}
        # Without this limit, every tools/list request, and every call to a
        # made-up tool name, would make the gateway ask every server again,
        # so one caller could flood all the tool servers through the gateway.
        self.min_refresh_interval_seconds = MIN_REFRESH_INTERVAL_SECONDS
        self.last_refresh_started: float | None = None
        # Set while a refresh is running; requests that need the tool list wait on it.
        self.refresh_done: anyio.Event | None = None

    async def refresh_if_stale(self) -> None:
        # If a refresh is already running, wait for it instead of starting
        # another. Returning early here instead would let calls that arrive
        # together on a fresh gateway see an empty tool list and get
        # "unknown tool" (found in the Step 3 bug hunt).
        if self.refresh_done is not None:
            await self.refresh_done.wait()
            return
        now = time.monotonic()
        if self.last_refresh_started is not None:
            age = now - self.last_refresh_started
            if age < self.min_refresh_interval_seconds:
                return
        self.last_refresh_started = now
        self.refresh_done = anyio.Event()
        try:
            await self.refresh_tools()
        finally:
            # finally, so waiting requests are released even if the refresh fails.
            self.refresh_done.set()
            self.refresh_done = None

    def connect_http(self, server: UpstreamServer) -> AbstractAsyncContextManager[Any]:
        return Client(
            server.url,
            mode=UPSTREAM_PROTOCOL_VERSION,
            read_timeout_seconds=self.config.call_timeout_seconds,
        )

    async def refresh_tools(self) -> None:
        """Ask every server for its tools at the same time.

        Each server gets its own time limit, so one slow or dead server can't
        hold up the others.
        """
        async with anyio.create_task_group() as group:
            for server in self.config.servers:
                group.start_soon(self.refresh_one_server, server)

    async def refresh_one_server(self, server: UpstreamServer) -> None:
        try:
            with anyio.fail_after(self.config.list_timeout_seconds):
                tools = await self.fetch_tools(server)
        except TimeoutError:
            logger.warning("%s did not list its tools within %gs", server.name, self.config.list_timeout_seconds)
            return
        # Any failure of one tool server, of any kind, must not stop the
        # gateway or the other servers; it is logged and that server skipped.
        except Exception as error:  # noqa: BLE001
            logger.warning("could not list tools from %s: %r", server.name, error)
            return
        self.tools_by_server[server.name] = tools

    async def fetch_tools(self, server: UpstreamServer) -> list[types.Tool]:
        tools = []
        cursor = None
        async with self.connect(server) as client:
            for _ in range(MAX_TOOL_LIST_PAGES):
                page = await client.list_tools(cursor=cursor)
                tools.extend(page.tools)
                cursor = page.next_cursor
                # Treat an empty string like a missing cursor: no more pages.
                if not cursor:
                    return tools
        raise RuntimeError(f"{server.name} returned more than {MAX_TOOL_LIST_PAGES} pages of tools")

    def public_tools(self) -> list[types.Tool]:
        """Every known tool, renamed to <server>_<tool>, in config order."""
        public = []
        for server in self.config.servers:
            for tool in self.tools_by_server.get(server.name, []):
                renamed = tool.model_copy(update={"name": f"{server.name}_{tool.name}"})
                public.append(renamed)
        return public

    def find_route(self, public_name: str) -> Route | None:
        # Server names can't contain "_", so the first "_" always ends the
        # server name, even when the tool name has its own, as in sql_list_tables.
        if "_" not in public_name:
            return None
        split_at = public_name.index("_")
        server_name = public_name[:split_at]
        tool_name = public_name[split_at + 1 :]
        if not tool_name:
            return None
        server = self.servers_by_name.get(server_name)
        if server is None:
            return None
        known_names = []
        for tool in self.tools_by_server.get(server_name, []):
            known_names.append(tool.name)
        if tool_name not in known_names:
            return None
        return Route(server=server, tool_name=tool_name)

    async def list_tools(self) -> list[types.Tool]:
        await self.refresh_if_stale()
        return self.public_tools()

    async def call_tool(self, public_name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        forwarded = await self.forward_call(public_name, arguments)
        return forwarded.result

    async def forward_call(self, public_name: str, arguments: dict[str, Any]) -> ForwardResult:
        route = self.find_route(public_name)
        if route is None:
            # The agent may call a tool before ever listing, or a server may
            # have been down at the last refresh. Refresh (if allowed) and look again.
            await self.refresh_if_stale()
            route = self.find_route(public_name)
        if route is None:
            return ForwardResult(error_result(f"unknown tool: {public_name!r}"), "unknown tool", None)

        server_name = route.server.name
        try:
            with anyio.fail_after(self.config.call_timeout_seconds):
                async with self.connect(route.server) as client:
                    result = await client.call_tool(route.tool_name, arguments)
                    return ForwardResult(result, None, server_name)
        except TimeoutError:
            logger.warning("%s timed out on %s", server_name, route.tool_name)
            message = f"the {server_name} server did not answer within {self.config.call_timeout_seconds:g} seconds"
            return ForwardResult(error_result(message), "timeout", server_name)
        except MCPError as error:
            logger.warning("%s rejected %s: %r", server_name, route.tool_name, error)
            message = f"the {server_name} server rejected the call: {error}"
            return ForwardResult(error_result(message), "rejected by tool server", server_name)
        # Same reason: a broken tool server becomes an error answer for this
        # one call, never a crash of the gateway.
        except Exception as error:  # noqa: BLE001
            logger.warning("could not reach %s for %s: %r", server_name, route.tool_name, error)
            message = f"the {server_name} server is unavailable right now"
            return ForwardResult(error_result(message), "tool server unavailable", server_name)


def agent_for_request(ctx: ServerRequestContext) -> AgentPolicy | None:
    request = ctx.request
    if request is None:
        return None
    return agent_from_scope(request.scope)


def elapsed(started: float) -> float:
    return time.perf_counter() - started


def first_text(result: types.CallToolResult) -> str:
    for block in result.content:
        if isinstance(block, types.TextContent):
            return block.text
    return ""


# When told to stop, the gateway first keeps serving for this long, still
# taking new connections, while every answer tells the client to close its
# connection. Kubernetes takes the copy out of the Service at the same moment,
# but that takes a moment to reach everyone, and a client that keeps its
# connection open would keep using this copy. Within these seconds each
# client opens a new connection, which goes to a copy that is staying.
LAME_DUCK_SECONDS = 5

# Then it waits this long for calls already in progress. Longer than the
# default call timeout (10 seconds), so a call that is still allowed to
# finish can.
GRACEFUL_SHUTDOWN_SECONDS = 20


class Guard:
    """The agent rules, applied to each MCP request."""

    def __init__(
        self,
        gateway: Gateway,
        audit_log: AuditLog | AuditQueue,
        rate_limiter: RateLimiter,
        metrics: GatewayMetrics | None = None,
    ):
        self.gateway = gateway
        self.audit_log = audit_log
        self.rate_limiter = rate_limiter
        if metrics is None:
            metrics = GatewayMetrics()
        self.metrics = metrics

    def tool_label(self, tool_name: str) -> str:
        # For blocked calls, which never reach forward_call. On a fresh gateway
        # they show as "unknown" until the first tool list arrives.
        if self.gateway.find_route(tool_name) is None:
            return UNKNOWN_TOOL
        return tool_name

    async def list_tools(self, agent: AgentPolicy | None) -> list[types.Tool]:
        if agent is None:
            return []
        # An agent sees only the tools it may use. The MCP spec allows the tool
        # list to depend on who is asking.
        allowed = []
        for tool in await self.gateway.list_tools():
            if agent.may_use(tool.name):
                allowed.append(tool)
        return allowed

    async def call_tool(
        self, agent: AgentPolicy | None, tool_name: str, arguments: dict[str, Any]
    ) -> types.CallToolResult:
        started = time.perf_counter()
        size = input_size(arguments)

        if agent is None:
            # The key middleware stops these before they get here. This is a
            # second lock on the same door, in case the gateway is ever run
            # without it.
            result = error_result("missing key")
            self.metrics.record_blocked("bad_key")
            await self.audit(None, tool_name, BLOCKED, "missing key", started, size)
            return result


        # The rate limit comes first, so blocked calls use up tokens too.
        # Otherwise an agent could guess hidden tool names without limit.
        try:
            decision = await self.rate_limiter.take(agent.name, agent.calls_per_minute)
        except RateLimitError as error:
            # Refused, not let through: letting calls through would quietly
            # turn the rate limit off for every agent while Redis is down.
            # Agreed with Amos; see design.md.
            logger.error("rate limit check failed for %s, refusing the call: %s", agent.name, error)
            self.metrics.record_rate_limit_error()
            self.metrics.record_call(agent.name, self.tool_label(tool_name), ERROR, elapsed(started), forwarded=False)
            await self.audit(agent.name, tool_name, ERROR, "rate limit check unavailable", started, size)
            return error_result("the gateway can't check rate limits right now; try again shortly")
        if not decision.allowed:
            message = (
                f"rate limit reached: agent {agent.name!r} may make {agent.calls_per_minute} calls per minute; "
                f"slow down and try again in {decision.wait_seconds:.1f} seconds"
            )
            self.metrics.record_blocked("rate_limited")
            self.metrics.record_call(agent.name, self.tool_label(tool_name), BLOCKED, elapsed(started), forwarded=False)
            await self.audit(agent.name, tool_name, BLOCKED, "rate limited", started, size)
            return error_result(message)

        # Checked on every call, not only in the tool list, so an agent can't
        # call a hidden tool by guessing its name. Unknown names get the same
        # answer, so the reply doesn't reveal which hidden tools exist.
        if not agent.may_use(tool_name):
            self.metrics.record_blocked("not_permitted")
            self.metrics.record_call(agent.name, self.tool_label(tool_name), BLOCKED, elapsed(started), forwarded=False)
            await self.audit(agent.name, tool_name, BLOCKED, "not permitted", started, size)
            return error_result(f"tool {tool_name!r} is not permitted for agent {agent.name!r}")

        forwarded = await self.gateway.forward_call(tool_name, arguments)
        result = forwarded.result
        # Taken after forwarding: on a fresh gateway, forward_call is what
        # fetches the tool list, so before it every name would look unknown.
        was_sent = forwarded.server is not None
        if was_sent:
            tool = tool_name
        else:
            tool = UNKNOWN_TOOL
        if forwarded.gateway_error is not None:
            outcome = ERROR
            reason = forwarded.gateway_error
            kind = UPSTREAM_ERROR_KINDS.get(forwarded.gateway_error)
            if was_sent and kind is not None:
                self.metrics.record_upstream_error(forwarded.server, kind)
        elif result.is_error:
            outcome = ERROR
            reason = ("tool error: " + first_text(result))[:MAX_REASON_LENGTH]
            self.metrics.record_upstream_error(forwarded.server, "tool_error")
        else:
            outcome = ALLOWED
            reason = None
        self.metrics.record_call(agent.name, tool, outcome, elapsed(started), forwarded=was_sent)
        await self.audit(agent.name, tool_name, outcome, reason, started, size)
        return result

    async def audit(
        self, agent_name: str | None, tool_name: str, outcome: str, reason: str | None, started: float, size: int
    ) -> None:
        entry = AuditEntry(
            agent=agent_name,
            method="tools/call",
            tool=tool_name[:MAX_REASON_LENGTH],
            outcome=outcome,
            reason=reason,
            duration_ms=(time.perf_counter() - started) * 1000,
            input_bytes=size,
        )
        try:
            await self.audit_log.write(entry)
        except Exception:
            # The call has already happened, so failing it now would not undo
            # it. Log loudly instead; see design.md.
            logger.exception("could not write audit row: %r", entry)


def build_server(guard: Guard) -> Server:
    async def handle_list_tools(
        ctx: ServerRequestContext, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        agent = agent_for_request(ctx)
        agent_name = agent.name if agent is not None else None
        # Agents may use the older handshake versions or 2026-07-28; logging
        # it shows which ones real clients send.
        logger.info("tools/list by %s (agent MCP version %s)", agent_name, ctx.protocol_version)
        tools = await guard.list_tools(agent)
        return types.ListToolsResult(tools=tools)

    async def handle_call_tool(ctx: ServerRequestContext, params: types.CallToolRequestParams) -> types.CallToolResult:
        agent = agent_for_request(ctx)
        agent_name = agent.name if agent is not None else None
        logger.info("tools/call %r by %s (agent MCP version %s)", params.name, agent_name, ctx.protocol_version)
        arguments = params.arguments
        if arguments is None:
            arguments = {}
        return await guard.call_tool(agent, params.name, arguments)

    return Server(
        "toolgate",
        on_list_tools=handle_list_tools,
        on_call_tool=handle_call_tool,
    )


async def healthz(request: Request) -> JSONResponse:
    # Says the process is up and serving HTTP. It doesn't check the tool
    # servers or Postgres: Kubernetes restarts a service whose health check
    # fails, and restarting the gateway can't fix them.
    return JSONResponse({"status": "ok"})


def build_app(guard: Guard, rules: Callable[[], Policy]):
    server = build_server(guard)
    app = server.streamable_http_app(
        transport_security=transport_security(),
        custom_starlette_routes=[routing.Route("/healthz", healthz, methods=["GET"])],
    )
    app = AgentKeyMiddleware(app, rules, guard.audit_log, guard.metrics)
    # Outermost, so every answer can carry the close, refusals included.
    return ConnectionAgeMiddleware(app)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config_path = Path(os.environ.get("TOOLGATE_CONFIG", DEFAULT_CONFIG_PATH))
    # One database holds the audit log and the agent rules. For example
    # postgresql://toolgate_gateway:<password>@127.0.0.1:5432/toolgate
    database_url = os.environ.get("TOOLGATE_DATABASE_URL", "")
    try:
        config = load_config(config_path)
    except ConfigError as error:
        raise SystemExit(f"config error: {error}") from None
    if not database_url:
        raise SystemExit("database error: set TOOLGATE_DATABASE_URL (see README)")
    # The shared rate limit counts, for example redis://:<password>@127.0.0.1:6379/0
    redis_url = os.environ.get("TOOLGATE_REDIS_URL", "")
    if not redis_url:
        raise SystemExit("redis error: set TOOLGATE_REDIS_URL (see README)")
    try:
        check_redis(redis_url)
    except RateLimitError as error:
        raise SystemExit(f"redis error: {error}") from None
    try:
        check_connection(database_url)
    except AuditLogError as error:
        raise SystemExit(f"audit log error: {error}") from None
    try:
        refresh_seconds = refresh_seconds_from_setting(os.environ.get("TOOLGATE_RULES_REFRESH_SECONDS", ""))
        rules = RulesStore(database_url, refresh_seconds)
        # Load once before serving, so a broken setup fails here with one
        # clear line instead of refusing every agent later.
        policy = rules.load_now()
    except RulesError as error:
        raise SystemExit(f"rules error: {error}") from None
    try:
        metrics_port = metrics_port_from_setting(os.environ.get("METRICS_PORT", ""))
    except MetricsError as error:
        raise SystemExit(f"metrics error: {error}") from None
    if len(policy.agents) == 0:
        logger.warning("no agents yet: add them through admin-api (see README)")
    rules.start()
    metrics = GatewayMetrics()
    # One Redis client for the rate limits and the audit stream: both are one
    # quick command per call, with the same short timeout.
    redis_client = connect_redis(redis_url)
    audit_queue = AuditQueue(redis_client, AuditLog(database_url), metrics)
    gateway = Gateway(config)
    guard = Guard(gateway, audit_queue, RateLimiter(redis_client), metrics)
    port = int(os.environ.get("PORT", "8000"))
    if metrics_port == port:
        raise SystemExit(f"metrics error: METRICS_PORT must differ from PORT ({port})")
    try:
        start_metrics_server(guard.metrics, listen_host(), metrics_port)
    except OSError as error:
        raise SystemExit(f"metrics error: cannot listen on port {metrics_port}: {error.strerror}") from None
    logger.info("serving metrics on port %d", metrics_port)
    logger.info("reading agent rules from Postgres every %g seconds", refresh_seconds)
    # Both shutdown limits keep the whole stop under the pod's
    # terminationGracePeriodSeconds, after which Kubernetes kills it anyway.
    uvicorn.run(
        build_app(guard, rules.current),
        host=listen_host(),
        port=port,
        timeout_lame_duck=LAME_DUCK_SECONDS,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )


if __name__ == "__main__":
    main()
