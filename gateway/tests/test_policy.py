import pytest

from make_key import make_key
from policy import AgentPolicy, Policy, hash_key


def agent(name="reader", key_hashes=(), tools=("notes_*",), calls_per_minute=30):
    return AgentPolicy(name=name, key_hashes=tuple(key_hashes), tool_patterns=tuple(tools), calls_per_minute=calls_per_minute)


def test_find_agent_matches_only_the_right_key():
    key = make_key()
    policy = Policy(agents=(agent(key_hashes=[hash_key(key)]),))
    assert policy.find_agent(key).name == "reader"
    assert policy.find_agent(key + "x") is None
    assert policy.find_agent("") is None


def test_an_agent_can_have_several_keys():
    old_key = make_key()
    new_key = make_key()
    other_key = make_key()
    policy = Policy(
        agents=(
            agent(key_hashes=[hash_key(old_key), hash_key(new_key)]),
            agent(name="analyst", key_hashes=[hash_key(other_key)]),
        )
    )
    assert policy.find_agent(old_key).name == "reader"
    assert policy.find_agent(new_key).name == "reader"
    assert policy.find_agent(other_key).name == "analyst"


def test_an_agent_with_no_keys_matches_nothing():
    policy = Policy(agents=(agent(key_hashes=[]),))
    assert policy.find_agent(make_key()) is None
    assert policy.find_agent("") is None


def test_hash_is_sha256_hex():
    # The same value admin-api's KeyMakerTest checks, so both sides agree.
    assert hash_key("tg_example") == "849bcdf2697a91c638e19b84148f16dfc88df7d48e384922ea779360f0837bc4"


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
    assert agent().may_use(tool) is allowed


def test_exact_tool_names_work_as_patterns():
    exact = agent(tools=["notes_search"])
    assert exact.may_use("notes_search")
    assert not exact.may_use("notes_read")


def test_an_agent_with_no_tools_may_use_none():
    assert not agent(tools=[]).may_use("notes_search")
