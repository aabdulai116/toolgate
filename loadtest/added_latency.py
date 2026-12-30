"""Measures how much time the gateway adds to a tool call.

Run inside the cluster (k8s/added-latency.sh does that). It makes the same
notes search call, one at a time, straight to notes-server and through the
gateway, taking turns so both see the same conditions, and prints the
percentiles of each and the difference.

Only the Python standard library, so it runs in the load test image without
Locust.
"""

import json
import os
import sys
import time
import urllib.request

import mcp_calls

CALLS = int(os.environ.get("CALLS", "500"))
NOTES_URL = "http://notes:8001/mcp"
GATEWAY_URL = "http://gateway:8000/mcp"


def one_call(url: str, tool_name: str, key: str | None, request_id: int) -> float:
    body = mcp_calls.call_tool_body(request_id, tool_name, {"query": "deploy"})
    headers = mcp_calls.headers(key or "", "tools/call", tool_name)
    if key is None:
        del headers["Authorization"]
    request = urllib.request.Request(url, data=body.encode(), headers=headers, method="POST")
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=30) as response:
        text = response.read().decode()
        status = response.status
    took = time.perf_counter() - started
    verdict = mcp_calls.judge_allowed_call(status, text)
    if not verdict.ok:
        raise SystemExit(f"{url} answered badly: {verdict.reason}")
    return took


def percentile(sorted_times: list[float], share: float) -> float:
    index = round(share * (len(sorted_times) - 1))
    return sorted_times[index] * 1000


def main() -> None:
    key = os.environ.get("LOAD_ANALYST_KEY", "")
    if not key:
        raise SystemExit("set LOAD_ANALYST_KEY")
    direct = []
    through_gateway = []
    # A few calls first, so both paths have warmed up.
    for request_id in range(1, 21):
        one_call(NOTES_URL, "search", None, request_id)
        one_call(GATEWAY_URL, "notes_search", key, request_id)
    for request_id in range(1, CALLS + 1):
        direct.append(one_call(NOTES_URL, "search", None, request_id))
        through_gateway.append(one_call(GATEWAY_URL, "notes_search", key, request_id))
    direct.sort()
    through_gateway.sort()
    summary = {"calls_each": CALLS}
    for name, share in (("p50", 0.5), ("p99", 0.99)):
        straight = percentile(direct, share)
        gateway = percentile(through_gateway, share)
        summary[f"direct_{name}_ms"] = round(straight, 1)
        summary[f"gateway_{name}_ms"] = round(gateway, 1)
        summary[f"added_{name}_ms"] = round(gateway - straight, 1)
    print("ADDED_LATENCY " + json.dumps(summary))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
