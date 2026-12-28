"""Send steady tool calls through ToolGate, so the Grafana panels have
something to show (the Step 10 done check).

Every round (4 seconds by default):
  - analyst calls notes_search, sql_query and tickets_search (allowed)
  - reader calls notes_search (allowed) and sql_query (not permitted)
  - every fifth round, a made-up key tries to list tools (bad key)

That is 45 analyst calls a minute, under its limit of 60, and 30 reader calls
a minute, right at its limit, so a few of reader's calls are rate limited.
The keys come from .tools/cluster-keys.env, which k8s/check.sh writes.

Usage:
  .venv/bin/python scripts/traffic.py                 # until Ctrl+C
  .venv/bin/python scripts/traffic.py --minutes 5
"""

import argparse
import asyncio
import os
import time
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

DEFAULT_URL = "http://localhost:8080/mcp"
DEFAULT_KEYS_FILE = Path(__file__).parent.parent / ".tools" / "cluster-keys.env"
KEY_NAMES = ("TOOLGATE_READER_KEY", "TOOLGATE_ANALYST_KEY")
BAD_KEY_EVERY = 5

ANALYST_CALLS = (
    ("notes_search", {"query": "deploy"}),
    ("sql_query", {"sql": "SELECT COUNT(*) AS orders FROM orders"}),
    ("tickets_search", {"query": "vpn"}),
)
READER_CALLS = (
    ("notes_search", {"query": "failover"}),
    ("sql_query", {"sql": "SELECT 1"}),
)


def read_keys(path: Path, environ: dict) -> dict:
    """The two agent keys: from the environment if set, else from the keys file."""
    keys = {}
    for name in KEY_NAMES:
        value = environ.get(name, "")
        if value:
            keys[name] = value
    if len(keys) == len(KEY_NAMES):
        return keys
    if not path.exists():
        raise SystemExit(f"no agent keys: run k8s/check.sh first (it writes {path}), or set {' and '.join(KEY_NAMES)}")
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line:
            continue
        split_at = line.index("=")
        name = line[:split_at].strip()
        value = line[split_at + 1 :].strip()
        if name in KEY_NAMES and name not in keys and value:
            keys[name] = value
    missing = []
    for name in KEY_NAMES:
        if name not in keys:
            missing.append(name)
    if missing:
        raise SystemExit(f"{path} has no {', '.join(missing)}")
    return keys


class Tally:
    def __init__(self):
        self.ok = 0
        self.error = 0
        self.failed_requests = 0

    def summary(self) -> str:
        return f"ok {self.ok}, error answers {self.error}, failed requests {self.failed_requests}"


async def call_each(url: str, key: str, calls, tally: Tally) -> None:
    headers = {"Authorization": f"Bearer {key}"}
    try:
        async with httpx2.AsyncClient(headers=headers, timeout=15) as http:
            async with Client(streamable_http_client(url, http_client=http)) as client:
                for tool_name, arguments in calls:
                    result = await client.call_tool(tool_name, arguments)
                    if result.is_error:
                        tally.error = tally.error + 1
                    else:
                        tally.ok = tally.ok + 1
    # The loop must keep going while the gateway restarts or a tool server is
    # down; those are exactly the moments the dashboard should show.
    except Exception:  # noqa: BLE001
        tally.failed_requests = tally.failed_requests + 1


async def try_bad_key(url: str) -> int:
    headers = {"Authorization": "Bearer tg_made_up_key_for_the_dashboard"}
    async with httpx2.AsyncClient(headers=headers, timeout=15) as http:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        response = await http.post(url, json=body, headers={"Accept": "application/json, text/event-stream"})
        return response.status_code


async def run(url: str, keys: dict, minutes: float, pause: float) -> None:
    started = time.monotonic()
    tally = Tally()
    round_number = 0
    while True:
        if minutes > 0 and time.monotonic() - started > minutes * 60:
            break
        round_number = round_number + 1
        round_started = time.monotonic()
        await call_each(url, keys["TOOLGATE_ANALYST_KEY"], ANALYST_CALLS, tally)
        await call_each(url, keys["TOOLGATE_READER_KEY"], READER_CALLS, tally)
        if round_number % BAD_KEY_EVERY == 0:
            try:
                await try_bad_key(url)
            except Exception:  # noqa: BLE001
                tally.failed_requests = tally.failed_requests + 1
        print(f"round {round_number}: {tally.summary()}", flush=True)
        wait = pause - (time.monotonic() - round_started)
        if wait > 0:
            await asyncio.sleep(wait)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("TOOLGATE_URL", DEFAULT_URL))
    parser.add_argument("--minutes", type=float, default=0, help="stop after this long (default: run until Ctrl+C)")
    parser.add_argument("--pause", type=float, default=4.0, help="seconds per round (default 4)")
    arguments = parser.parse_args()
    keys = read_keys(DEFAULT_KEYS_FILE, dict(os.environ))
    try:
        asyncio.run(run(arguments.url, keys, arguments.minutes, arguments.pause))
    except KeyboardInterrupt:
        print("stopped")


if __name__ == "__main__":
    main()
