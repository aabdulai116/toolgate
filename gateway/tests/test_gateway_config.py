from pathlib import Path

import pytest

from gateway_config import ConfigError, load_config, parse_config

REPO_ROOT = Path(__file__).parents[2]


def valid_data():
    return {
        "servers": [
            {"name": "notes", "url": "http://127.0.0.1:8001/mcp"},
            {"name": "sql", "url": "http://127.0.0.1:8002/mcp"},
        ]
    }


def test_repo_config_file_loads():
    config = load_config(REPO_ROOT / "toolgate.yaml")
    names = [server.name for server in config.servers]
    assert names == ["notes", "sql", "tickets"]
    assert config.list_timeout_seconds == 2
    assert config.call_timeout_seconds == 10


def test_timeouts_have_defaults():
    config = parse_config(valid_data())
    assert config.list_timeout_seconds == 2
    assert config.call_timeout_seconds == 10


@pytest.mark.parametrize("bad_name", ["", "Notes", "my_server", "1notes", "notes!", None])
def test_bad_server_names_are_refused(bad_name):
    data = valid_data()
    data["servers"][0]["name"] = bad_name
    with pytest.raises(ConfigError, match="name"):
        parse_config(data)


def test_duplicate_server_names_are_refused():
    data = valid_data()
    data["servers"][1]["name"] = "notes"
    with pytest.raises(ConfigError, match="more than once"):
        parse_config(data)


@pytest.mark.parametrize("bad_url", ["127.0.0.1:8001/mcp", "ftp://example.com", "", None])
def test_bad_urls_are_refused(bad_url):
    data = valid_data()
    data["servers"][0]["url"] = bad_url
    with pytest.raises(ConfigError, match="url"):
        parse_config(data)


@pytest.mark.parametrize("bad_value", [0, -1, "2", True])
def test_bad_timeouts_are_refused(bad_value):
    data = valid_data()
    data["list_timeout_seconds"] = bad_value
    with pytest.raises(ConfigError, match="list_timeout_seconds"):
        parse_config(data)


@pytest.mark.parametrize("bad_data", [None, [], {"servers": []}, {"servers": "notes"}, {"servers": ["notes"]}])
def test_bad_shapes_are_refused(bad_data):
    with pytest.raises(ConfigError):
        parse_config(bad_data)


def test_missing_file_gives_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "missing.yaml")


def test_invalid_yaml_gives_clear_error(tmp_path):
    path = tmp_path / "broken.yaml"
    path.write_text("servers: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_config(path)
