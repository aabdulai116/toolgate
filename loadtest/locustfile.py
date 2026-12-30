"""ToolGate's load test: many fake agents calling tools through the gateway.

Two kinds of agent, each with its own key (see k8s/loadtest.sh):

- Analysts (9 in 10) list their tools now and then and call all six in a loop.
- Readers (1 in 10) may use only the notes tools. Now and then they try
  sql_query, which the gateway must refuse.

Each fake agent waits 0.5 to 1.5 seconds between calls, so N agents make
about N calls a second. Run headless (no web page) inside the cluster:

    locust -f locustfile.py --headless --host http://gateway:8000 --users 50 ...

A call counts as failed if it didn't work as it should: an allowed call that
errored, or a call that should be refused that wasn't. Refused calls that
were meant to be refused count as successes.
"""

import itertools
import json
import os
import random

import mcp_calls
from locust import HttpUser, between, events, task

ANALYST_TOOLS = frozenset(
    {
        "notes_search",
        "notes_read",
        "sql_list_tables",
        "sql_query",
        "tickets_search",
        "tickets_get",
    }
)
READER_TOOLS = frozenset({"notes_search", "notes_read"})

SEARCH_WORDS = ["deploy", "password", "invoice", "outage", "refund", "login", "backup", "release"]
NOTE_NAMES = ["glossary", "deploy-process", "on-call"]
# Read only, as sql-server requires, on the sample shop tables (db/shop.sql).
QUERIES = [
    "SELECT count(*) FROM customers",
    "SELECT id, quantity FROM orders ORDER BY quantity DESC LIMIT 5",
    "SELECT name, price_cents FROM products WHERE price_cents < 5000 ORDER BY price_cents LIMIT 10",
]

request_ids = itertools.count(1)

# Without a timeout, a call sent to a gateway copy that was killed waits
# until the network gives up (135 seconds in one run). The gateway's own
# limit for a tool call is 10 seconds, so 30 is plenty for a working one.
CALL_TIMEOUT_SECONDS = 30

# Every tool call the gateway answered over the whole run, ramp-up included.
# Locust's own numbers start again after the ramp-up (--reset-stats), so they
# can't be compared with the audit log, which must have one row per call
# (the Step 12 done check). A call with no answer at all isn't counted here:
# it may or may not have reached the gateway. Locust's agents take turns on
# one thread (gevent), so adding to it needs no lock.
answered_tool_call_total = 0


def count_answered_tool_call():
    global answered_tool_call_total
    answered_tool_call_total = answered_tool_call_total + 1


class McpAgent(HttpUser):
    abstract = True
    wait_time = between(0.5, 1.5)
    key = ""
    # The tools this kind of agent should see. Each subclass sets its own.
    tools: frozenset[str] = frozenset()

    def list_tools(self):
        body = mcp_calls.list_tools_body(next(request_ids))
        headers = mcp_calls.headers(self.key, "tools/list")
        with self.client.post(
            "/mcp", data=body, headers=headers, name="tools/list", catch_response=True, timeout=CALL_TIMEOUT_SECONDS
        ) as response:
            verdict = mcp_calls.judge_tool_list(response.status_code, response.text, self.tools)
            self.report(response, verdict)

    def call(self, tool_name, arguments, should_be_refused=False):
        body = mcp_calls.call_tool_body(next(request_ids), tool_name, arguments)
        headers = mcp_calls.headers(self.key, "tools/call", tool_name)
        if should_be_refused:
            label = "refused " + tool_name
        else:
            label = tool_name
        with self.client.post(
            "/mcp", data=body, headers=headers, name=label, catch_response=True, timeout=CALL_TIMEOUT_SECONDS
        ) as response:
            if response.status_code != 0:
                count_answered_tool_call()
            if should_be_refused:
                verdict = mcp_calls.judge_refused_call(response.status_code, response.text)
            else:
                verdict = mcp_calls.judge_allowed_call(response.status_code, response.text)
            self.report(response, verdict)

    def report(self, response, verdict):
        if verdict.ok:
            response.success()
            return
        reason = verdict.reason
        # No HTTP answer at all (status 0): say what went wrong instead, for
        # example a refused or reset connection, or the timeout above.
        if response.status_code == 0 and response.error is not None:
            reason = "no answer: " + mcp_calls.short_error(response.error)
        response.failure(reason)


class Analyst(McpAgent):
    weight = 9
    tools = ANALYST_TOOLS

    def on_start(self):
        self.key = os.environ["LOAD_ANALYST_KEY"]
        self.list_tools()

    @task(1)
    def look_at_tools(self):
        self.list_tools()

    @task(3)
    def search_notes(self):
        self.call("notes_search", {"query": random.choice(SEARCH_WORDS)})

    @task(2)
    def read_note(self):
        self.call("notes_read", {"name": random.choice(NOTE_NAMES)})

    @task(1)
    def list_tables(self):
        self.call("sql_list_tables", {})

    @task(2)
    def query(self):
        self.call("sql_query", {"sql": random.choice(QUERIES)})

    @task(2)
    def search_tickets(self):
        self.call("tickets_search", {"query": random.choice(SEARCH_WORDS)})

    @task(2)
    def get_ticket(self):
        self.call("tickets_get", {"id": f"T-{random.randint(1001, 1030)}"})


class Reader(McpAgent):
    weight = 1
    tools = READER_TOOLS

    def on_start(self):
        self.key = os.environ["LOAD_READER_KEY"]
        self.list_tools()

    @task(3)
    def search_notes(self):
        self.call("notes_search", {"query": random.choice(SEARCH_WORDS)})

    @task(1)
    def try_a_hidden_tool(self):
        self.call("sql_query", {"sql": "SELECT 1"}, should_be_refused=True)


@events.quitting.add_listener
def print_summary(environment, **kwargs):
    # One JSON line, so k8s/loadtest.sh can read the result from the logs.
    # With --reset-stats the numbers start once every agent is running, so
    # the ramp-up doesn't pull the averages down.
    total = environment.stats.total
    failures = {}
    for error in environment.stats.errors.values():
        failures[f"{error.name}: {error.error}"] = error.occurrences
    summary = {
        # The number asked for: by the time this runs, the agents have stopped.
        "users": environment.parsed_options.num_users,
        "requests": total.num_requests,
        "failed": total.num_failures,
        "calls_per_second": round(total.total_rps, 1),
        "p50_ms": total.get_response_time_percentile(0.50),
        "p99_ms": total.get_response_time_percentile(0.99),
        "max_ms": round(total.max_response_time),
        "answered_tool_calls": answered_tool_call_total,
        "failures": failures,
    }
    print("LOADTEST_SUMMARY " + json.dumps(summary), flush=True)
