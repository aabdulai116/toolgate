"""The rate limiter against a real Redis (database 15, emptied per test).

Most tests pass their own clock, so refills can be tested without waiting.
"""

import socket

import anyio
import pytest
import redis
from rate_limit import KEY_PREFIX, RateLimiter, RateLimitError, check_connection, connect

pytestmark = pytest.mark.anyio


class FakeClock:
    def __init__(self):
        self.now_ms = 50_000

    def __call__(self):
        return self.now_ms


@pytest.fixture
async def limiter(redis_url):
    clock = FakeClock()
    made = RateLimiter(connect(redis_url), clock_ms=clock)
    made.clock = clock
    yield made
    await made.close()


async def take_until_refused(limiter, agent, calls_per_minute, most=1000):
    taken = 0
    while taken < most:
        decision = await limiter.take(agent, calls_per_minute)
        if not decision.allowed:
            return taken
        taken = taken + 1
    return taken


async def test_full_bucket_allows_a_burst_then_blocks(limiter):
    for _ in range(5):
        assert (await limiter.take("reader", 5)).allowed
    assert not (await limiter.take("reader", 5)).allowed


async def test_bucket_refills_over_time(limiter):
    # 60 a minute is one token a second.
    assert await take_until_refused(limiter, "reader", 60) == 60
    limiter.clock.now_ms += 500
    assert not (await limiter.take("reader", 60)).allowed
    limiter.clock.now_ms += 500
    assert (await limiter.take("reader", 60)).allowed
    assert not (await limiter.take("reader", 60)).allowed


async def test_bucket_never_holds_more_than_its_size(limiter):
    await limiter.take("reader", 3)
    limiter.clock.now_ms += 3_600_000
    assert await take_until_refused(limiter, "reader", 3) == 3


async def test_clock_going_backwards_does_not_remove_tokens(limiter):
    assert (await limiter.take("reader", 3)).allowed
    limiter.clock.now_ms -= 100_000
    assert (await limiter.take("reader", 3)).allowed
    assert (await limiter.take("reader", 3)).allowed
    assert not (await limiter.take("reader", 3)).allowed


async def test_wait_time_until_next_token(limiter):
    # 6 a minute is one token every 10 seconds.
    assert await take_until_refused(limiter, "reader", 6) == 6
    refused = await limiter.take("reader", 6)
    assert refused.wait_seconds == 10.0
    limiter.clock.now_ms += 4_000
    refused = await limiter.take("reader", 6)
    assert refused.wait_seconds == 6.0
    # An allowed call that leaves tokens says 0.
    assert (await limiter.take("analyst", 6)).wait_seconds == 0.0


async def test_one_bucket_per_agent(limiter):
    assert (await limiter.take("reader", 1)).allowed
    assert not (await limiter.take("reader", 1)).allowed
    assert (await limiter.take("analyst", 1)).allowed


async def test_lowering_a_limit_takes_effect_at_once(limiter):
    assert (await limiter.take("reader", 60)).allowed
    # 59 tokens saved, but the new limit is 2, so only 2 more calls go through.
    assert (await limiter.take("reader", 2)).allowed
    assert (await limiter.take("reader", 2)).allowed
    refused = await limiter.take("reader", 2)
    assert not refused.allowed
    # And it refills at the new rate: one token every 30 seconds.
    assert refused.wait_seconds == 30.0


async def test_raising_a_limit_refills_faster_and_holds_more(limiter):
    assert (await limiter.take("reader", 1)).allowed
    assert not (await limiter.take("reader", 1)).allowed
    # Raised to 60 a minute. The second before the change still counts at
    # the old rate, so no token yet; after that, one token a second, up to 60.
    limiter.clock.now_ms += 1_000
    assert not (await limiter.take("reader", 60)).allowed
    limiter.clock.now_ms += 1_000
    assert (await limiter.take("reader", 60)).allowed
    limiter.clock.now_ms += 120_000
    assert await take_until_refused(limiter, "reader", 60) == 60


async def test_time_before_a_change_counts_at_the_old_rate(limiter):
    assert (await limiter.take("reader", 1)).allowed
    # 30 seconds at 1 a minute is half a token. The change must not count
    # those 30 seconds at the new, faster rate (that would be 30 tokens).
    limiter.clock.now_ms += 30_000
    refused = await limiter.take("reader", 60)
    assert not refused.allowed
    # Half a token missing, at one a second: half a second.
    assert refused.wait_seconds == 0.5


async def test_two_gateway_copies_share_one_limit(redis_url):
    # The PRD's test: calls spread over two copies, each with its own
    # connection, as two gateway pods would have. Between them the agent
    # still gets only its limit. Uses Redis's own clock, as in production.
    first = RateLimiter(connect(redis_url))
    second = RateLimiter(connect(redis_url))
    allowed = 0
    for number in range(40):
        if number % 2 == 0:
            copy = first
        else:
            copy = second
        if (await copy.take("reader", 30)).allowed:
            allowed = allowed + 1
    await first.close()
    await second.close()
    # 30 in the burst, plus at most one refilled during the test (30 a minute
    # is one every 2 seconds; the test takes far less).
    assert 30 <= allowed <= 31


async def test_copies_calling_at_the_same_moment_never_take_the_same_token(redis_url):
    # 50 calls at once from 5 copies, for an agent with 20 tokens. Without
    # the script running all at once inside Redis, two copies could both
    # read "one token left" and both take it.
    copies = []
    for _ in range(5):
        copies.append(RateLimiter(connect(redis_url)))
    results = []

    async def call(copy):
        decision = await copy.take("analyst", 20)
        results.append(decision.allowed)

    async with anyio.create_task_group() as group:
        for _ in range(10):
            for copy in copies:
                group.start_soon(call, copy)
    for copy in copies:
        await copy.close()
    assert len(results) == 50
    assert results.count(True) in (20, 21)


async def test_buckets_are_forgotten_when_idle(limiter, redis_url):
    await limiter.take("reader", 3)
    client = redis.Redis.from_url(redis_url)
    remaining_ms = client.pttl(KEY_PREFIX + "reader")
    client.close()
    # About a minute: long enough that a full refill happened, so forgetting
    # the bucket changes nothing.
    assert 60_000 < remaining_ms <= 61_000


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def test_redis_down_raises_a_clear_error_quickly():
    limiter = RateLimiter(connect(f"redis://127.0.0.1:{free_port()}/0"))
    started = anyio.current_time()
    with pytest.raises(RateLimitError, match="cannot reach Redis"):
        await limiter.take("reader", 3)
    # A dead Redis must not hold the call up for long.
    assert anyio.current_time() - started < 2
    await limiter.close()


async def test_wrong_password_raises_a_clear_error(redis_url):
    wrong = redis_url.replace("redis://:", "redis://:wrong", 1)
    limiter = RateLimiter(connect(wrong))
    with pytest.raises(RateLimitError, match="cannot reach Redis"):
        await limiter.take("reader", 3)
    await limiter.close()


def test_startup_check_passes_with_a_working_redis(redis_url):
    check_connection(redis_url)


def test_startup_check_fails_clearly_without_redis():
    with pytest.raises(RateLimitError, match="cannot reach Redis"):
        check_connection(f"redis://127.0.0.1:{free_port()}/0")
