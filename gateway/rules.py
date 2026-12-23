"""Read the agent rules from Postgres, and read them again every few seconds.

admin-api writes the rules into the admin schema. The gateway only reads them
(its database user may not change them). Reading them on a timer, instead of on
every call, keeps the database out of each tool call. The cost: a change, such
as a key that was turned off, takes effect up to one refresh later.
"""

import logging
import threading
import time

import psycopg
from psycopg import IsolationLevel

from policy import AgentPolicy, Policy

logger = logging.getLogger("toolgate.rules")

DEFAULT_REFRESH_SECONDS = 10.0
MIN_REFRESH_SECONDS = 1.0
MAX_REFRESH_SECONDS = 300.0
CONNECT_TIMEOUT_SECONDS = 3
QUERY_TIMEOUT_MS = 2000

SELECT_AGENTS = "SELECT id, name, calls_per_minute FROM admin.agents ORDER BY name"
SELECT_ACTIVE_KEYS = "SELECT agent_id, key_sha256 FROM admin.agent_keys WHERE turned_off_at IS NULL ORDER BY id"
SELECT_TOOLS = "SELECT agent_id, pattern FROM admin.agent_tools ORDER BY pattern"


class RulesError(Exception):
    pass


def refresh_seconds_from_setting(value: str) -> float:
    """Turn the TOOLGATE_RULES_REFRESH_SECONDS setting into a number of seconds."""
    if value.strip() == "":
        return DEFAULT_REFRESH_SECONDS
    try:
        seconds = float(value)
    except ValueError:
        raise RulesError(f"TOOLGATE_RULES_REFRESH_SECONDS must be a number, got {value!r}") from None
    # "nan" and "inf" are floats too; the range check below refuses both.
    if not (MIN_REFRESH_SECONDS <= seconds <= MAX_REFRESH_SECONDS):
        raise RulesError(
            f"TOOLGATE_RULES_REFRESH_SECONDS must be between {MIN_REFRESH_SECONDS:g} and {MAX_REFRESH_SECONDS:g}, got {value!r}"
        )
    return seconds


def read_rules(database_url: str) -> Policy:
    """Read all agents, their keys that are turned on, and their tools."""
    try:
        with psycopg.connect(
            database_url,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            options=f"-c statement_timeout={QUERY_TIMEOUT_MS}",
        ) as connection:
            # One read only REPEATABLE READ transaction sees all three tables at
            # the same moment. Without it, a change made between two of the
            # queries could give a half-changed set of rules.
            connection.isolation_level = IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            agent_rows = connection.execute(SELECT_AGENTS).fetchall()
            key_rows = connection.execute(SELECT_ACTIVE_KEYS).fetchall()
            tool_rows = connection.execute(SELECT_TOOLS).fetchall()
    except psycopg.Error as error:
        raise RulesError(f"cannot read the agent rules: {error}") from error

    keys_by_agent: dict[int, list[str]] = {}
    for agent_id, key_sha256 in key_rows:
        keys_by_agent.setdefault(agent_id, []).append(key_sha256)

    tools_by_agent: dict[int, list[str]] = {}
    for agent_id, pattern in tool_rows:
        tools_by_agent.setdefault(agent_id, []).append(pattern)

    agents = []
    for agent_id, name, calls_per_minute in agent_rows:
        agents.append(
            AgentPolicy(
                name=name,
                key_hashes=tuple(keys_by_agent.get(agent_id, [])),
                tool_patterns=tuple(tools_by_agent.get(agent_id, [])),
                calls_per_minute=calls_per_minute,
            )
        )
    return Policy(agents=tuple(agents))


class RulesStore:
    """Holds the latest rules and refreshes them in a background thread.

    A thread, not an asyncio task, so a slow database can never hold up the
    event loop that serves tool calls. Replacing self._policy is a single
    assignment, so a request sees either the old rules or the new ones, never
    a mix.
    """

    def __init__(self, database_url: str, refresh_seconds: float = DEFAULT_REFRESH_SECONDS):
        self.database_url = database_url
        self.refresh_seconds = refresh_seconds
        self._policy = Policy(agents=())
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def current(self) -> Policy:
        return self._policy

    def load_now(self) -> Policy:
        policy = read_rules(self.database_url)
        if policy != self._policy:
            logger.info("agent rules loaded: %d agents", len(policy.agents))
        self._policy = policy
        return policy

    def refresh_once(self) -> None:
        """Load the rules; if that fails, keep the last ones and say so."""
        try:
            self.load_now()
        except RulesError as error:
            # Keeping the last rules means a database restart doesn't lock out
            # every agent. A key turned off during the outage stays on until
            # the database is back; the log line makes that visible.
            logger.warning("could not refresh agent rules, keeping the last ones: %s", error)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="rules-refresh", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        # Each read starts refresh_seconds after the previous one started, not
        # after it finished, so a slow read doesn't push every later one back
        # and a change is picked up within one interval (plus one read).
        next_start = time.monotonic() + self.refresh_seconds
        while True:
            wait_seconds = max(0.0, next_start - time.monotonic())
            # wait() returns True once stop() is called, which ends the loop.
            if self._stop.wait(wait_seconds):
                return
            self.refresh_once()
            next_start = next_start + self.refresh_seconds
            # If a read took longer than a whole interval, start the next one
            # now instead of running several in a row to catch up.
            now = time.monotonic()
            if next_start < now:
                next_start = now
