import hashlib

import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

import sql_server
from seed_db import create_sample_db
from sql_server import list_tables, mcp, query


@pytest.fixture(autouse=True)
def sample_db(tmp_path, monkeypatch):
    """Give every test its own fresh copy of the sample database."""
    path = tmp_path / "sample.db"
    create_sample_db(path)
    monkeypatch.setattr(sql_server, "DB_PATH", path)
    return path


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


def test_join_and_aggregate_work():
    result = query(
        "SELECT p.category, SUM(o.quantity) FROM orders o "
        "JOIN products p ON p.id = o.product_id GROUP BY p.category ORDER BY p.category"
    )
    categories = [row[0] for row in result["rows"]]
    assert categories == ["hardware", "software", "training"]


def test_result_is_capped_at_max_rows():
    result = query("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 500) SELECT x FROM n")
    assert len(result["rows"]) == sql_server.MAX_ROWS
    assert result["truncated"] is True


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO customers (name, city) VALUES ('Eve', 'Nowhere')",
        "UPDATE products SET price_cents = 0",
        "DELETE FROM orders",
        "DROP TABLE orders",
        "CREATE TABLE extra (x)",
        "PRAGMA table_info(orders)",
    ],
)
def test_non_select_statements_are_refused(sql, sample_db):
    before = file_hash(sample_db)
    with pytest.raises(ToolError, match="only SELECT"):
        query(sql)
    assert file_hash(sample_db) == before


def test_attach_cannot_create_another_file(tmp_path):
    # This is the hole that read only mode alone leaves open.
    other = tmp_path / "other.db"
    with pytest.raises(ToolError, match="only SELECT"):
        query(f"ATTACH '{other}' AS other")
    assert not other.exists()


def test_vacuum_into_cannot_write_a_copy(tmp_path):
    copy = tmp_path / "copy.db"
    with pytest.raises(ToolError, match="only SELECT"):
        query(f"VACUUM INTO '{copy}'")
    assert not copy.exists()


def test_bytes_come_back_as_hex_text():
    result = query("SELECT X'00FF10' AS raw")
    assert result["rows"] == [["00ff10"]]


@pytest.mark.anyio
async def test_mcp_client_can_receive_bytes_result():
    # Raw bytes can't go into JSON, so before the fix this crashed the tool.
    async with Client(mcp) as client:
        result = await client.call_tool("query", {"sql": "SELECT randomblob(4)"})
    assert not result.is_error


def test_two_statements_are_refused():
    with pytest.raises(ToolError):
        query("SELECT 1; DELETE FROM orders")
    result = query("SELECT COUNT(*) FROM orders")
    assert result["rows"] == [[40]]


def test_runaway_query_hits_time_limit(monkeypatch):
    monkeypatch.setattr(sql_server, "TIME_LIMIT_SECONDS", 0.2)
    with pytest.raises(ToolError, match="took longer"):
        query("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT COUNT(*) FROM n")


def test_syntax_error_gives_clear_error():
    with pytest.raises(ToolError, match="query failed"):
        query("SELEKT * FROM orders")


def test_unknown_table_gives_clear_error():
    with pytest.raises(ToolError, match="no such table"):
        query("SELECT * FROM invoices")


def test_empty_sql_is_refused():
    with pytest.raises(ToolError):
        query("  ")


def test_missing_database_gives_clear_error(monkeypatch, tmp_path):
    monkeypatch.setattr(sql_server, "DB_PATH", tmp_path / "missing.db")
    with pytest.raises(ToolError, match="seed_db.py"):
        query("SELECT 1")


@pytest.mark.anyio
async def test_mcp_client_sees_both_tools():
    async with Client(mcp) as client:
        result = await client.list_tools()
    names = sorted(tool.name for tool in result.tools)
    assert names == ["list_tables", "query"]
