from rate_limit import RateLimiter, TokenBucket


class FakeClock:
    def __init__(self):
        self.now = 50.0

    def __call__(self):
        return self.now


def test_full_bucket_allows_a_burst_then_blocks():
    clock = FakeClock()
    bucket = TokenBucket(5, clock)
    for _ in range(5):
        assert bucket.try_take()
    assert not bucket.try_take()


def test_bucket_refills_over_time():
    clock = FakeClock()
    bucket = TokenBucket(60, clock)  # one token per second
    for _ in range(60):
        bucket.try_take()
    assert not bucket.try_take()
    clock.now += 0.5
    assert not bucket.try_take()
    clock.now += 0.5
    assert bucket.try_take()
    assert not bucket.try_take()


def test_bucket_never_holds_more_than_its_size():
    clock = FakeClock()
    bucket = TokenBucket(3, clock)
    clock.now += 3600
    taken = 0
    while bucket.try_take():
        taken += 1
    assert taken == 3


def test_clock_going_backwards_does_not_remove_tokens():
    clock = FakeClock()
    bucket = TokenBucket(3, clock)
    clock.now -= 100
    assert bucket.try_take()


def test_seconds_until_next_token():
    clock = FakeClock()
    bucket = TokenBucket(6, clock)  # one token every 10 seconds
    for _ in range(6):
        bucket.try_take()
    assert bucket.seconds_until_next_token() == 10.0
    clock.now += 4
    bucket.try_take()
    assert round(bucket.seconds_until_next_token(), 6) == 6.0


def test_limiter_keeps_one_bucket_per_agent():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    assert limiter.try_take("reader", 1)
    assert not limiter.try_take("reader", 1)
    assert limiter.try_take("analyst", 1)
    assert limiter.seconds_until_next_token("nobody") == 0.0


def test_lowering_a_limit_takes_effect_at_once():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    assert limiter.try_take("reader", 60)
    # 59 tokens saved, but the new limit is 2, so only 2 more calls go through.
    assert limiter.try_take("reader", 2)
    assert limiter.try_take("reader", 2)
    assert not limiter.try_take("reader", 2)
    # And it refills at the new rate: one token every 30 seconds.
    assert round(limiter.seconds_until_next_token("reader"), 6) == 30.0


def test_raising_a_limit_refills_faster_and_holds_more():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    assert limiter.try_take("reader", 1)
    assert not limiter.try_take("reader", 1)
    # Raised to 60 a minute. The second before the change still counts at
    # the old rate, so no token yet; after that, one token a second, up to 60.
    clock.now += 1
    assert not limiter.try_take("reader", 60)
    clock.now += 1
    assert limiter.try_take("reader", 60)
    clock.now += 120
    for _ in range(60):
        assert limiter.try_take("reader", 60)
    assert not limiter.try_take("reader", 60)


def test_time_before_a_change_counts_at_the_old_rate():
    clock = FakeClock()
    bucket = TokenBucket(1, clock)
    assert bucket.try_take()
    # 30 seconds at 1 a minute is half a token. The change must not count
    # those 30 seconds at the new, faster rate.
    clock.now += 30
    bucket.change_limit(60)
    assert round(bucket.tokens, 6) == 0.5
