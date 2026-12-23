"""Test setup shared by every test folder: settings from .env, and Postgres
databases built from the same SQL files that the real database uses.

The tests need Postgres running: docker compose up -d --wait postgres
"""

import os
import secrets
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

REPO_ROOT = Path(__file__).parent
DB_FOLDER = REPO_ROOT / "db"
ROLES = ["toolgate_gateway", "sql_reader"]


def load_dotenv() -> None:
    path = REPO_ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        # A variable already set in the shell wins over the file.
        os.environ.setdefault(name.strip(), value.strip())


load_dotenv()


def postgres_conninfo(user: str, password: str, dbname: str) -> str:
    return make_conninfo(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=os.environ.get("POSTGRES_HOST_PORT", "5432"),
        user=user,
        password=password,
        dbname=dbname,
        connect_timeout=3,
    )


def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(f"{name} is not set. Copy .env.example to .env and fill it in (see README).")
    return value


@pytest.fixture(scope="session")
def postgres_admin() -> str:
    """Superuser connection details. Fails with a clear message if Postgres is down."""
    conninfo = postgres_conninfo("postgres", required_env("POSTGRES_PASSWORD"), "postgres")
    try:
        with psycopg.connect(conninfo) as connection:
            found = connection.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", (ROLES,)).fetchall()
    except psycopg.OperationalError as error:
        pytest.fail(f"cannot reach Postgres for the tests: {error}\nStart it with: docker compose up -d --wait postgres")
    if len(found) != len(ROLES):
        pytest.fail(
            "Postgres is missing the toolgate roles, so its volume was made before db/init.sh existed. "
            "Reset it with: docker compose down -v && docker compose up -d --wait postgres"
        )
    return conninfo


@pytest.fixture(scope="session")
def make_test_database(postgres_admin):
    """Returns a function that makes a new database from one of the db/*.sql
    files and gives back its name. Every database it made is dropped at the end."""
    made = []

    def make(sql_file_name: str) -> str:
        name = "test_" + secrets.token_hex(6)
        with psycopg.connect(postgres_admin, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        made.append(name)
        sql_text = (DB_FOLDER / sql_file_name).read_text()
        owner_conninfo = postgres_conninfo("postgres", required_env("POSTGRES_PASSWORD"), name)
        with psycopg.connect(owner_conninfo, autocommit=True) as owner:
            owner.execute(sql_text)
        return name

    yield make

    with psycopg.connect(postgres_admin, autocommit=True) as admin:
        for name in made:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def shop_database_url(make_test_database) -> str:
    """A copy of the sample shop database, reached as sql_reader. Tests only read it."""
    name = make_test_database("shop.sql")
    return postgres_conninfo("sql_reader", required_env("SQL_READER_DB_PASSWORD"), name)


@pytest.fixture
def sql_server_on_test_shop(shop_database_url, monkeypatch):
    """Points the in-memory sql-server at the test copy of the shop database."""
    import sql_server

    monkeypatch.setattr(sql_server, "DATABASE_URL", shop_database_url)


@pytest.fixture(scope="session")
def audit_database(make_test_database) -> str:
    return make_test_database("toolgate.sql")


@pytest.fixture
def audit_database_url(audit_database, postgres_admin) -> str:
    """An empty audit_log table for each test, reached as toolgate_gateway."""
    owner_conninfo = postgres_conninfo("postgres", required_env("POSTGRES_PASSWORD"), audit_database)
    with psycopg.connect(owner_conninfo, autocommit=True) as owner:
        owner.execute("TRUNCATE audit_log RESTART IDENTITY")
    return postgres_conninfo("toolgate_gateway", required_env("GATEWAY_DB_PASSWORD"), audit_database)
