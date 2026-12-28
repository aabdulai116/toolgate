"""Reading the agent keys for scripts/traffic.py."""

import pytest
from traffic import read_keys


def test_keys_come_from_the_environment_first(tmp_path):
    environ = {"TOOLGATE_READER_KEY": "tg_r", "TOOLGATE_ANALYST_KEY": "tg_a"}
    keys = read_keys(tmp_path / "missing.env", environ)
    assert keys == {"TOOLGATE_READER_KEY": "tg_r", "TOOLGATE_ANALYST_KEY": "tg_a"}


def test_keys_come_from_the_file_otherwise(tmp_path):
    path = tmp_path / "cluster-keys.env"
    path.write_text("TOOLGATE_READER_KEY=tg_r=with=equals\n\nTOOLGATE_ANALYST_KEY=tg_a\nOTHER=x\n", encoding="utf-8")
    keys = read_keys(path, {})
    assert keys == {"TOOLGATE_READER_KEY": "tg_r=with=equals", "TOOLGATE_ANALYST_KEY": "tg_a"}


def test_missing_file_says_what_to_run(tmp_path):
    with pytest.raises(SystemExit, match="run k8s/check.sh first"):
        read_keys(tmp_path / "missing.env", {})


def test_file_without_one_key_names_it(tmp_path):
    path = tmp_path / "cluster-keys.env"
    path.write_text("TOOLGATE_READER_KEY=tg_r\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="TOOLGATE_ANALYST_KEY"):
        read_keys(path, {})
