import socket

import pytest
import redis.asyncio
from audit_log import ALLOWED, BLOCKED, AuditEntry, AuditLog
from audit_queue import STREAM, AuditQueue
from metrics import GatewayMetrics
from rate_limit import connect as connect_redis

pytestmark = pytest.mark.anyio


def entry(tool="notes_search", agent="reader", reason=None, input_bytes=2):
    return AuditEntry(
        agent=agent,
        method="tools/call",
        tool=tool,
        outcome=ALLOWED,
        reason=reason,
        duration_ms=1.234,
        input_bytes=input_bytes,
    )


def written(metrics, path):
    return metrics.registry.get_sample_value("toolgate_audit_writes_total", {"path": path})


def dead_redis_url():
    # A port nothing listens on, so every command fails at once.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    return f"redis://127.0.0.1:{free}/0"


async def read_stream(redis_url):
    client = redis.asyncio.Redis.from_url(redis_url, decode_responses=True)
    events = await client.xrange(STREAM)
    await client.aclose()
    return events


async def test_an_entry_goes_on_the_stream_and_not_to_postgres(redis_url, audit_database_url):
    metrics = GatewayMetrics()
    audit_log = AuditLog(audit_database_url)
    queue = AuditQueue(connect_redis(redis_url), audit_log, metrics)
    sent = entry()
    await queue.write(sent)

    events = await read_stream(redis_url)
    assert len(events) == 1
    fields = events[0][1]
    assert fields["call_id"] == sent.call_id
    assert fields["time"] == sent.time.isoformat()
    assert fields["time"].endswith("+00:00")
    assert fields["agent"] == "reader"
    assert fields["tool"] == "notes_search"
    assert fields["outcome"] == "allowed"
    assert fields["duration_ms"] == "1.23"
    assert fields["input_bytes"] == "2"
    assert "reason" not in fields
    assert await audit_log.rows() == []
    assert written(metrics, "queue") == 1
    await audit_log.close()


async def test_missing_values_are_left_out_of_the_event(redis_url, audit_database_url):
    # A request with a bad key has no agent, and some have no tool or size.
    # Redis can't store "no value", so the field is left out.
    queue = AuditQueue(connect_redis(redis_url), AuditLog(audit_database_url), GatewayMetrics())
    refused = AuditEntry(
        agent=None,
        method="tools/list",
        tool=None,
        outcome=BLOCKED,
        reason="wrong key",
        duration_ms=0.1,
        input_bytes=None,
    )
    await queue.write(refused)
    fields = (await read_stream(redis_url))[0][1]
    assert "agent" not in fields
    assert "tool" not in fields
    assert "input_bytes" not in fields
    assert fields["reason"] == "wrong key"


async def test_nul_characters_are_replaced_in_the_event(redis_url, audit_database_url):
    queue = AuditQueue(connect_redis(redis_url), AuditLog(audit_database_url), GatewayMetrics())
    await queue.write(entry(tool="notes\x00search"))
    fields = (await read_stream(redis_url))[0][1]
    assert fields["tool"] == "notes\\0search"


async def test_redis_down_writes_the_entry_to_postgres_with_its_call_id(audit_database_url):
    metrics = GatewayMetrics()
    audit_log = AuditLog(audit_database_url)
    queue = AuditQueue(connect_redis(dead_redis_url()), audit_log, metrics)
    sent = entry()
    await queue.write(sent)

    rows = await audit_log.rows()
    assert len(rows) == 1
    assert str(rows[0]["call_id"]) == sent.call_id
    assert rows[0]["time"] == sent.time
    assert rows[0]["tool"] == "notes_search"
    assert written(metrics, "database") == 1
    assert written(metrics, "queue") == 0
    await audit_log.close()


async def test_both_down_counts_the_entry_as_lost_without_raising():
    metrics = GatewayMetrics()
    audit_log = AuditLog("postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate")
    queue = AuditQueue(connect_redis(dead_redis_url()), audit_log, metrics)
    await queue.write(entry())
    assert written(metrics, "lost") == 1
    await audit_log.close()


async def test_the_same_entry_written_twice_is_one_row(audit_database_url):
    # A timeout doesn't prove the XADD failed, so an entry can reach both
    # Postgres (through the fallback) and audit-service. The call_id keeps it
    # to one row.
    audit_log = AuditLog(audit_database_url)
    sent = entry()
    await audit_log.write(sent)
    await audit_log.write(sent)
    assert len(await audit_log.rows()) == 1
    await audit_log.close()


def test_every_entry_gets_its_own_call_id_and_a_utc_time():
    first = entry()
    second = entry()
    assert first.call_id != second.call_id
    assert first.time.utcoffset().total_seconds() == 0
