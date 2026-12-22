import psycopg
import pytest

from audit_log import ALLOWED, AuditEntry, AuditLog

pytestmark = pytest.mark.anyio


def entry(tool):
    return AuditEntry(
        agent="reader",
        method="tools/call",
        tool=tool,
        outcome=ALLOWED,
        reason=None,
        duration_ms=1.0,
        input_bytes=2,
    )


async def test_writes_survive_postgres_dropping_the_connections(audit_database_url, postgres_admin):
    # This is what a Postgres restart does to the gateway's open connections.
    # Before the fix, the pool handed out the dead connection and the row was lost.
    audit_log = AuditLog(audit_database_url)
    await audit_log.write(entry("before"))

    with psycopg.connect(postgres_admin, autocommit=True) as admin:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'toolgate_gateway'"
        )

    await audit_log.write(entry("after"))
    tools = []
    for row in await audit_log.rows():
        tools.append(row["tool"])
    await audit_log.close()
    assert tools == ["before", "after"]
