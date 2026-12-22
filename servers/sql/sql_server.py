"""sql-server: an MCP tool server that answers read only questions about the
sample shop database in Postgres."""

import datetime
import decimal
import logging
import os
from typing import TypedDict

import mcp_types
import psycopg
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from http_settings import listen_host, transport_security

# For example postgresql://sql_reader:<password>@127.0.0.1:5432/shop
DATABASE_URL = os.environ.get("SQL_DATABASE_URL", "")
MAX_ROWS = 100
TIME_LIMIT_SECONDS = 2.0
MAX_SQL_LENGTH = 5000
CONNECT_TIMEOUT_SECONDS = 3

# Postgres error codes (SQLSTATE) that mean "this tried to change something".
# Each is a second line of defense: the sql_reader role has no rights to
# change anything, and every transaction it starts is read only.
WRITE_REFUSED = {
    "25006",  # read_only_sql_transaction
    "42501",  # insufficient_privilege
}
QUERY_CANCELED = "57014"  # statement_timeout reached
SYNTAX_ERROR = "42601"

# Every tool here only reads. Without these hints MCP clients must assume a
# tool may change or destroy data, and may ask a person before each call.
READ_ONLY = mcp_types.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

logger = logging.getLogger("sql_server")

mcp = MCPServer("sql-server")


class TableInfo(TypedDict):
    name: str
    columns: list[str]


class QueryResult(TypedDict):
    columns: list[str]
    rows: list[list[str | int | float | bool | None]]
    truncated: bool


def open_read_only() -> psycopg.Connection:
    if not DATABASE_URL:
        raise ToolError("the database is not set up: SQL_DATABASE_URL is empty")
    time_limit_ms = int(TIME_LIMIT_SECONDS * 1000)
    try:
        connection = psycopg.connect(
            DATABASE_URL,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            options=f"-c statement_timeout={time_limit_ms} -c default_transaction_read_only=on",
        )
    except psycopg.Error as error:
        # The details go to our own log only; agents don't need to know where
        # the database lives.
        logger.warning("cannot connect to the database: %s", error)
        raise ToolError("the database is unavailable right now") from error
    connection.read_only = True
    return connection


def to_json_value(value):
    """Turn one Postgres value into something JSON can carry."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (datetime.date, datetime.time)):
        # datetime.datetime is a kind of date, so this covers it too.
        return value.isoformat()
    if isinstance(value, (bytes, memoryview)):
        # JSON can't carry raw bytes, so send them as hex text.
        return bytes(value).hex()
    # Anything else (arrays, JSON, intervals, ...) comes back as text.
    return str(value)


@mcp.tool(annotations=READ_ONLY)
def list_tables() -> list[TableInfo]:
    """List the tables in the database and the columns of each one."""
    connection = open_read_only()
    try:
        rows = connection.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"
        ).fetchall()
    finally:
        connection.close()

    tables = []
    for table_name, column_name in rows:
        if not tables or tables[-1]["name"] != table_name:
            tables.append(TableInfo(name=table_name, columns=[]))
        tables[-1]["columns"].append(column_name)
    return tables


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
    try:
        # prepare=True sends the query as a prepared statement, which Postgres
        # allows to hold only one command. Without it, "SET statement_timeout = 0;
        # SELECT ..." would turn off the time limit for the second command.
        cursor = connection.execute(sql, prepare=True)
        if cursor.description is None:
            raise ToolError("the query returned no rows; only SELECT queries are allowed")
        rows = cursor.fetchmany(MAX_ROWS + 1)
        columns = []
        for column in cursor.description:
            columns.append(column.name)
    except psycopg.Error as error:
        message = error.diag.message_primary or str(error)
        if error.sqlstate in WRITE_REFUSED:
            raise ToolError("only SELECT queries are allowed") from error
        if error.sqlstate == QUERY_CANCELED:
            raise ToolError(f"query took longer than {TIME_LIMIT_SECONDS:g} seconds") from error
        if error.sqlstate == SYNTAX_ERROR and "multiple commands" in message:
            raise ToolError("send one statement at a time") from error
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
            values.append(to_json_value(value))
        result_rows.append(values)

    return QueryResult(columns=columns, rows=result_rows, truncated=truncated)


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> JSONResponse:
    # Says the process is up and serving HTTP. It does not touch the database:
    # Kubernetes restarts a service whose health check fails, and restarting
    # sql-server can't fix a database that is down.
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    if not DATABASE_URL:
        raise SystemExit("set SQL_DATABASE_URL first, for example postgresql://sql_reader:<password>@127.0.0.1:5432/shop")
    port = int(os.environ.get("PORT", "8002"))
    mcp.run("streamable-http", host=listen_host(), port=port, transport_security=transport_security())
