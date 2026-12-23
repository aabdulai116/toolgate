"""The rules the gateway applies: which agents exist, their keys, and what each may do.

Since Step 6 the rules come from Postgres (see rules.py), where admin-api keeps them.
"""

import hashlib
import hmac
from dataclasses import dataclass
from fnmatch import fnmatchcase


@dataclass(frozen=True)
class AgentPolicy:
    name: str
    # Hashes of the agent's keys that are turned on. An agent can have several
    # keys, so a new key can be handed out before the old one is turned off.
    key_hashes: tuple[str, ...]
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
        stored hash. compare_digest takes the same time whether the first
        characters match or not, so timing doesn't reveal how close a guess was.
        """
        key_hash = hash_key(key)
        found = None
        for agent in self.agents:
            for stored_hash in agent.key_hashes:
                if hmac.compare_digest(key_hash, stored_hash):
                    found = agent
        return found


def hash_key(key: str) -> str:
    # A plain SHA-256 is enough because keys are long random strings, not
    # passwords people choose. Slow password hashes exist to stop guessing of
    # short, human passwords, which can't happen with a 256-bit random key.
    return hashlib.sha256(key.encode("utf-8")).hexdigest()
