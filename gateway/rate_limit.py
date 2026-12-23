"""A token bucket for each agent, kept in the gateway's memory.

Each agent's bucket holds up to calls_per_minute tokens and refills at
calls_per_minute tokens per minute. Each call takes one token. An empty bucket
means "slow down". A full bucket lets an agent make a short burst of calls.

Kept in memory, so the count resets when the gateway restarts, and two copies
of the gateway each keep their own count. Step 11 fixes that.
"""

import time
from collections.abc import Callable


class TokenBucket:
    def __init__(self, calls_per_minute: int, clock: Callable[[], float]):
        self.capacity = float(calls_per_minute)
        self.refill_per_second = calls_per_minute / 60.0
        self.clock = clock
        self.tokens = self.capacity
        self.last_refill = clock()

    def refill(self) -> None:
        now = self.clock()
        elapsed = now - self.last_refill
        # monotonic clocks never go backwards, but a test clock could; don't
        # let that remove tokens.
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_second)
        self.last_refill = now

    def change_limit(self, calls_per_minute: int) -> None:
        # Count the refill at the old rate up to now, then switch. Tokens
        # already saved are kept, but never more than the new limit, so
        # lowering a limit takes effect at once.
        self.refill()
        self.capacity = float(calls_per_minute)
        self.refill_per_second = calls_per_minute / 60.0
        self.tokens = min(self.tokens, self.capacity)

    def try_take(self) -> bool:
        self.refill()
        if self.tokens >= 1:
            self.tokens = self.tokens - 1
            return True
        return False

    def seconds_until_next_token(self) -> float:
        missing = 1 - self.tokens
        if missing <= 0:
            return 0.0
        return missing / self.refill_per_second


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.buckets: dict[str, TokenBucket] = {}

    def try_take(self, agent_name: str, calls_per_minute: int) -> bool:
        bucket = self.buckets.get(agent_name)
        if bucket is None:
            bucket = TokenBucket(calls_per_minute, self.clock)
            self.buckets[agent_name] = bucket
        elif bucket.capacity != calls_per_minute:
            # The limit was changed through admin-api since the bucket was made.
            bucket.change_limit(calls_per_minute)
        return bucket.try_take()

    def seconds_until_next_token(self, agent_name: str) -> float:
        bucket = self.buckets.get(agent_name)
        if bucket is None:
            return 0.0
        return bucket.seconds_until_next_token()
