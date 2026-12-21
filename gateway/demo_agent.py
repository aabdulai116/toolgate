"""Act as one agent against a running gateway.

With no arguments it lists the agent's tools, then tries a notes tool and a
sql tool (the Step 3 done check). With a tool name, and optionally its inputs
as JSON, it calls just that tool.

Usage:
  TOOLGATE_KEY=<agent key> .venv/bin/python gateway/demo_agent.py
  TOOLGATE_KEY=<agent key> .venv/bin/python gateway/demo_agent.py tickets_search '{"query": "vpn"}'
"""

import asyncio
import json
import os
import sys

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

GATEWAY_URL = os.environ.get("TOOLGATE_URL", "http://127.0.0.1:8000/mcp")


def first_text(result) -> str:
    for block in result.content:
        if block.type == "text":
            return block.text
    return ""


def show(tool_name: str, result) -> None:
    status = "ok"
    if result.is_error:
        status = "error"
    print(f"{tool_name}: {status} - {first_text(result)[:300]}")


async def run(key: str, tool_name: str | None, arguments: dict) -> None:
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx2.AsyncClient(headers=headers) as http:
        async with Client(streamable_http_client(GATEWAY_URL, http_client=http)) as client:
            if tool_name is not None:
                result = await client.call_tool(tool_name, arguments)
                show(tool_name, result)
                return

            listed = await client.list_tools()
            names = []
            for tool in listed.tools:
                names.append(tool.name)
            print("tools I can see:", ", ".join(sorted(names)))

            result = await client.call_tool("notes_search", {"query": "deploy"})
            print("notes_search:", "error" if result.is_error else "ok", "-", first_text(result)[:80].replace("\n", " "))

            result = await client.call_tool("sql_query", {"sql": "SELECT COUNT(*) AS orders FROM orders"})
            print("sql_query:   ", "error" if result.is_error else "ok", "-", first_text(result)[:80].replace("\n", " "))


def leaf_errors(error: BaseException) -> list[BaseException]:
    """The client wraps errors in groups; return the errors inside them."""
    if isinstance(error, BaseExceptionGroup):
        leaves = []
        for inner in error.exceptions:
            leaves.extend(leaf_errors(inner))
        return leaves
    return [error]


def main() -> None:
    key = os.environ.get("TOOLGATE_KEY")
    if not key:
        raise SystemExit("set TOOLGATE_KEY to an agent key first (see README)")
    tool_name = None
    arguments = {}
    if len(sys.argv) >= 2:
        tool_name = sys.argv[1]
    if len(sys.argv) >= 3:
        try:
            arguments = json.loads(sys.argv[2])
        except ValueError as error:
            raise SystemExit(f"the tool inputs must be JSON, for example '{{\"query\": \"vpn\"}}': {error}") from None
        if not isinstance(arguments, dict):
            raise SystemExit("the tool inputs must be a JSON object, for example '{\"query\": \"vpn\"}'")
    try:
        asyncio.run(run(key, tool_name, arguments))
    except Exception as error:
        for leaf in leaf_errors(error):
            if isinstance(leaf, httpx2.ConnectError):
                raise SystemExit(f"could not reach the gateway at {GATEWAY_URL}; is it running?") from None
            if isinstance(leaf, MCPError):
                raise SystemExit("the gateway refused the request: check TOOLGATE_KEY and policy.yaml") from None
        raise


if __name__ == "__main__":
    sys.exit(main())
