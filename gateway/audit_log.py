"""The audit log: one Postgres row for every tool call and every refused request.

Tool inputs are never stored, because they can hold private data. Only their
size in bytes is kept. The table, audit.audit_log, is made by audit-service
(services/audit-service/src/main/resources/db/migration).

Since Step 12 the gateway normally puts each entry on a Redis stream
(audit_queue.py) and audit-service saves it. This module writes straight to
Postgres, which the gateway does only when Redis can't take the entry.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import psycopg
from psycopg_pool import AsyncConnectionPool

# ON CONFLICT DO NOTHING: audit-service may also save this entry if it reached
# Redis after all (a timeout doesn't prove the XADD failed). The unique
# call_id keeps that to one row.
INSERT_ROW = """
INSERT INTO audit.audit_log (call_id, time, agent, method, tool, outcome, reason, duration_ms, input_bytes)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (call_id) DO NOTHING
"""

# The outcomes a row can have.
ALLOWED = "allowed"
BLOCKED = "blocked"
ERROR = "error"

CONNECT_TIMEOUT_SECONDS = 3
# How long one write waits for a free connection. Every tool call waits for
# its audit row, so while Postgres is down each call is this much slower.
WRITE_TIMEOUT_SECONDS = 2
MAX_CONNECTIONS = 4


@dataclass(frozen=True)
class AuditEntry:
    agent: str | None
    method: str
    tool: str | None
    outcome: str
    reason: str | None
    duration_ms: float
    input_bytes: int | None
    # Set here, when the call ends, not by Postgres: the row may be saved a
    # moment later, and its time must still be the time of the call.
    call_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    time: datetime = field(default_factory=lambda: datetime.now(UTC))


def without_nul(text: str | None) -> str | None:
    # Postgres text can't hold the NUL character, so a tool name like
    # "notes\x00" would make the write fail and the call go unrecorded.
    if text is None:
        return None
    return text.replace("\x00", "\\0")


class AuditLogError(Exception):
    pass


def check_connection(database_url: str) -> None:
    """Connect once and make sure we may add rows to the table. Used at
    startup, so a wrong setting stops the gateway at once instead of failing
    every call later."""
    try:
        with psycopg.connect(database_url, connect_timeout=CONNECT_TIMEOUT_SECONDS) as connection:
            row = connection.execute(
                "SELECT to_regclass('audit.audit_log') IS NOT NULL AND has_table_privilege('audit.audit_log', 'INSERT')"
            ).fetchone()
    except psycopg.Error as error:
        raise AuditLogError(f"cannot use the audit database: {error}") from None
    if not row[0]:
        raise AuditLogError(
            "audit.audit_log is missing or the audit database user may not add rows to it (audit-service makes it)"
        )


class AuditLog:
    def __init__(self, database_url: str):
        # A pool keeps a few connections open, so a write doesn't pay for a new
        # connection each time, and it replaces connections that broke (for
        # example after Postgres restarts).
        self.pool = AsyncConnectionPool(
            database_url,
            min_size=1,
            max_size=MAX_CONNECTIONS,
            timeout=WRITE_TIMEOUT_SECONDS,
            kwargs={"connect_timeout": CONNECT_TIMEOUT_SECONDS, "autocommit": True},
            # Test each connection before handing it out. Without this, after
            # Postgres restarts the pool hands out dead connections and audit
            # rows are lost (found in the Step 5 bug hunt). It costs one tiny
            # round trip per write.
            check=AsyncConnectionPool.check_connection,
            open=False,
        )
        self.is_open = False

    async def open(self) -> None:
        # The pool has to be opened inside the running event loop, which
        # doesn't exist yet when the gateway builds this object.
        if not self.is_open:
            self.is_open = True
            await self.pool.open(wait=False)

    async def write(self, entry: AuditEntry) -> None:
        await self.open()
        values = (
            entry.call_id,
            entry.time,
            without_nul(entry.agent),
            without_nul(entry.method),
            without_nul(entry.tool),
            entry.outcome,
            without_nul(entry.reason),
            round(entry.duration_ms, 2),
            entry.input_bytes,
        )
        async with self.pool.connection() as connection:
            await connection.execute(INSERT_ROW, values)

    async def rows(self) -> list[dict]:
        """Every row, oldest first. For tests and for checking the log by hand."""
        await self.open()
        async with self.pool.connection() as connection:
            cursor = await connection.execute("SELECT * FROM audit.audit_log ORDER BY id")
            names = []
            for column in cursor.description:
                names.append(column.name)
            result = []
            for row in await cursor.fetchall():
                result.append(dict(zip(names, row)))
        return result

    async def close(self) -> None:
        if self.is_open:
            await self.pool.close()
