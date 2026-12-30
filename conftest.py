"""Test setup shared by every test folder: settings from .env, and Postgres
databases built from the same SQL files that the real database uses.

The tests need Postgres and Redis running: docker compose up -d --wait postgres redis
"""

import os
import secrets
from pathlib import Path

import psycopg
import pytest
import redis
from psycopg.conninfo import make_conninfo

REPO_ROOT = Path(__file__).parent
DB_FOLDER = REPO_ROOT / "db"
MIGRATIONS_FOLDER = REPO_ROOT / "services" / "admin-api" / "src" / "main" / "resources" / "db" / "migration"
AUDIT_MIGRATIONS_FOLDER = REPO_ROOT / "services" / "audit-service" / "src" / "main" / "resources" / "db" / "migration"
ROLES = ["toolgate_gateway", "sql_reader", "toolgate_admin", "toolgate_audit"]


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
        pytest.fail(f"cannot reach Postgres for the tests: {error}\nStart it with: docker compose up -d --wait postgres redis")
    if len(found) != len(ROLES):
        pytest.fail(
            "Postgres is missing some toolgate roles, so its volume was made by an older db/init.sh. "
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
def toolgate_database(make_test_database) -> str:
    """A copy of the toolgate database: the audit log and the admin tables.

    The tables come from the same Flyway files admin-api and audit-service
    run, applied as the role each service logs in as. That way the gateway's
    rights come from the same grants as in production.
    """
    name = make_test_database("toolgate.sql")
    admin_conninfo = postgres_conninfo("toolgate_admin", required_env("ADMIN_DB_PASSWORD"), name)
    with psycopg.connect(admin_conninfo, autocommit=True) as admin:
        admin.execute("SET search_path TO admin")
        for migration in sorted(MIGRATIONS_FOLDER.glob("V*.sql")):
            admin.execute(migration.read_text(encoding="utf-8"))
    audit_conninfo = postgres_conninfo("toolgate_audit", required_env("AUDIT_DB_PASSWORD"), name)
    with psycopg.connect(audit_conninfo, autocommit=True) as audit:
        audit.execute("SET search_path TO audit")
        for migration in sorted(AUDIT_MIGRATIONS_FOLDER.glob("V*.sql")):
            audit.execute(migration.read_text(encoding="utf-8"))
    return name


@pytest.fixture
def audit_database_url(toolgate_database, postgres_admin) -> str:
    """An empty audit.audit_log table for each test, reached as toolgate_gateway."""
    owner_conninfo = postgres_conninfo("postgres", required_env("POSTGRES_PASSWORD"), toolgate_database)
    with psycopg.connect(owner_conninfo, autocommit=True) as owner:
        owner.execute("TRUNCATE audit.audit_log RESTART IDENTITY")
    return postgres_conninfo("toolgate_gateway", required_env("GATEWAY_DB_PASSWORD"), toolgate_database)


@pytest.fixture
def admin_tables(toolgate_database) -> str:
    """Empty admin tables for each test. Returns a conninfo for toolgate_admin,
    which tests use to add agents the way admin-api would."""
    admin_conninfo = postgres_conninfo("toolgate_admin", required_env("ADMIN_DB_PASSWORD"), toolgate_database)
    with psycopg.connect(admin_conninfo, autocommit=True) as admin:
        admin.execute("TRUNCATE admin.agent_tools, admin.agent_keys, admin.agents, admin.admin_log RESTART IDENTITY")
    return admin_conninfo


# The tests use their own Redis database number, so emptying it before each
# test can't touch the counts of a gateway running in Compose (database 0).
TEST_REDIS_DATABASE = 15


def test_redis_url() -> str:
    password = required_env("REDIS_PASSWORD")
    host = os.environ.get("REDIS_HOST", "127.0.0.1")
    port = os.environ.get("REDIS_HOST_PORT", "6379")
    return f"redis://:{password}@{host}:{port}/{TEST_REDIS_DATABASE}"


# Not a test, despite its name.
test_redis_url.__test__ = False


@pytest.fixture
def redis_url() -> str:
    """An empty Redis database for each test. Fails with a clear message if Redis is down."""
    url = test_redis_url()
    client = redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)
    try:
        client.flushdb()
    except redis.RedisError as error:
        pytest.fail(f"cannot reach Redis for the tests: {error}\nStart it with: docker compose up -d --wait postgres redis")
    finally:
        client.close()
    return url
