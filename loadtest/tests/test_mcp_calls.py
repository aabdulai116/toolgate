import json

import mcp_calls


def reply(result=None, error=None):
    body = {"jsonrpc": "2.0", "id": 1}
    if error is not None:
        body["error"] = error
    else:
        body["result"] = result
    return json.dumps(body)


def text_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def test_call_body_carries_the_required_meta():
    body = json.loads(mcp_calls.call_tool_body(7, "notes_read", {"name": "glossary"}))
    assert body["id"] == 7
    assert body["method"] == "tools/call"
    assert body["params"]["name"] == "notes_read"
    assert body["params"]["arguments"] == {"name": "glossary"}
    assert body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"


def test_headers_name_the_method_and_tool():
    headers = mcp_calls.headers("tg_key", "tools/call", "notes_read")
    assert headers["Authorization"] == "Bearer tg_key"
    assert headers["Mcp-Method"] == "tools/call"
    assert headers["Mcp-Name"] == "notes_read"
    assert "text/event-stream" in headers["Accept"]
    assert "Mcp-Name" not in mcp_calls.headers("tg_key", "tools/list")


def test_allowed_call_that_works_is_a_success():
    assert mcp_calls.judge_allowed_call(200, reply(text_result("found it"))).ok


def test_allowed_call_that_errors_is_a_failure_with_a_short_reason():
    text = "rate limit reached: agent 'load-analyst' may make 60 calls per minute; slow down"
    verdict = mcp_calls.judge_allowed_call(200, reply(text_result(text, is_error=True)))
    assert not verdict.ok
    assert verdict.reason == "tool error: rate limit reached: agent"


def test_http_errors_and_bad_replies_are_failures():
    assert mcp_calls.judge_allowed_call(503, "").reason == "HTTP 503"
    assert mcp_calls.judge_allowed_call(200, "<html>").reason == "reply is not JSON"
    assert mcp_calls.judge_allowed_call(200, "[]").reason == "reply is not a JSON object"
    assert mcp_calls.judge_allowed_call(200, json.dumps({"jsonrpc": "2.0", "id": 1})).reason == "reply has no result"
    error = reply(error={"code": -32602, "message": "bad params"})
    assert mcp_calls.judge_allowed_call(200, error).reason == "JSON-RPC error: bad params"


def test_refused_call_is_a_success_only_when_refused_as_not_permitted():
    refused = text_result("tool 'sql_query' is not permitted for agent 'load-reader'", is_error=True)
    assert mcp_calls.judge_refused_call(200, reply(refused)).ok
    went_through = mcp_calls.judge_refused_call(200, reply(text_result("1 row")))
    assert went_through.reason == "a call that should be refused went through"
    rate_limited = text_result("rate limit reached: agent 'load-reader' may make 30", is_error=True)
    wrong_reason = mcp_calls.judge_refused_call(200, reply(rate_limited))
    assert wrong_reason.reason == "refused for the wrong reason: rate limit reached: agent"


def test_tool_list_must_match_exactly():
    listed = reply({"tools": [{"name": "notes_read"}, {"name": "notes_search"}]})
    assert mcp_calls.judge_tool_list(200, listed, {"notes_read", "notes_search"}).ok
    assert mcp_calls.judge_tool_list(200, listed, {"notes_read"}).reason == "wrong tool list"


def test_connection_errors_get_short_stable_names():
    refused = ConnectionError("HTTPConnectionPool(host='gateway', port=8000): Max retries exceeded (Connection refused)")
    assert mcp_calls.short_error(refused) == "Connection refused"
    reset = ConnectionError("('Connection aborted.', ConnectionResetError(104, 'Connection reset by peer'))")
    assert mcp_calls.short_error(reset) == "Connection reset"
    assert mcp_calls.short_error(ValueError("something else")) == "ValueError"

