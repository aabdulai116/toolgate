#!/usr/bin/env bash
# Checks a running ToolGate cluster from the outside, the way an agent sees it:
# an allowed call works, a call the agent isn't allowed is refused, and a
# wrong key is turned away. Then it asks Prometheus whether it collects
# ToolGate's numbers, counted those calls and loaded both alerts. CI runs this
# after k8s/up.sh; you can too.
#
# It loads policy.yaml's agents through admin-api first. On a fresh cluster
# that makes new keys. They are never shown; they are kept in
# .tools/cluster-keys.env (readable only by you; git ignores .tools/) for
# later runs and for your own calls. "make down" makes them useless.
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"

NAMESPACE=toolgate
PYTHON=${PYTHON:-.venv/bin/python}
TOOLGATE_URL=${TOOLGATE_URL:-http://localhost:8080/mcp}
export TOOLGATE_URL
ADMIN_PORT=${ADMIN_PORT:-18090}
PROMETHEUS_PORT=${PROMETHEUS_PORT:-19090}
KEYS_FILE=.tools/cluster-keys.env
if ! command -v "$PYTHON" >/dev/null; then
  echo "missing $PYTHON: make the Python environment first (python3 -m venv .venv; .venv/bin/pip install -r requirements-dev.txt; see README)" >&2
  exit 1
fi

if [ -z "${ADMIN_TOKEN:-}" ]; then
  ADMIN_TOKEN=$(grep -E '^ADMIN_TOKEN=.' .env | tail -n 1 | cut -d '=' -f 2-)
fi
export ADMIN_TOKEN
export ADMIN_URL="http://127.0.0.1:$ADMIN_PORT"

WORK=$(mktemp -d)
chmod 700 "$WORK"
forward_pid=""
prometheus_pid=""
cleanup() {
  for pid in $forward_pid $prometheus_pid; do
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
  rm -rf "$WORK"
}
trap cleanup EXIT

failures=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; failures=$((failures + 1)); }

echo "== loading agents through admin-api"
# admin-api has no route from outside the cluster, so it is reached the same
# way as in the README: a port-forward to 127.0.0.1 only.
kubectl --namespace "$NAMESPACE" port-forward svc/admin-api "$ADMIN_PORT:8090" >"$WORK/forward.log" 2>&1 &
forward_pid=$!
# Health is on admin-api's management port, which isn't forwarded, so this
# waits for a real answer from the admin API itself.
for _ in $(seq 1 30); do
  if curl --silent --fail --output /dev/null --header "Authorization: Bearer $ADMIN_TOKEN" "$ADMIN_URL/agents"; then
    break
  fi
  sleep 1
done
"$PYTHON" scripts/seed_agents.py >"$WORK/keys.env"
if [ -s "$WORK/keys.env" ]; then
  mkdir -p .tools
  install -m 600 "$WORK/keys.env" "$KEYS_FILE"
  echo "keys saved in $KEYS_FILE"
fi
reader_key=""
if [ -f "$KEYS_FILE" ]; then
  reader_key=$(grep -E '^TOOLGATE_READER_KEY=' "$KEYS_FILE" | cut -d '=' -f 2- || true)
fi
if [ -z "$reader_key" ]; then
  echo "the reader already has a key, but it isn't in $KEYS_FILE. Run 'make down' and 'make up' for a fresh cluster." >&2
  exit 1
fi

echo "== calling tools through $TOOLGATE_URL as the reader"
# The gateway reloads agents and rules every 10 seconds, so a key made just
# now can take that long to be accepted.
output=""
for _ in $(seq 1 15); do
  if output=$(TOOLGATE_KEY="$reader_key" "$PYTHON" gateway/demo_agent.py 2>&1); then
    break
  fi
  sleep 2
done
echo "$output"

tools_line=$(echo "$output" | grep '^tools I can see:' || true)
if echo "$tools_line" | grep -q 'notes_read' && ! echo "$tools_line" | grep -q 'sql_'; then
  pass "the reader sees the notes tools and no sql tools"
else
  fail "the reader's tool list is wrong: $tools_line"
fi
if echo "$output" | grep -q '^notes_search: ok'; then
  pass "an allowed call (notes_search) works"
else
  fail "the allowed call notes_search didn't work"
fi
if echo "$output" | grep -q '^sql_query: *error'; then
  pass "a blocked call (sql_query) is refused"
else
  fail "the blocked call sql_query wasn't refused"
fi

echo "== calling with a wrong key"
if wrong=$(TOOLGATE_KEY=tg_not_a_real_key "$PYTHON" gateway/demo_agent.py 2>&1); then
  fail "a wrong key was accepted: $wrong"
elif echo "$wrong" | grep -q 'refused'; then
  pass "a wrong key is refused"
else
  fail "a wrong key failed in an unexpected way: $wrong"
fi

echo "== asking Prometheus"
# Mistakes here fail silently: a ServiceMonitor without the right release
# label, or pointing at the wrong port or path, just means no numbers and
# alerts that can never fire. So the numbers are checked, not just installed.
kubectl --namespace monitoring port-forward svc/monitoring-kube-prometheus-prometheus "$PROMETHEUS_PORT:9090" \
  >"$WORK/prometheus-forward.log" 2>&1 &
prometheus_pid=$!
# Prometheus collects every 15 seconds; give it a few rounds.
if "$PYTHON" - "http://127.0.0.1:$PROMETHEUS_PORT" >"$WORK/prometheus.log" 2>&1 <<'PYTHON_END'
import json
import sys
import time
import urllib.parse
import urllib.request

base = sys.argv[1]
# Every 2 seconds for up to 2 minutes.
ATTEMPTS = 60


def ask(path, query=None):
    url = base + path
    if query is not None:
        url = url + "?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.load(response)["data"]


def missing_things():
    missing = []
    healthy_jobs = set()
    for target in ask("/api/v1/targets?state=active")["activeTargets"]:
        if target["labels"].get("namespace") == "toolgate" and target["health"] == "up":
            healthy_jobs.add(target["labels"].get("job"))
    for job in ["gateway", "admin-api", "audit-service", "tickets"]:
        if job not in healthy_jobs:
            missing.append(f"no healthy {job} target")
    alerts = set()
    for group in ask("/api/v1/rules")["groups"]:
        for rule in group["rules"]:
            alerts.add(rule["name"])
    for alert in ["ToolGateSlowCalls", "ToolGateFailingCalls", "ToolGateAuditBacklog"]:
        if alert not in alerts:
            missing.append(f"alert {alert} not loaded")
    # The calls this script just made, as the gateway counted them.
    expected = {
        'toolgate_tool_calls_total{agent="reader", tool="notes_search", outcome="allowed"}': "allowed call",
        'toolgate_blocked_calls_total{reason="not_permitted"}': "not permitted call",
        'toolgate_blocked_calls_total{reason="bad_key"}': "wrong key",
    }
    for query, what in expected.items():
        if len(ask("/api/v1/query", "sum(" + query + ")")["result"]) == 0:
            missing.append(f"the {what} wasn't counted ({query})")
    return missing


missing = ["Prometheus didn't answer"]
for attempt in range(ATTEMPTS):
    try:
        missing = missing_things()
    except OSError as error:
        missing = [f"Prometheus didn't answer: {error}"]
    if not missing:
        break
    time.sleep(2)
for line in missing:
    print(line)
sys.exit(1 if missing else 0)
PYTHON_END
then
  pass "Prometheus collects from the gateway, admin-api, audit-service and tickets, counted the calls above and has all three alerts"
else
  cat "$WORK/prometheus.log"
  fail "Prometheus is missing ToolGate's numbers or alerts"
fi

if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all checks passed"
