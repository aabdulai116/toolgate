"""Closes client connections once they are old, so load spreads to new copies.

Kubernetes spreads connections over the gateway copies, not requests. An agent
keeps one connection open and sends every call over it, so agents that
connected while there was one copy stay on that copy after the autoscaler adds
more. Telling each connection to close after a while makes its client
reconnect, and the new connection can go to any copy.
"""

import time
from collections.abc import Callable

# Long enough that reconnecting costs nothing worth measuring (one new
# connection per agent every 30 seconds), short enough that new copies get
# work within about half a minute of being ready.
MAX_CONNECTION_AGE_SECONDS = 30.0

CLOSE_HEADER = (b"connection", b"close")


class ConnectionAgeMiddleware:
    def __init__(
        self,
        app,
        max_age_seconds: float = MAX_CONNECTION_AGE_SECONDS,
        clock: Callable[[], float] | None = None,
    ):
        self.app = app
        self.max_age_seconds = max_age_seconds
        if clock is None:
            clock = time.monotonic
        self.clock = clock
        # One entry per open connection, keyed by the client's address and
        # port, which together name one TCP connection while it is open:
        # when it was first seen, and when it was last used.
        self.first_seen: dict[tuple, float] = {}
        self.last_seen: dict[tuple, float] = {}
        self.last_sweep = self.clock()

    def connections_tracked(self) -> int:
        return len(self.first_seen)

    async def __call__(self, scope, receive, send):
        client = scope.get("client") if scope["type"] == "http" else None
        if client is None:
            await self.app(scope, receive, send)
            return

        now = self.clock()
        self.forget_idle_connections(now)
        key = (client[0], client[1])
        if key not in self.first_seen:
            self.first_seen[key] = now
        self.last_seen[key] = now
        too_old = now - self.first_seen[key] >= self.max_age_seconds
        if too_old:
            # This answer closes the connection, so a later one with the same
            # port is a new connection and starts its own age.
            del self.first_seen[key]
            del self.last_seen[key]

        async def send_with_close(message):
            if too_old and message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append(CLOSE_HEADER)
                message = dict(message)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_close)

    def forget_idle_connections(self, now: float) -> None:
        # A client that closed its connection itself never says so. Drop
        # entries unused for two ages, checked at most once an age, so the
        # dictionaries don't grow forever.
        if now - self.last_sweep < self.max_age_seconds:
            return
        self.last_sweep = now
        idle_limit = 2 * self.max_age_seconds
        gone = []
        for key, seen in self.last_seen.items():
            if now - seen >= idle_limit:
                gone.append(key)
        for key in gone:
            del self.first_seen[key]
            del self.last_seen[key]
