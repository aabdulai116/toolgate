"""sql-server: an MCP tool server that answers read only questions about a SQLite database."""

import os
import sqlite3
import time
from pathlib import Path
from typing import TypedDict

import mcp_types
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

DB_PATH = Path(os.environ.get("SQL_DB_PATH", Path(__file__).parent / "sample.db"))
MAX_ROWS = 100
TIME_LIMIT_SECONDS = 2.0
MAX_SQL_LENGTH = 5000

# Everything a plain SELECT needs, and nothing else. SQLite asks the
# authorizer about each action while it prepares a statement, so writes,
# ATTACH, PRAGMA and schema changes are refused before they run.
# Read only mode alone is not enough: it still lets ATTACH create and
# write a different file.
ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,  # WITH RECURSIVE; the time limit stops runaway loops
}

# Every tool here only reads. Without these hints MCP clients must assume a
# tool may change or destroy data, and may ask a person before each call.
READ_ONLY = mcp_types.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

mcp = MCPServer("sql-server")


class TableInfo(TypedDict):
    name: str
    columns: list[str]


class QueryResult(TypedDict):
    columns: list[str]
    rows: list[list[str | int | float | None]]
    truncated: bool


def open_read_only() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise ToolError("database file not found; run servers/sql/seed_db.py first")
    # as_uri() escapes characters like spaces in the path.
    uri = DB_PATH.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, autocommit=True)


def only_reads(action, arg1, arg2, db_name, source):
    if action in ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


@mcp.tool(annotations=READ_ONLY)
def list_tables() -> list[TableInfo]:
    """List the tables in the database and the columns of each one."""
    connection = open_read_only()
    try:
        table_rows = connection.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        tables = []
        for table_row in table_rows:
            table_name = table_row[0]
            column_rows = connection.execute("SELECT name FROM pragma_table_info(?)", (table_name,)).fetchall()
            columns = []
            for column_row in column_rows:
                columns.append(column_row[0])
            tables.append(TableInfo(name=table_name, columns=columns))
        return tables
    finally:
        connection.close()


@mcp.tool(annotations=READ_ONLY)
def query(sql: str) -> QueryResult:
    """Run one read only SELECT query and return the rows.

    Only SELECT is allowed. At most 100 rows come back; "truncated" is true
    when there were more.
    """
    if not sql.strip():
        raise ToolError("sql must not be empty")
    if len(sql) > MAX_SQL_LENGTH:
        raise ToolError(f"sql must be at most {MAX_SQL_LENGTH} characters")

    connection = open_read_only()
    connection.set_authorizer(only_reads)

    deadline = time.monotonic() + TIME_LIMIT_SECONDS

    def past_deadline():
        # A nonzero return tells SQLite to stop the query.
        return time.monotonic() > deadline

    # Called every 10,000 SQLite steps, which is often enough to stop
    # within a few milliseconds of the deadline.
    connection.set_progress_handler(past_deadline, 10_000)

    try:
        cursor = connection.execute(sql)
        rows = cursor.fetchmany(MAX_ROWS + 1)
        columns = []
        if cursor.description is not None:
            for column in cursor.description:
                columns.append(column[0])
    except sqlite3.DatabaseError as error:
        # Also catches ProgrammingError, which Python raises for more than
        # one statement in a single call.
        message = str(error)
        # SQLite words this two ways, depending on when the authorizer says no.
        if "not authorized" in message or "authorization denied" in message:
            raise ToolError("only SELECT queries are allowed") from error
        if "interrupted" in message:
            raise ToolError(f"query took longer than {TIME_LIMIT_SECONDS:g} seconds") from error
        raise ToolError(f"query failed: {message}") from error
    finally:
        connection.close()

    truncated = len(rows) > MAX_ROWS
    if truncated:
        rows = rows[:MAX_ROWS]

    result_rows = []
    for row in rows:
        values = []
        for value in row:
            if isinstance(value, bytes):
                # JSON can't carry raw bytes, so send them as hex text.
                values.append(value.hex())
            else:
                values.append(value)
        result_rows.append(values)

    return QueryResult(columns=columns, rows=result_rows, truncated=truncated)


if __name__ == "__main__":
    if not DB_PATH.exists():
        raise SystemExit(f"{DB_PATH} not found; run servers/sql/seed_db.py first")
    port = int(os.environ.get("PORT", "8002"))
    mcp.run("streamable-http", host="127.0.0.1", port=port)
