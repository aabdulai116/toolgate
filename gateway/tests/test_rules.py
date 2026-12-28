"""The gateway reads the agent rules that admin-api writes into Postgres."""

import time

import psycopg
import pytest
from audit_log import AuditLog
from auth import AgentKeyMiddleware
from metrics import GatewayMetrics
from policy import hash_key
from rules import DEFAULT_REFRESH_SECONDS, RulesError, RulesStore, read_rules, refresh_seconds_from_setting

READER_KEY = "tg_test_reader_key"
SPARE_KEY = "tg_test_spare_key"


def add_agent(admin_conninfo, name, calls_per_minute, tools, keys):
    """Add an agent the way admin-api does, as toolgate_admin. Returns the key ids."""
    key_ids = []
    with psycopg.connect(admin_conninfo, autocommit=True) as admin:
        agent_id = admin.execute(
            "INSERT INTO admin.agents (name, calls_per_minute) VALUES (%s, %s) RETURNING id", (name, calls_per_minute)
        ).fetchone()[0]
        for pattern in tools:
            admin.execute("INSERT INTO admin.agent_tools (agent_id, pattern) VALUES (%s, %s)", (agent_id, pattern))
        for key in keys:
            key_id = admin.execute(
                "INSERT INTO admin.agent_keys (agent_id, key_sha256) VALUES (%s, %s) RETURNING id", (agent_id, hash_key(key))
            ).fetchone()[0]
            key_ids.append(key_id)
    return key_ids


def turn_off_key(admin_conninfo, key_id):
    with psycopg.connect(admin_conninfo, autocommit=True) as admin:
        admin.execute("UPDATE admin.agent_keys SET turned_off_at = now() WHERE id = %s", (key_id,))


def test_no_agents_gives_empty_rules(audit_database_url, admin_tables):
    assert read_rules(audit_database_url).agents == ()


def test_reads_agents_tools_and_keys_that_are_on(audit_database_url, admin_tables):
    key_ids = add_agent(admin_tables, "reader", 30, ["notes_search", "notes_*"], [READER_KEY, SPARE_KEY])
    add_agent(admin_tables, "analyst", 60, ["*"], [])
    turn_off_key(admin_tables, key_ids[1])

    policy = read_rules(audit_database_url)

    names = []
    for agent in policy.agents:
        names.append(agent.name)
    assert names == ["analyst", "reader"]
    reader = policy.agents[1]
    assert reader.calls_per_minute == 30
    assert reader.tool_patterns == ("notes_*", "notes_search")
    assert reader.key_hashes == (hash_key(READER_KEY),)
    assert policy.find_agent(READER_KEY) is reader
    assert policy.find_agent(SPARE_KEY) is None
    assert policy.agents[0].key_hashes == ()


def test_the_gateway_may_read_the_rules_but_not_change_them(audit_database_url, admin_tables):
    add_agent(admin_tables, "reader", 30, ["notes_*"], [READER_KEY])
    attempts = [
        "INSERT INTO admin.agents (name, calls_per_minute) VALUES ('sneaky', 1000)",
        "UPDATE admin.agents SET calls_per_minute = 100000",
        "INSERT INTO admin.agent_tools (agent_id, pattern) VALUES (1, '*')",
        "UPDATE admin.agent_keys SET turned_off_at = NULL",
        "DELETE FROM admin.admin_log",
        "CREATE TABLE admin.extra (id int)",
    ]
    for sql in attempts:
        with psycopg.connect(audit_database_url, autocommit=True) as gateway:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                gateway.execute(sql)


def test_unreachable_database_gives_a_rules_error():
    with pytest.raises(RulesError, match="cannot read the agent rules"):
        read_rules("postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate")


def test_refresh_picks_up_changes(audit_database_url, admin_tables):
    store = RulesStore(audit_database_url)
    store.load_now()
    assert store.current().find_agent(READER_KEY) is None

    key_ids = add_agent(admin_tables, "reader", 30, ["notes_*"], [READER_KEY])
    store.refresh_once()
    assert store.current().find_agent(READER_KEY).name == "reader"

    turn_off_key(admin_tables, key_ids[0])
    store.refresh_once()
    assert store.current().find_agent(READER_KEY) is None


def test_refresh_keeps_the_last_rules_when_the_database_is_down(audit_database_url, admin_tables, caplog):
    add_agent(admin_tables, "reader", 30, ["notes_*"], [READER_KEY])
    store = RulesStore(audit_database_url)
    store.load_now()

    store.database_url = "postgresql://toolgate_gateway:x@127.0.0.1:1/toolgate"
    store.refresh_once()

    assert store.current().find_agent(READER_KEY).name == "reader"
    assert "keeping the last ones" in caplog.text


def test_background_refresh_runs_on_its_own(audit_database_url, admin_tables):
    # A short interval so the test is quick; the real default is 10 seconds.
    store = RulesStore(audit_database_url, refresh_seconds=0.2)
    store.load_now()
    store.start()
    try:
        add_agent(admin_tables, "reader", 30, ["notes_*"], [READER_KEY])
        deadline = time.monotonic() + 5
        while store.current().find_agent(READER_KEY) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert store.current().find_agent(READER_KEY) is not None
    finally:
        store.stop()


@pytest.mark.parametrize(
    "value, expected",
    [("", DEFAULT_REFRESH_SECONDS), ("  ", DEFAULT_REFRESH_SECONDS), ("10", 10.0), ("1", 1.0), ("2.5", 2.5), ("300", 300.0)],
)
def test_refresh_setting(value, expected):
    assert refresh_seconds_from_setting(value) == expected


@pytest.mark.parametrize("value", ["soon", "0", "0.5", "301", "nan", "inf", "-inf", "-10"])
def test_bad_refresh_settings_are_refused(value):
    with pytest.raises(RulesError, match="TOOLGATE_RULES_REFRESH_SECONDS must be"):
        refresh_seconds_from_setting(value)


# Through the middleware: a turned-off key stops working at the next refresh.


async def call_through_middleware(middleware, key):
    """Send one request through the middleware and return the status code."""
    async def inner_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware.app = inner_app
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/mcp",
        "headers": [(b"authorization", f"Bearer {key}".encode("ascii"))],
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message):
        sent.append(message)

    await middleware(scope, receive, send)
    return sent[0]["status"]


@pytest.mark.anyio
async def test_turned_off_key_is_refused_after_the_next_refresh(audit_database_url, admin_tables):
    key_ids = add_agent(admin_tables, "reader", 30, ["notes_*"], [READER_KEY])
    store = RulesStore(audit_database_url)
    store.load_now()
    audit_log = AuditLog(audit_database_url)
    middleware = AgentKeyMiddleware(None, store.current, audit_log, GatewayMetrics())
    try:
        assert await call_through_middleware(middleware, READER_KEY) == 200

        turn_off_key(admin_tables, key_ids[0])
        # Until the next refresh the old rules still hold. This is the
        # tradeoff written up in docs/design.md.
        assert await call_through_middleware(middleware, READER_KEY) == 200

        store.refresh_once()
        assert await call_through_middleware(middleware, READER_KEY) == 401
    finally:
        await audit_log.close()


def test_refreshes_start_on_a_fixed_schedule_even_when_reads_are_slow(monkeypatch):
    # Each read takes 0.3 s here. Waiting the full interval after each read
    # would start them 0.5 + 0.3 = 0.8 s apart; on a fixed schedule they start
    # 0.5 s apart, so a change is never seen later than one interval.
    store = RulesStore("unused", refresh_seconds=0.5)
    starts = []

    def slow_refresh():
        starts.append(time.monotonic())
        time.sleep(0.3)

    monkeypatch.setattr(store, "refresh_once", slow_refresh)
    store.start()
    time.sleep(2.0)
    store.stop()
    gaps = []
    for index in range(1, len(starts)):
        gaps.append(starts[index] - starts[index - 1])
    assert len(gaps) >= 2
    for gap in gaps:
        assert gap < 0.6
