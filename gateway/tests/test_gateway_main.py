import os
import subprocess
import sys
from pathlib import Path

from conftest import postgres_conninfo

GATEWAY_SCRIPT = Path(__file__).parents[1] / "gateway_server.py"
COMMON_FOLDER = Path(__file__).parents[2] / "common"


def run_gateway(env):
    full_env = {"PATH": "", "PYTHONPATH": str(COMMON_FOLDER)}
    full_env.update(env)
    return subprocess.run(
        [sys.executable, str(GATEWAY_SCRIPT)],
        env=full_env,
        capture_output=True,
        text=True,
        timeout=30,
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


def test_bad_policy_exits_with_one_clear_line(tmp_path):
    bad_policy = tmp_path / "policy.yaml"
    bad_policy.write_text("agents: []\n", encoding="utf-8")
    result = run_gateway({"TOOLGATE_POLICY": str(bad_policy)})
    assert_one_clear_line(result, "policy error")


def test_missing_audit_database_setting_exits_with_one_clear_line():
    result = run_gateway({})
    assert_one_clear_line(result, "set TOOLGATE_AUDIT_DATABASE_URL")


def test_unreachable_audit_database_exits_with_one_clear_line():
    result = run_gateway({"TOOLGATE_AUDIT_DATABASE_URL": "postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate"})
    assert_one_clear_line(result, "audit log error: cannot use the audit database")


def test_wrong_password_exits_without_showing_it(audit_database):
    url = postgres_conninfo("toolgate_gateway", "not-the-password-123", audit_database)
    result = run_gateway({"TOOLGATE_AUDIT_DATABASE_URL": url})
    assert_one_clear_line(result, "password authentication failed")
    assert "not-the-password-123" not in result.stderr


def test_user_that_cant_write_the_audit_log_exits_with_one_clear_line(audit_database):
    # sql_reader exists but has no rights on audit_log or even to connect.
    url = postgres_conninfo("sql_reader", os.environ["SQL_READER_DB_PASSWORD"], audit_database)
    result = run_gateway({"TOOLGATE_AUDIT_DATABASE_URL": url})
    assert_one_clear_line(result, "audit log error")
