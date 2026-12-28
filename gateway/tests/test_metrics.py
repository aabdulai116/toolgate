"""The gateway's Prometheus metrics, on their own: names, labels and the
separate /metrics server. How the guard fills them is in test_guard.py."""

import urllib.request

import pytest
from metrics import GatewayMetrics, MetricsError, metrics_port_from_setting, start_metrics_server


def sample(metrics, name, labels):
    return metrics.registry.get_sample_value(name, labels)


def test_a_new_registry_starts_empty():
    metrics = GatewayMetrics()
    assert sample(metrics, "toolgate_tool_calls_total", {"agent": "a", "tool": "t", "outcome": "allowed"}) is None


def test_each_gateway_metrics_has_its_own_registry():
    # Tests build many gateways in one process; a shared registry would
    # refuse the second set of metrics with "Duplicated timeseries".
    first = GatewayMetrics()
    second = GatewayMetrics()
    first.record_blocked("bad_key")
    assert sample(first, "toolgate_blocked_calls_total", {"reason": "bad_key"}) == 1
    assert sample(second, "toolgate_blocked_calls_total", {"reason": "bad_key"}) is None


def test_forwarded_call_is_counted_and_timed():
    metrics = GatewayMetrics()
    metrics.record_call("analyst", "sql_query", "allowed", seconds=0.3, forwarded=True)
    assert sample(metrics, "toolgate_tool_calls_total", {"agent": "analyst", "tool": "sql_query", "outcome": "allowed"}) == 1
    assert sample(metrics, "toolgate_tool_call_duration_seconds_count", {"tool": "sql_query"}) == 1
    # 0.3 s is inside the 0.5 s bucket, which the p99 alert depends on.
    assert sample(metrics, "toolgate_tool_call_duration_seconds_bucket", {"tool": "sql_query", "le": "0.5"}) == 1
    assert sample(metrics, "toolgate_tool_call_duration_seconds_bucket", {"tool": "sql_query", "le": "0.25"}) == 0


def test_call_that_never_left_the_gateway_is_counted_but_not_timed():
    metrics = GatewayMetrics()
    metrics.record_call("reader", "sql_query", "blocked", seconds=0.001, forwarded=False)
    assert sample(metrics, "toolgate_tool_calls_total", {"agent": "reader", "tool": "sql_query", "outcome": "blocked"}) == 1
    assert sample(metrics, "toolgate_tool_call_duration_seconds_count", {"tool": "sql_query"}) is None


@pytest.mark.parametrize("reason", ["not_permitted", "rate_limited", "bad_key"])
def test_blocked_reasons_are_accepted(reason):
    metrics = GatewayMetrics()
    metrics.record_blocked(reason)
    assert sample(metrics, "toolgate_blocked_calls_total", {"reason": reason}) == 1


def test_an_unexpected_blocked_reason_is_refused():
    # Reasons are a fixed list so a typo can't quietly start a new series
    # that no dashboard panel or alert looks at.
    metrics = GatewayMetrics()
    with pytest.raises(ValueError):
        metrics.record_blocked("not permitted")


@pytest.mark.parametrize("kind", ["unavailable", "timeout", "rejected", "tool_error"])
def test_upstream_error_kinds_are_accepted(kind):
    metrics = GatewayMetrics()
    metrics.record_upstream_error("sql", kind)
    assert sample(metrics, "toolgate_upstream_errors_total", {"server": "sql", "kind": kind}) == 1


def test_an_unexpected_upstream_error_kind_is_refused():
    metrics = GatewayMetrics()
    with pytest.raises(ValueError):
        metrics.record_upstream_error("sql", "boom")


def test_metrics_server_serves_the_text_format():
    metrics = GatewayMetrics()
    metrics.record_blocked("rate_limited")
    server = start_metrics_server(metrics, "127.0.0.1", 0)
    try:
        port = server.server_port
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as response:
            body = response.read().decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
    assert 'toolgate_blocked_calls_total{reason="rate_limited"} 1.0' in body


@pytest.mark.parametrize(("setting", "expected"), [("", 9000), ("9100", 9100), (" 9001 ", 9001)])
def test_metrics_port_setting(setting, expected):
    assert metrics_port_from_setting(setting) == expected


@pytest.mark.parametrize("setting", ["abc", "0", "70000", "-1", "9000.5"])
def test_bad_metrics_port_setting_is_refused(setting):
    with pytest.raises(MetricsError):
        metrics_port_from_setting(setting)
