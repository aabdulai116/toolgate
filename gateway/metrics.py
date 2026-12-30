"""The gateway's numbers for Prometheus.

They are served on their own port (9000 by default), not on the MCP port.
The front door only routes to the MCP port, so agents and anyone else who can
reach the gateway can't read agent names and call counts.
"""

from wsgiref.simple_server import WSGIServer

from prometheus_client import (
    CollectorRegistry,
    Counter,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    start_http_server,
)

DEFAULT_METRICS_PORT = 9000

# The tool label for names the gateway doesn't know. Every label value is a
# separate series that Prometheus keeps in memory, so made-up names must not
# each get their own.
UNKNOWN_TOOL = "unknown"

# Fixed lists, so a typo fails a test instead of quietly starting a series
# that no panel or alert reads.
BLOCKED_REASONS = ("not_permitted", "rate_limited", "bad_key")
UPSTREAM_ERROR_KINDS = ("unavailable", "timeout", "rejected", "tool_error")
AUDIT_WRITE_PATHS = ("queue", "database", "lost")

# Prometheus's default buckets, written out because the p99 alert compares
# against 0.5 s and needs a bucket edge exactly there. They stop at 10 s, the
# gateway's call time limit.
DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5, 10.0)


class MetricsError(Exception):
    pass


class GatewayMetrics:
    def __init__(self):
        # A registry per gateway instead of the library's global one: tests
        # build many gateways in one process, and the global registry refuses
        # a metric name it has already seen.
        self.registry = CollectorRegistry()
        # Memory, CPU and garbage collection numbers for this process, which
        # the global registry would have included on its own.
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        GCCollector(registry=self.registry)

        self.tool_calls = Counter(
            "toolgate_tool_calls",
            "Tool calls that reached the agent rules, by agent, tool and outcome (allowed, blocked, error).",
            ["agent", "tool", "outcome"],
            registry=self.registry,
        )
        self.call_duration = Histogram(
            "toolgate_tool_call_duration_seconds",
            "Time from receiving a tool call to answering it, for calls the gateway sent to a tool server.",
            ["tool"],
            buckets=DURATION_BUCKETS,
            registry=self.registry,
        )
        self.blocked_calls = Counter(
            "toolgate_blocked_calls",
            "Requests the gateway refused, by reason. bad_key counts every request without a valid key.",
            ["reason"],
            registry=self.registry,
        )
        self.upstream_errors = Counter(
            "toolgate_upstream_errors",
            "Forwarded calls that failed, by tool server and kind.",
            ["server", "kind"],
            registry=self.registry,
        )
        self.rate_limit_errors = Counter(
            "toolgate_rate_limit_errors",
            "Tool calls refused because Redis couldn't be asked for the rate limit.",
            registry=self.registry,
        )

        self.audit_writes = Counter(
            "toolgate_audit_writes",
            "Audit entries by where they went: queue (the Redis stream), database (straight to Postgres "
            "because Redis failed) or lost (both failed).",
            ["path"],
            registry=self.registry,
        )
        # Start every path at 0, so a query or alert on "database" or "lost"
        # sees 0 instead of nothing before the first one happens.
        for path in AUDIT_WRITE_PATHS:
            self.audit_writes.labels(path=path)

    def record_call(self, agent: str, tool: str, outcome: str, seconds: float, forwarded: bool) -> None:
        self.tool_calls.labels(agent=agent, tool=tool, outcome=outcome).inc()
        # Blocked calls answer in microseconds; timing them would pull p50 and
        # p99 down and hide slow tool servers.
        if forwarded:
            self.call_duration.labels(tool=tool).observe(seconds)

    def record_blocked(self, reason: str) -> None:
        if reason not in BLOCKED_REASONS:
            raise ValueError(f"unexpected blocked reason {reason!r}")
        self.blocked_calls.labels(reason=reason).inc()

    def record_audit_write(self, path: str) -> None:
        if path not in AUDIT_WRITE_PATHS:
            raise ValueError(f"unexpected audit write path {path!r}")
        self.audit_writes.labels(path=path).inc()

    def record_rate_limit_error(self) -> None:
        self.rate_limit_errors.inc()

    def record_upstream_error(self, server: str, kind: str) -> None:
        if kind not in UPSTREAM_ERROR_KINDS:
            raise ValueError(f"unexpected upstream error kind {kind!r}")
        self.upstream_errors.labels(server=server, kind=kind).inc()


def metrics_port_from_setting(setting: str) -> int:
    text = setting.strip()
    if text == "":
        return DEFAULT_METRICS_PORT
    if not text.isdigit():
        raise MetricsError(f"METRICS_PORT must be a whole number, got {setting!r}")
    port = int(text)
    if port < 1 or port > 65535:
        raise MetricsError(f"METRICS_PORT must be between 1 and 65535, got {port}")
    return port


def start_metrics_server(metrics: GatewayMetrics, host: str, port: int) -> WSGIServer:
    """Serve /metrics from a background thread and return the server."""
    server_and_thread = start_http_server(port, addr=host, registry=metrics.registry)
    server = server_and_thread[0]
    return server
