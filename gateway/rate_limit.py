"""A token bucket for each agent, kept in Redis so every gateway copy shares it.

Each agent's bucket holds up to calls_per_minute tokens and refills at
calls_per_minute tokens per minute. Each call takes one token. An empty bucket
means "slow down". A full bucket lets an agent make a short burst of calls.

The whole check runs inside Redis as one Lua script. Redis runs a script from
start to end before anything else, so two gateway copies can't both read
"one token left" and both take it.
"""

from collections.abc import Callable
from dataclasses import dataclass

import redis
import redis.asyncio
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

KEY_PREFIX = "toolgate:rate:"

# A dead or slow Redis must not hold up a call for long: the gateway refuses
# the call instead (see design.md). It was 0.5 seconds until the load test:
# with every CPU busy, the gateway itself sometimes waited longer than that
# for its turn, so it gave up on answers Redis had already sent.
TIMEOUT_SECONDS = 1.0

# A bucket left alone for 60 seconds is full again at any rate, the same as a
# new one, so Redis can forget it. One extra second covers rounding.
FORGET_AFTER_MS = 61_000

# KEYS[1]: the agent's bucket. ARGV[1]: calls per minute. ARGV[2]: the time in
# milliseconds, or "" to use Redis's own clock.
# Returns {1 if allowed else 0, milliseconds until the next token}.
#
# Redis's clock is the default so that gateway copies whose clocks differ
# still agree. Tests pass their own time.
TAKE_SCRIPT = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local now
if ARGV[2] == "" then
  local time = redis.call("TIME")
  now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
else
  now = tonumber(ARGV[2])
end

local saved = redis.call("HMGET", key, "tokens", "last", "capacity")
local tokens = tonumber(saved[1])
local last = tonumber(saved[2])
local old_capacity = tonumber(saved[3])
if tokens == nil or last == nil or old_capacity == nil then
  tokens = capacity
  last = now
  old_capacity = capacity
end

-- Time since the last call refills at the rate that applied then, so a
-- changed limit never counts the past at the new rate. A clock that went
-- backwards adds nothing and removes nothing.
local elapsed = now - last
if elapsed > 0 then
  tokens = math.min(old_capacity, tokens + elapsed * old_capacity / 60000)
end
-- Never more than the current limit, so lowering a limit works at once.
tokens = math.min(tokens, capacity)

local allowed = 0
if tokens >= 1 then
  tokens = tokens - 1
  allowed = 1
end

redis.call("HSET", key, "tokens", tostring(tokens), "last", now, "capacity", capacity)
redis.call("PEXPIRE", key, tonumber(ARGV[3]))

local wait_ms = 0
if tokens < 1 then
  wait_ms = math.ceil((1 - tokens) * 60000 / capacity)
end
return {allowed, wait_ms}
"""


class RateLimitError(Exception):
    """Redis couldn't be asked, so nobody knows whether the call is allowed."""


@dataclass(frozen=True)
class Decision:
    allowed: bool
    # How long until the agent has a token again. 0 when it has one now.
    wait_seconds: float


def connect(redis_url: str) -> redis.asyncio.Redis:
    # No retries: a retry against a Redis that isn't answering only makes the
    # agent wait longer for the same refusal.
    return redis.asyncio.Redis.from_url(
        redis_url,
        socket_timeout=TIMEOUT_SECONDS,
        socket_connect_timeout=TIMEOUT_SECONDS,
        retry=Retry(NoBackoff(), 0),
    )


def check_connection(redis_url: str) -> None:
    """Asks Redis once, at startup, so a wrong address or password stops the
    gateway with one clear line instead of refusing every call later."""
    try:
        client = redis.Redis.from_url(
            redis_url,
            socket_timeout=TIMEOUT_SECONDS * 4,
            socket_connect_timeout=TIMEOUT_SECONDS * 4,
        )
    except ValueError:
        # Usually a password with "/", "#" or "?" in it, which ends the
        # password part of the address early. redis-py's own message quotes
        # part of the address, and so part of the password, so it isn't shown.
        raise RateLimitError("TOOLGATE_REDIS_URL is not a valid Redis address") from None
    try:
        client.ping()
    except RedisError as error:
        raise RateLimitError(f"cannot reach Redis: {error}") from error
    finally:
        client.close()


class RateLimiter:
    def __init__(self, client: redis.asyncio.Redis, clock_ms: Callable[[], int] | None = None):
        self.client = client
        self.clock_ms = clock_ms
        self.take_script = client.register_script(TAKE_SCRIPT)

    async def take(self, agent_name: str, calls_per_minute: int) -> Decision:
        if self.clock_ms is None:
            now = ""
        else:
            now = str(self.clock_ms())
        try:
            reply = await self.take_script(
                keys=[KEY_PREFIX + agent_name],
                args=[calls_per_minute, now, FORGET_AFTER_MS],
            )
        except RedisError as error:
            raise RateLimitError(f"cannot reach Redis: {error}") from error
        allowed = reply[0] == 1
        wait_seconds = reply[1] / 1000
        return Decision(allowed, wait_seconds)

    async def close(self) -> None:
        await self.client.aclose()
