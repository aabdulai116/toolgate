"""Check every HTTP request's agent key before it reaches the MCP server.

A request without a valid "Authorization: Bearer <key>" header is refused with
401 and written to the audit log. A valid key's agent is stored on the request,
where the MCP handlers read it back.
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any

from audit_log import BLOCKED, AuditEntry, AuditLog
from audit_queue import AuditQueue
from metrics import GatewayMetrics
from policy import AgentPolicy, Policy

logger = logging.getLogger("toolgate.gateway")

# The key under which the agent is stored in the request's state.
AGENT_STATE_KEY = "toolgate_agent"
HEALTH_PATH = "/healthz"

# A refused request's body is read only to note what it asked for in the audit
# log. Reading stops here so a huge body can't use up memory.
MAX_REFUSED_BODY_BYTES = 64 * 1024


def read_bearer_key(scope: dict) -> str | None:
    for header in scope.get("headers", []):
        name = header[0]
        value = header[1]
        if name.lower() != b"authorization":
            continue
        text = value.decode("latin-1").strip()
        parts = text.split(None, 1)
        if len(parts) != 2:
            return None
        scheme = parts[0]
        key = parts[1].strip()
        # The scheme name is not case sensitive (RFC 9110), the key is.
        if scheme.lower() != "bearer" or key == "":
            return None
        return key
    return None


def agent_from_scope(scope: dict) -> AgentPolicy | None:
    state = scope.get("state")
    if not isinstance(state, dict):
        return None
    return state.get(AGENT_STATE_KEY)


def input_size(arguments: Any) -> int:
    """The size of a tool call's inputs, in bytes of compact JSON."""
    if arguments is None:
        arguments = {}
    try:
        text = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        return 0
    return len(text.encode("utf-8"))


async def read_limited_body(receive) -> bytes:
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return body
        body = body + message.get("body", b"")
        if len(body) > MAX_REFUSED_BODY_BYTES:
            return b""
        if not message.get("more_body", False):
            return body


def describe_request(scope: dict, body: bytes) -> tuple[str, str | None, int | None]:
    """Work out (method, tool, input size) for an audit row, without trusting the body."""
    if scope.get("method") != "POST":
        return (f"HTTP {scope.get('method')}", None, None)
    try:
        message = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return ("unknown", None, None)
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return ("unknown", None, None)
    method = message["method"][:100]
    if method != "tools/call":
        return (method, None, None)
    params = message.get("params")
    if not isinstance(params, dict):
        return (method, None, None)
    tool = params.get("name")
    if not isinstance(tool, str):
        tool = None
    else:
        tool = tool[:200]
    return (method, tool, input_size(params.get("arguments")))


class AgentKeyMiddleware:
    def __init__(self, app, rules: Callable[[], Policy], audit_log: AuditLog | AuditQueue, metrics: GatewayMetrics):
        self.app = app
        self.metrics = metrics
        # A function, not a Policy, because the rules are replaced every few
        # seconds; each request asks for the latest ones.
        self.rules = rules
        self.audit_log = audit_log

    async def __call__(self, scope, receive, send) -> None:
        # Lifespan messages (startup and shutdown) carry no key and pass through.
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # The health check must work without a key, so Docker and Kubernetes
        # can call it. It reveals nothing but "ok".
        if scope["path"] == HEALTH_PATH:
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        key = read_bearer_key(scope)
        agent = None
        if key is not None:
            agent = self.rules().find_agent(key)

        if agent is None:
            if key is None:
                reason = "missing key"
            else:
                reason = "wrong key"
            await self.refuse(scope, receive, send, reason, started)
            return

        # Starlette's Request.state reads this same dict, so the MCP handlers
        # can see which agent sent the request.
        state = scope.setdefault("state", {})
        state[AGENT_STATE_KEY] = agent
        await self.app(scope, receive, send)

    async def refuse(self, scope, receive, send, reason: str, started: float) -> None:
        self.metrics.record_blocked("bad_key")
        body = await read_limited_body(receive)
        description = describe_request(scope, body)
        method = description[0]
        tool = description[1]
        size = description[2]
        entry = AuditEntry(
            agent=None,
            method=method,
            tool=tool,
            outcome=BLOCKED,
            reason=reason,
            duration_ms=(time.perf_counter() - started) * 1000,
            input_bytes=size,
        )
        try:
            await self.audit_log.write(entry)
        except Exception:
            # The request is refused either way; a broken audit log must not
            # turn the refusal into a crash.
            logger.exception("could not write audit row: %r", entry)
        message = json.dumps({"error": f"{reason}: send 'Authorization: Bearer <agent key>'"}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(message)).encode("ascii")),
                    (b"www-authenticate", b'Bearer realm="toolgate"'),
                ],
            }
        )
        await send({"type": "http.response.body", "body": message})
