"""Act as one agent against a running gateway: list its tools, then try a
notes tool and a sql tool. Used for the Step 3 done check.

Usage: TOOLGATE_KEY=<agent key> .venv/bin/python gateway/demo_agent.py
"""

import asyncio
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


async def run(key: str) -> None:
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx2.AsyncClient(headers=headers) as http:
        async with Client(streamable_http_client(GATEWAY_URL, http_client=http)) as client:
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
    try:
        asyncio.run(run(key))
    except Exception as error:
        for leaf in leaf_errors(error):
            if isinstance(leaf, httpx2.ConnectError):
                raise SystemExit(f"could not reach the gateway at {GATEWAY_URL}; is it running?") from None
            if isinstance(leaf, MCPError):
                raise SystemExit("the gateway refused the request: check TOOLGATE_KEY and policy.yaml") from None
        raise


if __name__ == "__main__":
    sys.exit(main())
