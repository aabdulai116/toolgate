"""Old connections are closed so agents spread over new gateway copies."""

import asyncio
import http.client
import socket
import threading
import time

import uvicorn
from connection_age import ConnectionAgeMiddleware


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


async def echo_client(scope, receive, send):
    # Answers with the client's port, so a test can see a new connection.
    port = str(scope["client"][1]).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": port})


def answer_headers(app, client):
    """Sends one request through app and returns the response's headers."""
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": "/", "headers": [], "client": client}
    asyncio.run(app(scope, receive, send))
    return dict(sent[0]["headers"])


def test_a_young_connection_stays_open():
    clock = FakeClock()
    app = ConnectionAgeMiddleware(echo_client, max_age_seconds=30, clock=clock)
    assert b"connection" not in answer_headers(app, ("10.0.0.1", 5000))
    clock.now += 29
    assert b"connection" not in answer_headers(app, ("10.0.0.1", 5000))


def test_an_old_connection_is_told_to_close_once():
    clock = FakeClock()
    app = ConnectionAgeMiddleware(echo_client, max_age_seconds=30, clock=clock)
    answer_headers(app, ("10.0.0.1", 5000))
    clock.now += 31
    assert answer_headers(app, ("10.0.0.1", 5000))[b"connection"] == b"close"
    # A later connection that happens to get the same port is a new one.
    assert b"connection" not in answer_headers(app, ("10.0.0.1", 5000))


def test_each_connection_has_its_own_age():
    clock = FakeClock()
    app = ConnectionAgeMiddleware(echo_client, max_age_seconds=30, clock=clock)
    answer_headers(app, ("10.0.0.1", 5000))
    clock.now += 20
    answer_headers(app, ("10.0.0.1", 5001))
    clock.now += 11
    assert answer_headers(app, ("10.0.0.1", 5000))[b"connection"] == b"close"
    assert b"connection" not in answer_headers(app, ("10.0.0.1", 5001))


def test_connections_that_went_away_are_forgotten():
    clock = FakeClock()
    app = ConnectionAgeMiddleware(echo_client, max_age_seconds=30, clock=clock)
    for port in range(5000, 5100):
        answer_headers(app, ("10.0.0.1", port))
    clock.now += 61
    answer_headers(app, ("10.0.0.2", 6000))
    assert app.connections_tracked() == 1


def test_other_scopes_pass_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    app = ConnectionAgeMiddleware(inner, max_age_seconds=30)
    asyncio.run(app({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_a_real_client_reconnects_after_the_close():
    # Through uvicorn and a real socket: the close header must really end the
    # connection, and the client's next request must come on a new one.
    port = free_port()
    app = ConnectionAgeMiddleware(echo_client, max_age_seconds=0.3)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", http="h11"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    try:
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        ports = []
        closes = []
        for _ in range(4):
            client.request("GET", "/")
            response = client.getresponse()
            ports.append(response.read())
            closes.append(response.getheader("connection"))
            time.sleep(0.2)
        client.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    # Same connection for the first two (0.2 s old), closed on the third
    # (0.4 s old), and the fourth came on a new connection.
    assert ports[0] == ports[1] == ports[2]
    assert closes[2] == "close"
    assert ports[3] != ports[2]
