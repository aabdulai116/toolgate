"""The audit log: one SQLite row for every tool call and every refused request.

Tool inputs are never stored, because they can hold private data. Only their
size in bytes is kept.
"""

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import anyio

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    time TEXT NOT NULL,
    agent TEXT,
    method TEXT NOT NULL,
    tool TEXT,
    outcome TEXT NOT NULL,
    reason TEXT,
    duration_ms REAL NOT NULL,
    input_bytes INTEGER
)
"""

INSERT_ROW = """
INSERT INTO audit_log (time, agent, method, tool, outcome, reason, duration_ms, input_bytes)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""

# The outcomes a row can have.
ALLOWED = "allowed"
BLOCKED = "blocked"
ERROR = "error"


@dataclass(frozen=True)
class AuditEntry:
    agent: str | None
    method: str
    tool: str | None
    outcome: str
    reason: str | None
    duration_ms: float
    input_bytes: int | None


class AuditLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # Writes run in worker threads (see write), so the connection must be
        # usable from more than one thread; the lock makes sure only one
        # thread uses it at a time.
        self.connection = sqlite3.connect(path, check_same_thread=False, autocommit=True)
        self.lock = threading.Lock()
        with self.lock:
            # WAL lets someone read the log while the gateway writes to it.
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute(CREATE_TABLE)

    def write_now(self, entry: AuditEntry) -> None:
        values = (
            datetime.now(UTC).isoformat(timespec="milliseconds"),
            entry.agent,
            entry.method,
            entry.tool,
            entry.outcome,
            entry.reason,
            round(entry.duration_ms, 2),
            entry.input_bytes,
        )
        with self.lock:
            self.connection.execute(INSERT_ROW, values)

    async def write(self, entry: AuditEntry) -> None:
        # SQLite blocks while it writes to disk. Running it in a worker thread
        # keeps the gateway free to serve other agents in the meantime.
        await anyio.to_thread.run_sync(self.write_now, entry)

    def rows(self) -> list[dict]:
        """Every row, oldest first. For tests and for checking the log by hand."""
        with self.lock:
            cursor = self.connection.execute("SELECT * FROM audit_log ORDER BY id")
            names = []
            for column in cursor.description:
                names.append(column[0])
            result = []
            for row in cursor.fetchall():
                result.append(dict(zip(names, row)))
        return result

    def close(self) -> None:
        with self.lock:
            self.connection.close()
