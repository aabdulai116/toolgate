"""Builds MCP requests the way a 2026-07-28 client sends them, and decides
whether a reply counts as a success for the load test.

Kept apart from the locustfile, which needs Locust, so the tests can check it
without installing Locust.
"""

import json
from dataclasses import dataclass

PROTOCOL_VERSION = "2026-07-28"

# Every request carries these in params._meta; the gateway refuses requests
# without them, the same as a real MCP server would.
META = {
    "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
    "io.modelcontextprotocol/clientInfo": {"name": "toolgate-loadtest", "version": "1"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def headers(key: str, method: str, tool_name: str | None = None) -> dict:
    result = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        # The server checks these against the body, so a proxy can route a
        # request without reading it.
        "Mcp-Method": method,
    }
    if tool_name is not None:
        result["Mcp-Name"] = tool_name
    return result


def list_tools_body(request_id: int) -> str:
    body = {"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": {"_meta": META}}
    return json.dumps(body)


def call_tool_body(request_id: int, tool_name: str, arguments: dict) -> str:
    params = {"name": tool_name, "arguments": arguments, "_meta": META}
    body = {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": params}
    return json.dumps(body)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    # Why it failed, for Locust's failure list. Empty when ok.
    reason: str = ""


def first_text(result: dict) -> str:
    for block in result.get("content", []):
        if block.get("type") == "text":
            return block.get("text", "")
    return ""


def parse(status: int, text: str) -> tuple[dict | None, Verdict | None]:
    """The JSON-RPC result, or a failed Verdict if there isn't one."""
    if status != 200:
        return None, Verdict(False, f"HTTP {status}")
    try:
        reply = json.loads(text)
    except ValueError:
        return None, Verdict(False, "reply is not JSON")
    if not isinstance(reply, dict):
        return None, Verdict(False, "reply is not a JSON object")
    if "error" in reply:
        message = str(reply["error"].get("message", ""))
        return None, Verdict(False, "JSON-RPC error: " + message[:80])
    result = reply.get("result")
    if not isinstance(result, dict):
        return None, Verdict(False, "reply has no result")
    return result, None


def judge_tool_list(status: int, text: str, expected_tools: frozenset[str] | set[str]) -> Verdict:
    result, failed = parse(status, text)
    if failed is not None:
        return failed
    names = set()
    for tool in result.get("tools", []):
        names.add(tool.get("name"))
    if names != expected_tools:
        return Verdict(False, "wrong tool list")
    return Verdict(True)


def judge_allowed_call(status: int, text: str) -> Verdict:
    """A call the agent may make: it must reach the tool and work."""
    result, failed = parse(status, text)
    if failed is not None:
        return failed
    if result.get("isError"):
        # The first words say what kind of error, without the details that
        # would make every failure a separate line in Locust's report.
        words = first_text(result).split()
        return Verdict(False, "tool error: " + " ".join(words[:4]))
    return Verdict(True)


def judge_refused_call(status: int, text: str) -> Verdict:
    """A call the agent may not make: the gateway must refuse it as not permitted."""
    result, failed = parse(status, text)
    if failed is not None:
        return failed
    if not result.get("isError"):
        return Verdict(False, "a call that should be refused went through")
    if "is not permitted" not in first_text(result):
        words = first_text(result).split()
        return Verdict(False, "refused for the wrong reason: " + " ".join(words[:4]))
    return Verdict(True)


def short_error(error: BaseException) -> str:
    """A connection error as a short, stable line, so each kind of error is
    one line in Locust's report instead of one per call."""
    text = str(error)
    for known in ("Connection refused", "Connection reset", "Read timed out", "RemoteDisconnected", "timed out"):
        if known in text:
            return known
    return type(error).__name__

