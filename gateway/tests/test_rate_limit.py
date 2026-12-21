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
