"""Load and check policy.yaml: which agents exist and what each may do."""

import hashlib
import hmac
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

AGENT_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
KEY_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class PolicyError(Exception):
    pass


@dataclass(frozen=True)
class AgentPolicy:
    name: str
    key_sha256: str
    tool_patterns: tuple[str, ...]
    calls_per_minute: int

    def may_use(self, tool_name: str) -> bool:
        # fnmatchcase, not fnmatch: fnmatch ignores case on some systems, and
        # "NOTES_search" must not match "notes_*".
        for pattern in self.tool_patterns:
            if fnmatchcase(tool_name, pattern):
                return True
        return False


@dataclass(frozen=True)
class Policy:
    agents: tuple[AgentPolicy, ...]

    def find_agent(self, key: str) -> AgentPolicy | None:
        """Return the agent this key belongs to, or None.

        Only hashes are stored, so the key is hashed and compared to each
        agent's hash. compare_digest takes the same time whether the first
        characters match or not, so timing doesn't reveal how close a guess was.
        """
        key_hash = hash_key(key)
        found = None
        for agent in self.agents:
            if hmac.compare_digest(key_hash, agent.key_sha256):
                found = agent
        return found


def hash_key(key: str) -> str:
    # A plain SHA-256 is enough because keys are long random strings, not
    # passwords people choose. Slow password hashes exist to stop guessing of
    # short, human passwords, which can't happen with a 256-bit random key.
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def parse_policy(data: object) -> Policy:
    if not isinstance(data, dict):
        raise PolicyError("the policy must be a mapping with an 'agents' list")

    raw_agents = data.get("agents")
    if not isinstance(raw_agents, list) or len(raw_agents) == 0:
        raise PolicyError("'agents' must be a non-empty list")

    agents = []
    seen_names = set()
    seen_hashes = set()
    for index, entry in enumerate(raw_agents):
        if not isinstance(entry, dict):
            raise PolicyError(f"agents[{index}] must be a mapping")

        name = entry.get("name")
        if not isinstance(name, str) or not AGENT_NAME_PATTERN.match(name):
            raise PolicyError(
                f"agents[{index}].name must start with a lowercase letter and use only "
                f"lowercase letters, digits and hyphens, got {name!r}"
            )
        if name in seen_names:
            raise PolicyError(f"agent name {name!r} is used more than once")

        key_sha256 = entry.get("key_sha256")
        if not isinstance(key_sha256, str) or not KEY_HASH_PATTERN.match(key_sha256):
            raise PolicyError(
                f"agents[{index}].key_sha256 must be 64 lowercase hex characters "
                f"(run gateway/make_key.py to make one)"
            )
        if key_sha256 in seen_hashes:
            # Two agents sharing a key would make it impossible to tell them apart.
            raise PolicyError(f"agents[{index}] uses the same key as another agent")

        raw_tools = entry.get("tools")
        if not isinstance(raw_tools, list) or len(raw_tools) == 0:
            raise PolicyError(f"agents[{index}].tools must be a non-empty list of tool names or patterns")
        tool_patterns = []
        for tool_index, pattern in enumerate(raw_tools):
            if not isinstance(pattern, str) or pattern.strip() == "":
                raise PolicyError(f"agents[{index}].tools[{tool_index}] must be a non-empty string")
            tool_patterns.append(pattern)

        calls_per_minute = entry.get("calls_per_minute")
        # bool is a subclass of int in Python, so rule it out on its own.
        if isinstance(calls_per_minute, bool) or not isinstance(calls_per_minute, int) or calls_per_minute <= 0:
            raise PolicyError(f"agents[{index}].calls_per_minute must be a positive whole number, got {calls_per_minute!r}")

        seen_names.add(name)
        seen_hashes.add(key_sha256)
        agents.append(
            AgentPolicy(
                name=name,
                key_sha256=key_sha256,
                tool_patterns=tuple(tool_patterns),
                calls_per_minute=calls_per_minute,
            )
        )

    return Policy(agents=tuple(agents))


def load_policy(path: Path) -> Policy:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise PolicyError(f"policy file not found: {path}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise PolicyError(f"{path} is not valid YAML: {error}") from error
    return parse_policy(data)
