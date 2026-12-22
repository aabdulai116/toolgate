import httpx2
import pytest

import notes_server
from http_settings import listen_host, transport_security

pytestmark = pytest.mark.anyio

# A complete 2026-07-28 request: that version wants the protocol version and
# client capabilities inside every request.
LIST_TOOLS = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/list",
    "params": {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    },
}
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2026-07-28",
    "Mcp-Method": "tools/list",
}


def test_listens_on_localhost_unless_told_otherwise(monkeypatch):
    monkeypatch.delenv("HOST", raising=False)
    assert listen_host() == "127.0.0.1"
    monkeypatch.setenv("HOST", "0.0.0.0")
    assert listen_host() == "0.0.0.0"


def test_host_check_is_always_on(monkeypatch):
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    settings = transport_security()
    assert settings.enable_dns_rebinding_protection is True
    assert settings.allowed_hosts == ["127.0.0.1:*", "localhost:*", "[::1]:*"]


def test_allowed_hosts_adds_service_names(monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", " notes , ,sql")
    assert transport_security().allowed_hosts[-2:] == ["notes:*", "sql:*"]


async def post_with_host(host):
    app = notes_server.mcp.streamable_http_app(transport_security=transport_security())
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url=f"http://{host}") as http:
            return await http.post("/mcp", json=LIST_TOOLS, headers=HEADERS)


async def test_service_name_is_refused_unless_allowed(monkeypatch):
    # This is what the gateway sends inside Docker Compose.
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    refused = await post_with_host("notes:8001")
    assert refused.status_code == 421

    monkeypatch.setenv("ALLOWED_HOSTS", "notes")
    accepted = await post_with_host("notes:8001")
    assert accepted.status_code == 200
    assert "notes_search" not in accepted.text  # the server's own names, no prefix
    assert '"search"' in accepted.text


async def test_unknown_host_is_refused_even_when_listening_everywhere(monkeypatch):
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("ALLOWED_HOSTS", "notes")
    response = await post_with_host("evil.example:8001")
    assert response.status_code == 421
