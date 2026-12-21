import subprocess
import sys
from pathlib import Path

GATEWAY_SCRIPT = Path(__file__).parents[1] / "gateway_server.py"


def test_bad_config_exits_with_one_clear_line(tmp_path):
    bad_config = tmp_path / "toolgate.yaml"
    bad_config.write_text("servers: []\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(GATEWAY_SCRIPT)],
        env={"TOOLGATE_CONFIG": str(bad_config), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "config error" in result.stderr
    assert "Traceback" not in result.stderr


def test_bad_policy_exits_with_one_clear_line(tmp_path):
    bad_policy = tmp_path / "policy.yaml"
    bad_policy.write_text("agents: []\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(GATEWAY_SCRIPT)],
        env={"TOOLGATE_POLICY": str(bad_policy), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "policy error" in result.stderr
    assert "Traceback" not in result.stderr


def test_unwritable_audit_log_exits_with_one_clear_line(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where a folder should be", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(GATEWAY_SCRIPT)],
        env={"TOOLGATE_AUDIT_DB": str(blocker / "audit.db"), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "audit log error" in result.stderr
    assert "Traceback" not in result.stderr
