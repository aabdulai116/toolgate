import os

import psycopg
import pytest
import seed_db
import sql_server
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from sql_server import list_tables, mcp, query

from conftest import postgres_conninfo


@pytest.fixture(scope="module")
def shop_database(make_test_database):
    """One fresh copy of the sample shop database for this file. The tests
    only read it, and some check that it didn't change."""
    return make_test_database("shop.sql")


@pytest.fixture(autouse=True)
def as_sql_reader(shop_database, monkeypatch):
    url = postgres_conninfo("sql_reader", os.environ["SQL_READER_DB_PASSWORD"], shop_database)
    monkeypatch.setattr(sql_server, "DATABASE_URL", url)


def row_counts(postgres_admin, database):
    conninfo = postgres_admin.replace("dbname=postgres", f"dbname={database}")
    with psycopg.connect(conninfo) as connection:
        counts = []
        for table in ["customers", "orders", "products"]:
            counts.append(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    return counts


def test_shop_sql_file_is_up_to_date():
    # db/shop.sql is made by seed_db.py; this catches an edit to one without the other.
    assert seed_db.OUTPUT_PATH.read_text() == seed_db.build_shop_sql()


def test_list_tables_shows_tables_and_columns():
    tables = list_tables()
    names = [table["name"] for table in tables]
    assert names == ["customers", "orders", "products"]
    assert tables[2]["columns"] == ["id", "name", "category", "price_cents"]


def test_select_returns_columns_and_rows():
    result = query("SELECT name, city FROM customers WHERE city = 'Boston' ORDER BY name")
    assert result["columns"] == ["name", "city"]
    assert result["rows"] == [["Hugo Laurent", "Boston"], ["Ivy Chen", "Boston"], ["Noah Fischer", "Boston"]]
    assert result["truncated"] is False


def test_percent_sign_in_sql_works():
    result = query("SELECT name FROM customers WHERE name LIKE 'A%'")
    assert result["rows"] == [["Ada Okafor"]]


def test_join_and_aggregate_work():
    result = query(
        "SELECT p.category, SUM(o.quantity) FROM orders o "
        "JOIN products p ON p.id = o.product_id GROUP BY p.category ORDER BY p.category"
    )
    categories = [row[0] for row in result["rows"]]
    assert categories == ["hardware", "software", "training"]


def test_postgres_types_become_json_values():
    result = query("SELECT avg(quantity) > 1, min(ordered_on), avg(quantity)::numeric(4,2), ARRAY[1,2] FROM orders")
    row = result["rows"][0]
    assert row[0] is True
    assert row[1] == "2026-01-04"
    assert isinstance(row[2], float)
    assert row[3] == "[1, 2]"


def test_result_is_capped_at_max_rows():
    result = query("SELECT x FROM generate_series(1, 500) AS x")
    assert len(result["rows"]) == sql_server.MAX_ROWS
    assert result["truncated"] is True


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO customers (id, name, city) VALUES (99, 'Eve', 'Nowhere')",
        "UPDATE products SET price_cents = 0",
        "DELETE FROM orders",
        "DROP TABLE orders",
        "CREATE TABLE extra (x int)",
        "CREATE TEMP TABLE extra (x int)",
        "TRUNCATE orders",
        "SELECT pg_read_file('/etc/passwd')",
    ],
)
def test_changes_are_refused(sql, postgres_admin, shop_database):
    before = row_counts(postgres_admin, shop_database)
    with pytest.raises(ToolError, match="only SELECT"):
        query(sql)
    assert row_counts(postgres_admin, shop_database) == before


def test_turning_off_read_only_doesnt_help(postgres_admin, shop_database):
    before = row_counts(postgres_admin, shop_database)
    with pytest.raises(ToolError):
        query("SET default_transaction_read_only = off")
    with pytest.raises(ToolError, match="only SELECT"):
        query("DELETE FROM orders")
    assert row_counts(postgres_admin, shop_database) == before


def test_two_statements_are_refused(postgres_admin, shop_database):
    before = row_counts(postgres_admin, shop_database)
    with pytest.raises(ToolError, match="one statement"):
        query("SELECT 1; DELETE FROM orders")
    assert row_counts(postgres_admin, shop_database) == before


def test_time_limit_cant_be_turned_off_in_the_same_call():
    with pytest.raises(ToolError, match="one statement"):
        query("SET statement_timeout = 0; SELECT pg_sleep(5)")


def test_bytes_come_back_as_hex_text():
    result = query("SELECT '\\x00ff10'::bytea AS raw")
    assert result["rows"] == [["00ff10"]]


@pytest.mark.anyio
async def test_mcp_client_can_receive_bytes_result():
    async with Client(mcp) as client:
        result = await client.call_tool("query", {"sql": "SELECT 'abc'::bytea"})
    assert not result.is_error
    assert result.structured_content["rows"] == [["616263"]]


def test_runaway_query_hits_time_limit(monkeypatch):
    monkeypatch.setattr(sql_server, "TIME_LIMIT_SECONDS", 0.2)
    with pytest.raises(ToolError, match="took longer"):
        query("SELECT pg_sleep(3)")


def test_other_databases_are_out_of_reach(monkeypatch):
    url = postgres_conninfo("sql_reader", os.environ["SQL_READER_DB_PASSWORD"], "postgres")
    monkeypatch.setattr(sql_server, "DATABASE_URL", url)
    with pytest.raises(ToolError, match="unavailable"):
        query("SELECT 1")


def test_syntax_error_gives_clear_error():
    with pytest.raises(ToolError, match="query failed"):
        query("SELEKT * FROM orders")


def test_unknown_table_gives_clear_error():
    with pytest.raises(ToolError, match='relation "invoices" does not exist'):
        query("SELECT * FROM invoices")


def test_empty_sql_is_refused():
    with pytest.raises(ToolError):
        query("  ")


def test_database_down_gives_clear_error(monkeypatch):
    monkeypatch.setattr(sql_server, "DATABASE_URL", "postgresql://sql_reader:x@127.0.0.1:1/shop")
    with pytest.raises(ToolError, match="database is unavailable"):
        query("SELECT 1")


def test_missing_setting_gives_clear_error(monkeypatch):
    monkeypatch.setattr(sql_server, "DATABASE_URL", "")
    with pytest.raises(ToolError, match="SQL_DATABASE_URL"):
        query("SELECT 1")


@pytest.mark.anyio
async def test_mcp_client_sees_both_tools():
    async with Client(mcp) as client:
        result = await client.list_tools()
    names = sorted(tool.name for tool in result.tools)
    assert names == ["list_tables", "query"]
