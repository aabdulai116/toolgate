"""Load the starting agents from policy.yaml into admin-api.

For each agent in policy.yaml it creates the agent if it doesn't exist yet,
sets its tools and rate limit, and, if the agent has no key turned on, makes
one and prints it. Run it again after editing policy.yaml to apply the
changes; it never makes a second key for an agent that already has one.

It only talks to admin-api over HTTP, the same way curl would.

Needs ADMIN_TOKEN, and ADMIN_URL if admin-api isn't at http://127.0.0.1:8090.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).parent.parent
DEFAULT_POLICY_PATH = REPO_ROOT / "policy.yaml"
DEFAULT_ADMIN_URL = "http://127.0.0.1:8090"
REQUEST_TIMEOUT_SECONDS = 10

# The same rules admin-api checks, so a mistake is caught before anything changes.
AGENT_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
TOOL_PATTERN = re.compile(r"^[A-Za-z0-9_.*?-]{1,100}$")
MAX_CALLS_PER_MINUTE = 100_000


class SeedError(Exception):
    pass


@dataclass(frozen=True)
class StartingAgent:
    name: str
    tools: tuple[str, ...]
    calls_per_minute: int


def parse_starting_agents(data: object) -> list[StartingAgent]:
    if not isinstance(data, dict):
        raise SeedError("policy.yaml must be a mapping with an 'agents' list")

    raw_agents = data.get("agents")
    if not isinstance(raw_agents, list) or len(raw_agents) == 0:
        raise SeedError("'agents' must be a non-empty list")

    agents = []
    seen_names = set()
    for index, entry in enumerate(raw_agents):
        if not isinstance(entry, dict):
            raise SeedError(f"agents[{index}] must be a mapping")

        if "key_sha256" in entry:
            # Files from before Step 6 have these. Keys now come from admin-api.
            raise SeedError(
                f"agents[{index}] has key_sha256, which policy.yaml no longer holds: "
                "remove it, and this script makes a key through admin-api"
            )

        name = entry.get("name")
        if not isinstance(name, str) or not AGENT_NAME_PATTERN.match(name):
            raise SeedError(
                f"agents[{index}].name must start with a lowercase letter, use only lowercase letters, "
                f"digits and hyphens, and be at most 64 characters, got {name!r}"
            )
        if name in seen_names:
            raise SeedError(f"agent name {name!r} is used more than once")

        raw_tools = entry.get("tools")
        if not isinstance(raw_tools, list) or len(raw_tools) == 0:
            raise SeedError(f"agents[{index}].tools must be a non-empty list of tool names or patterns")
        tools = []
        for tool_index, pattern in enumerate(raw_tools):
            if not isinstance(pattern, str) or not TOOL_PATTERN.match(pattern):
                raise SeedError(
                    f"agents[{index}].tools[{tool_index}] must be 1 to 100 letters, digits, "
                    f"'_', '.', '-', '*' or '?', got {pattern!r}"
                )
            tools.append(pattern)

        calls_per_minute = entry.get("calls_per_minute")
        # bool is a subclass of int in Python, so rule it out on its own.
        is_whole_number = isinstance(calls_per_minute, int) and not isinstance(calls_per_minute, bool)
        if not is_whole_number or not (1 <= calls_per_minute <= MAX_CALLS_PER_MINUTE):
            raise SeedError(
                f"agents[{index}].calls_per_minute must be a whole number from 1 to {MAX_CALLS_PER_MINUTE}, "
                f"got {calls_per_minute!r}"
            )

        seen_names.add(name)
        agents.append(StartingAgent(name=name, tools=tuple(tools), calls_per_minute=calls_per_minute))
    return agents


def load_starting_agents(path: Path) -> list[StartingAgent]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SeedError(f"file not found: {path}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise SeedError(f"{path} is not valid YAML: {error}") from error
    return parse_starting_agents(data)


class AdminClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def request(self, method: str, path: str, body: object = None) -> tuple[int, object]:
        """Send one request and return the status code and the JSON answer."""
        data = None
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            # 4xx and 5xx answers still carry a JSON body with the reason.
            raw = error.read()
            try:
                answer = json.loads(raw)
            except ValueError:
                answer = {"error": raw.decode("utf-8", "replace")[:200]}
            return error.code, answer
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise SeedError(f"cannot reach admin-api at {self.base_url}: {error}") from error

    def expect(self, expected_status: int, method: str, path: str, body: object = None) -> object:
        status, answer = self.request(method, path, body)
        if status != expected_status:
            reason = answer
            if isinstance(answer, dict) and "error" in answer:
                reason = answer["error"]
            raise SeedError(f"{method} {path} gave {status}: {reason}")
        return answer


def env_name(agent_name: str) -> str:
    # reader -> TOOLGATE_READER_KEY, data-bot -> TOOLGATE_DATA_BOT_KEY
    return "TOOLGATE_" + agent_name.upper().replace("-", "_") + "_KEY"


def seed(client: AdminClient, agents: list[StartingAgent]) -> list[tuple[str, str]]:
    """Apply the starting agents. Returns (agent name, new key) for each key made."""
    existing = {}
    for agent_view in client.expect(200, "GET", "/agents"):
        existing[agent_view["name"]] = agent_view

    new_keys = []
    for agent in agents:
        if agent.name not in existing:
            client.expect(201, "POST", "/agents", {"name": agent.name, "calls_per_minute": agent.calls_per_minute})
            print(f"created agent {agent.name}", file=sys.stderr)
        client.expect(200, "PUT", f"/agents/{agent.name}/tools", {"tools": list(agent.tools)})
        client.expect(200, "PUT", f"/agents/{agent.name}/rate-limit", {"calls_per_minute": agent.calls_per_minute})

        has_active_key = False
        for key_view in existing.get(agent.name, {}).get("keys", []):
            if key_view["active"]:
                has_active_key = True
        if not has_active_key:
            answer = client.expect(201, "POST", f"/agents/{agent.name}/keys")
            new_keys.append((agent.name, answer["key"]))
    return new_keys


def main() -> None:
    token = os.environ.get("ADMIN_TOKEN", "")
    if token == "":
        raise SystemExit("seed error: set ADMIN_TOKEN (see .env.example)")
    base_url = os.environ.get("ADMIN_URL", DEFAULT_ADMIN_URL)
    path = DEFAULT_POLICY_PATH
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    try:
        agents = load_starting_agents(path)
        new_keys = seed(AdminClient(base_url, token), agents)
    except SeedError as error:
        raise SystemExit(f"seed error: {error}") from None

    print(f"{len(agents)} agents set from {path}", file=sys.stderr)
    if len(new_keys) == 0:
        print("no new keys: every agent already has a key turned on", file=sys.stderr)
        return
    # Keys go to stdout and everything else to stderr, so the key lines are
    # easy to copy, or to save to a file, on their own.
    print("new keys, shown only this once; put them in .env:", file=sys.stderr)
    for agent_name, key in new_keys:
        print(f"{env_name(agent_name)}={key}")


if __name__ == "__main__":
    main()
