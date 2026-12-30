import os
import socket
import subprocess
import sys
from pathlib import Path

import psycopg

from conftest import AUDIT_MIGRATIONS_FOLDER, postgres_conninfo, test_redis_url

GATEWAY_SCRIPT = Path(__file__).parents[1] / "gateway_server.py"
COMMON_FOLDER = Path(__file__).parents[2] / "common"


def run_gateway(env, redis_url=None):
    # A working Redis unless a test says otherwise, so each test reaches the
    # step it is about.
    if redis_url is None:
        redis_url = test_redis_url()
    full_env = {"PATH": "", "PYTHONPATH": str(COMMON_FOLDER), "TOOLGATE_REDIS_URL": redis_url}
    full_env.update(env)
    return subprocess.run(
        [sys.executable, str(GATEWAY_SCRIPT)],
        env=full_env,
        capture_output=True,
        text=True,
        timeout=30,
        # The tests check the exit code themselves.
        check=False,
    )


def assert_one_clear_line(result, expected):
    assert result.returncode != 0
    assert expected in result.stderr
    assert "Traceback" not in result.stderr


def test_bad_config_exits_with_one_clear_line(tmp_path):
    bad_config = tmp_path / "toolgate.yaml"
    bad_config.write_text("servers: []\n", encoding="utf-8")
    result = run_gateway({"TOOLGATE_CONFIG": str(bad_config)})
    assert_one_clear_line(result, "config error")


def test_missing_audit_database_setting_exits_with_one_clear_line():
    result = run_gateway({})
    assert_one_clear_line(result, "database error: set TOOLGATE_DATABASE_URL")


def test_unreachable_audit_database_exits_with_one_clear_line():
    result = run_gateway({"TOOLGATE_DATABASE_URL": "postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate"})
    assert_one_clear_line(result, "audit log error: cannot use the audit database")


def test_wrong_password_exits_without_showing_it(toolgate_database):
    url = postgres_conninfo("toolgate_gateway", "not-the-password-123", toolgate_database)
    result = run_gateway({"TOOLGATE_DATABASE_URL": url})
    assert_one_clear_line(result, "password authentication failed")
    assert "not-the-password-123" not in result.stderr


def test_user_that_cant_write_the_audit_log_exits_with_one_clear_line(toolgate_database):
    # sql_reader exists but has no rights on audit_log or even to connect.
    url = postgres_conninfo("sql_reader", os.environ["SQL_READER_DB_PASSWORD"], toolgate_database)
    result = run_gateway({"TOOLGATE_DATABASE_URL": url})
    assert_one_clear_line(result, "audit log error")


def test_bad_refresh_setting_exits_with_one_clear_line(audit_database_url, admin_tables):
    for value in ["soon", "0", "0.5", "301", "nan", "inf", "-10"]:
        result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url, "TOOLGATE_RULES_REFRESH_SECONDS": value})
        assert_one_clear_line(result, "rules error: TOOLGATE_RULES_REFRESH_SECONDS must be")


def make_audit_table(name):
    audit_conninfo = postgres_conninfo("toolgate_audit", os.environ["AUDIT_DB_PASSWORD"], name)
    with psycopg.connect(audit_conninfo, autocommit=True) as audit:
        audit.execute("SET search_path TO audit")
        for migration in sorted(AUDIT_MIGRATIONS_FOLDER.glob("V*.sql")):
            audit.execute(migration.read_text(encoding="utf-8"))


def test_missing_audit_table_exits_with_one_clear_line(make_test_database):
    # A toolgate database where audit-service has never run, so Flyway never
    # made the audit table.
    name = make_test_database("toolgate.sql")
    url = postgres_conninfo("toolgate_gateway", os.environ["GATEWAY_DB_PASSWORD"], name)
    result = run_gateway({"TOOLGATE_DATABASE_URL": url})
    assert_one_clear_line(result, "audit log error: audit.audit_log is missing")


def test_missing_admin_tables_exit_with_one_clear_line(make_test_database):
    # A toolgate database where admin-api has never run, so Flyway never made the tables.
    name = make_test_database("toolgate.sql")
    make_audit_table(name)
    url = postgres_conninfo("toolgate_gateway", os.environ["GATEWAY_DB_PASSWORD"], name)
    result = run_gateway({"TOOLGATE_DATABASE_URL": url})
    assert_one_clear_line(result, "rules error: cannot read the agent rules")


def test_bad_metrics_port_exits_with_one_clear_line(audit_database_url, admin_tables):
    for value in ["nine", "0", "70000"]:
        result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url, "METRICS_PORT": value})
        assert_one_clear_line(result, "metrics error: METRICS_PORT must be")


def test_metrics_port_equal_to_the_mcp_port_exits_with_one_clear_line(audit_database_url, admin_tables):
    # Both servers would try to listen on one port; the one that came second
    # would fail with an "address in use" traceback.
    result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url, "PORT": "8123", "METRICS_PORT": "8123"})
    assert_one_clear_line(result, "metrics error: METRICS_PORT must differ from PORT")


def test_metrics_port_already_taken_exits_with_one_clear_line(audit_database_url, admin_tables):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url, "METRICS_PORT": str(port)})
    assert_one_clear_line(result, f"metrics error: cannot listen on port {port}")


def test_missing_redis_setting_exits_with_one_clear_line(audit_database_url):
    result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url}, redis_url="")
    assert_one_clear_line(result, "redis error: set TOOLGATE_REDIS_URL")


def test_unreachable_redis_exits_with_one_clear_line(audit_database_url):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url}, redis_url=f"redis://127.0.0.1:{free}/0")
    assert_one_clear_line(result, "redis error: cannot reach Redis")


def test_wrong_redis_password_exits_without_showing_it(audit_database_url):
    wrong = test_redis_url().replace("redis://:", "redis://:not-the-redis-password-", 1)
    result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url}, redis_url=wrong)
    assert_one_clear_line(result, "redis error: cannot reach Redis")
    assert "not-the-redis-password-" not in result.stderr


def test_redis_password_that_breaks_the_address_exits_without_showing_it(audit_database_url):
    # "/", "#" and "?" end the address's password part early, so the rest of
    # the password is read as a port number. Found in the Step 11 bug hunt:
    # the gateway crashed with a traceback that showed part of the password.
    for marker in ("/", "#", "?"):
        broken = f"redis://:first-part{marker}second-part@127.0.0.1:6379/0"
        result = run_gateway({"TOOLGATE_DATABASE_URL": audit_database_url}, redis_url=broken)
        assert_one_clear_line(result, "redis error: TOOLGATE_REDIS_URL is not a valid Redis address")
        assert "first-part" not in result.stderr
        assert "second-part" not in result.stderr
