import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from seed_agents import (
    DEFAULT_POLICY_PATH,
    AdminClient,
    SeedError,
    env_name,
    load_starting_agents,
    parse_starting_agents,
    seed,
)

SEED_SCRIPT = Path(__file__).parents[1] / "seed_agents.py"
TOKEN = "test-admin-token-0123456789abcdef"


def agent(**overrides):
    entry = {"name": "reader", "tools": ["notes_*"], "calls_per_minute": 30}
    entry.update(overrides)
    return entry


# Reading policy.yaml


def test_parses_good_starting_agents():
    agents = parse_starting_agents({"agents": [agent(), agent(name="analyst", tools=["*"], calls_per_minute=60)]})
    assert len(agents) == 2
    assert agents[0].name == "reader"
    assert agents[0].tools == ("notes_*",)
    assert agents[1].calls_per_minute == 60


def test_repo_policy_file_loads():
    names = []
    for starting_agent in load_starting_agents(DEFAULT_POLICY_PATH):
        names.append(starting_agent.name)
    assert names == ["reader", "analyst"]


@pytest.mark.parametrize(
    "data, message",
    [
        (None, "mapping"),
        ([], "mapping"),
        ({}, "non-empty list"),
        ({"agents": []}, "non-empty list"),
        ({"agents": ["reader"]}, "must be a mapping"),
        ({"agents": [agent(name="Reader")]}, "lowercase"),
        ({"agents": [agent(name="read_er")]}, "lowercase"),
        ({"agents": [agent(name="a" * 65)]}, "at most 64"),
        ({"agents": [agent(name=None)]}, "lowercase"),
        ({"agents": [agent(), agent()]}, "more than once"),
        ({"agents": [agent(key_sha256="a" * 64)]}, "no longer holds"),
        ({"agents": [agent(tools=[])]}, "non-empty list of tool"),
        ({"agents": [agent(tools="notes_*")]}, "non-empty list of tool"),
        ({"agents": [agent(tools=[""])]}, "tools\\[0\\] must be"),
        ({"agents": [agent(tools=[5])]}, "tools\\[0\\] must be"),
        ({"agents": [agent(tools=["notes search"])]}, "tools\\[0\\] must be"),
        ({"agents": [agent(calls_per_minute=0)]}, "whole number from 1"),
        ({"agents": [agent(calls_per_minute=100001)]}, "whole number from 1"),
        ({"agents": [agent(calls_per_minute=1.5)]}, "whole number from 1"),
        ({"agents": [agent(calls_per_minute=True)]}, "whole number from 1"),
        ({"agents": [agent(calls_per_minute="30")]}, "whole number from 1"),
        ({"agents": [agent(calls_per_minute=None)]}, "whole number from 1"),
    ],
)
def test_bad_starting_agents_are_refused_with_a_clear_message(data, message):
    with pytest.raises(SeedError, match=message):
        parse_starting_agents(data)


def test_missing_file(tmp_path):
    with pytest.raises(SeedError, match="not found"):
        load_starting_agents(tmp_path / "nope.yaml")


def test_invalid_yaml(tmp_path):
    path = tmp_path / "policy.yaml"
    path.write_text("agents: [unclosed", encoding="utf-8")
    with pytest.raises(SeedError, match="not valid YAML"):
        load_starting_agents(path)


def test_env_names():
    assert env_name("reader") == "TOOLGATE_READER_KEY"
    assert env_name("data-bot") == "TOOLGATE_DATA_BOT_KEY"


# Talking to admin-api, through a small fake of it over real HTTP


class FakeAdminApi:
    """Just enough of admin-api, in memory, to test the script's requests."""

    def __init__(self):
        self.agents = {}
        self.next_key_id = 1
        self.requests = []

    def handle(self, method, path, token, body):
        self.requests.append((method, path, body))
        if token != TOKEN:
            return 401, {"error": "missing or wrong admin token"}
        parts = path.strip("/").split("/")
        if method == "GET" and path == "/agents":
            return 200, list(self.agents.values())
        if method == "POST" and path == "/agents":
            if body["name"] in self.agents:
                return 409, {"error": "agent already exists"}
            view = {"name": body["name"], "calls_per_minute": body["calls_per_minute"], "tools": [], "keys": []}
            self.agents[body["name"]] = view
            return 201, view
        if len(parts) == 3 and parts[0] == "agents":
            view = self.agents.get(parts[1])
            if view is None:
                return 404, {"error": f"agent '{parts[1]}' not found"}
            if method == "PUT" and parts[2] == "tools":
                view["tools"] = sorted(set(body["tools"]))
                return 200, view
            if method == "PUT" and parts[2] == "rate-limit":
                view["calls_per_minute"] = body["calls_per_minute"]
                return 200, view
            if method == "POST" and parts[2] == "keys":
                key_id = self.next_key_id
                self.next_key_id += 1
                view["keys"].append({"id": key_id, "active": True})
                return 201, {"id": key_id, "agent": parts[1], "key": f"tg_fake_key_{key_id}"}
        return 404, {"error": "no such address"}


@pytest.fixture
def fake_api():
    api = FakeAdminApi()

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = None
            if length > 0:
                body = json.loads(self.rfile.read(length))
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            status, answer = api.handle(self.command, self.path, token, body)
            data = json.dumps(answer).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = answer
        do_POST = answer
        do_PUT = answer

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    api.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield api
    server.shutdown()
    server.server_close()


def test_seed_creates_agents_and_makes_one_key_each(fake_api):
    agents = load_starting_agents(DEFAULT_POLICY_PATH)
    new_keys = seed(AdminClient(fake_api.url, TOKEN), agents)

    assert new_keys == [("reader", "tg_fake_key_1"), ("analyst", "tg_fake_key_2")]
    assert fake_api.agents["reader"]["tools"] == ["notes_*"]
    assert fake_api.agents["analyst"]["tools"] == ["notes_*", "sql_*", "tickets_*"]
    assert fake_api.agents["analyst"]["calls_per_minute"] == 60


def test_running_seed_again_applies_changes_but_makes_no_new_keys(fake_api, tmp_path):
    client = AdminClient(fake_api.url, TOKEN)
    seed(client, load_starting_agents(DEFAULT_POLICY_PATH))

    changed = tmp_path / "policy.yaml"
    changed.write_text(
        "agents:\n  - name: reader\n    tools: ['notes_search']\n    calls_per_minute: 5\n", encoding="utf-8"
    )
    new_keys = seed(client, load_starting_agents(changed))

    assert new_keys == []
    assert fake_api.agents["reader"]["tools"] == ["notes_search"]
    assert fake_api.agents["reader"]["calls_per_minute"] == 5
    assert len(fake_api.agents["reader"]["keys"]) == 1


def test_a_wrong_token_stops_with_the_reason(fake_api):
    with pytest.raises(SeedError, match="GET /agents gave 401: missing or wrong admin token"):
        seed(AdminClient(fake_api.url, "wrong"), load_starting_agents(DEFAULT_POLICY_PATH))


def test_admin_api_not_running_gives_a_clear_error():
    with pytest.raises(SeedError, match="cannot reach admin-api at http://127.0.0.1:1"):
        seed(AdminClient("http://127.0.0.1:1", TOKEN), load_starting_agents(DEFAULT_POLICY_PATH))


def run_script(env, args=()):
    return subprocess.run(
        [sys.executable, str(SEED_SCRIPT), *args],
        env={"PATH": "", **env},
        capture_output=True,
        text=True,
        timeout=30,
        # The tests check the exit code themselves.
        check=False,
    )


def test_script_prints_only_keys_on_stdout(fake_api):
    result = run_script({"ADMIN_TOKEN": TOKEN, "ADMIN_URL": fake_api.url})
    assert result.returncode == 0, result.stderr
    assert result.stdout == "TOOLGATE_READER_KEY=tg_fake_key_1\nTOOLGATE_ANALYST_KEY=tg_fake_key_2\n"
    assert "shown only this once" in result.stderr


def test_script_without_a_token_exits_with_one_clear_line():
    result = run_script({})
    assert result.returncode != 0
    assert "seed error: set ADMIN_TOKEN" in result.stderr
    assert "Traceback" not in result.stderr


def test_script_with_a_bad_file_exits_with_one_clear_line(tmp_path):
    bad = tmp_path / "policy.yaml"
    bad.write_text("agents: []\n", encoding="utf-8")
    result = run_script({"ADMIN_TOKEN": TOKEN, "ADMIN_URL": "http://127.0.0.1:1"}, [str(bad)])
    assert result.returncode != 0
    assert "seed error: 'agents' must be a non-empty list" in result.stderr
    assert "Traceback" not in result.stderr
