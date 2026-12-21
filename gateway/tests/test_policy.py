import pytest

from make_key import make_key
from policy import PolicyError, hash_key, load_policy, parse_policy

GOOD_HASH = "a" * 64
OTHER_HASH = "b" * 64


def agent(**overrides):
    entry = {"name": "reader", "key_sha256": GOOD_HASH, "tools": ["notes_*"], "calls_per_minute": 30}
    entry.update(overrides)
    return entry


def test_parses_a_good_policy():
    policy = parse_policy({"agents": [agent(), agent(name="analyst", key_sha256=OTHER_HASH, tools=["*"])]})
    assert len(policy.agents) == 2
    assert policy.agents[0].name == "reader"
    assert policy.agents[0].tool_patterns == ("notes_*",)
    assert policy.agents[0].calls_per_minute == 30


def test_find_agent_matches_only_the_right_key():
    key = make_key()
    policy = parse_policy({"agents": [agent(key_sha256=hash_key(key))]})
    assert policy.find_agent(key).name == "reader"
    assert policy.find_agent(key + "x") is None
    assert policy.find_agent("") is None


def test_made_keys_are_long_random_and_different():
    first = make_key()
    second = make_key()
    assert first != second
    assert first.startswith("tg_")
    assert len(first) >= 40


@pytest.mark.parametrize(
    "tool, allowed",
    [
        ("notes_search", True),
        ("notes_read", True),
        ("sql_query", False),
        ("NOTES_search", False),
        ("notes", False),
        ("xnotes_search", False),
    ],
)
def test_tool_patterns(tool, allowed):
    policy = parse_policy({"agents": [agent()]})
    assert policy.agents[0].may_use(tool) is allowed


def test_exact_tool_names_work_as_patterns():
    policy = parse_policy({"agents": [agent(tools=["notes_search"])]})
    assert policy.agents[0].may_use("notes_search")
    assert not policy.agents[0].may_use("notes_read")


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
        ({"agents": [agent(name=None)]}, "lowercase"),
        ({"agents": [agent(), agent(key_sha256=OTHER_HASH)]}, "more than once"),
        ({"agents": [agent(key_sha256="abc")]}, "64 lowercase hex"),
        ({"agents": [agent(key_sha256="A" * 64)]}, "64 lowercase hex"),
        ({"agents": [agent(key_sha256=None)]}, "64 lowercase hex"),
        ({"agents": [agent(), agent(name="other")]}, "same key"),
        ({"agents": [agent(tools=[])]}, "non-empty list of tool"),
        ({"agents": [agent(tools="notes_*")]}, "non-empty list of tool"),
        ({"agents": [agent(tools=[""])]}, "non-empty string"),
        ({"agents": [agent(tools=[5])]}, "non-empty string"),
        ({"agents": [agent(calls_per_minute=0)]}, "positive whole number"),
        ({"agents": [agent(calls_per_minute=-1)]}, "positive whole number"),
        ({"agents": [agent(calls_per_minute=1.5)]}, "positive whole number"),
        ({"agents": [agent(calls_per_minute=True)]}, "positive whole number"),
        ({"agents": [agent(calls_per_minute="30")]}, "positive whole number"),
        ({"agents": [agent(calls_per_minute=None)]}, "positive whole number"),
    ],
)
def test_bad_policies_are_refused_with_a_clear_message(data, message):
    with pytest.raises(PolicyError, match=message):
        parse_policy(data)


def test_missing_policy_file(tmp_path):
    with pytest.raises(PolicyError, match="not found"):
        load_policy(tmp_path / "nope.yaml")


def test_invalid_yaml(tmp_path):
    path = tmp_path / "policy.yaml"
    path.write_text("agents: [unclosed", encoding="utf-8")
    with pytest.raises(PolicyError, match="not valid YAML"):
        load_policy(path)


def test_repo_policy_file_loads():
    from gateway_server import DEFAULT_POLICY_PATH

    policy = load_policy(DEFAULT_POLICY_PATH)
    names = []
    for entry in policy.agents:
        names.append(entry.name)
    assert names == ["reader", "analyst"]
