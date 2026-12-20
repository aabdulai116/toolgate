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
from mcp import Client
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError

from gateway_config import ConfigError, GatewayConfig, UpstreamServer, load_config

# The gateway talks to tool servers in the stateless MCP version, so each
# forwarded call stands on its own and no session has to be kept alive.
UPSTREAM_PROTOCOL_VERSION = "2026-07-28"

# Guards against a broken server that keeps returning a next page forever.
MAX_TOOL_LIST_PAGES = 20

# The gateway asks the tool servers for their tools at most this often.
MIN_REFRESH_INTERVAL_SECONDS = 5.0

DEFAULT_CONFIG_PATH = Path(__file__).parent.parent / "toolgate.yaml"

logger = logging.getLogger("toolgate.gateway")

ConnectFn = Callable[[UpstreamServer], AbstractAsyncContextManager[Any]]


@dataclass(frozen=True)
class Route:
    server: UpstreamServer
    tool_name: str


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

    async def refresh_if_stale(self) -> None:
        now = time.monotonic()
        if self.last_refresh_started is not None:
            age = now - self.last_refresh_started
            if age < self.min_refresh_interval_seconds:
                return
        # Set before the refresh, so requests that arrive while it runs don't
        # start refreshes of their own.
        self.last_refresh_started = now
        await self.refresh_tools()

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
        except Exception as error:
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
        route = self.find_route(public_name)
        if route is None:
            # The agent may call a tool before ever listing, or a server may
            # have been down at the last refresh. Refresh (if allowed) and look again.
            await self.refresh_if_stale()
            route = self.find_route(public_name)
        if route is None:
            return error_result(f"unknown tool: {public_name!r}")

        server_name = route.server.name
        try:
            with anyio.fail_after(self.config.call_timeout_seconds):
                async with self.connect(route.server) as client:
                    return await client.call_tool(route.tool_name, arguments)
        except TimeoutError:
            logger.warning("%s timed out on %s", server_name, route.tool_name)
            return error_result(
                f"the {server_name} server did not answer within {self.config.call_timeout_seconds:g} seconds"
            )
        except MCPError as error:
            logger.warning("%s rejected %s: %r", server_name, route.tool_name, error)
            return error_result(f"the {server_name} server rejected the call: {error}")
        except Exception as error:
            logger.warning("could not reach %s for %s: %r", server_name, route.tool_name, error)
            return error_result(f"the {server_name} server is unavailable right now")


def build_server(gateway: Gateway) -> Server:
    async def handle_list_tools(
        ctx: ServerRequestContext, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        # Agents may use the older handshake versions or 2026-07-28; logging
        # it shows which ones real clients send.
        logger.info("tools/list (agent MCP version %s)", ctx.protocol_version)
        tools = await gateway.list_tools()
        return types.ListToolsResult(tools=tools)

    async def handle_call_tool(ctx: ServerRequestContext, params: types.CallToolRequestParams) -> types.CallToolResult:
        logger.info("tools/call %r (agent MCP version %s)", params.name, ctx.protocol_version)
        arguments = params.arguments
        if arguments is None:
            arguments = {}
        return await gateway.call_tool(params.name, arguments)

    return Server(
        "toolgate",
        on_list_tools=handle_list_tools,
        on_call_tool=handle_call_tool,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config_path = Path(os.environ.get("TOOLGATE_CONFIG", DEFAULT_CONFIG_PATH))
    try:
        config = load_config(config_path)
    except ConfigError as error:
        raise SystemExit(f"config error: {error}") from None
    gateway = Gateway(config)
    server = build_server(gateway)
    host = "127.0.0.1"
    port = int(os.environ.get("PORT", "8000"))
    app = server.streamable_http_app(host=host)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
