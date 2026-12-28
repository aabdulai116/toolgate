#!/usr/bin/env bash
# Checks a running ToolGate cluster from the outside, the way an agent sees it:
# an allowed call works, a call the agent isn't allowed is refused, and a
# wrong key is turned away. CI runs this after k8s/up.sh; you can too.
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
KEYS_FILE=.tools/cluster-keys.env

if [ -z "${ADMIN_TOKEN:-}" ]; then
  ADMIN_TOKEN=$(grep -E '^ADMIN_TOKEN=.' .env | tail -n 1 | cut -d '=' -f 2-)
fi
export ADMIN_TOKEN
export ADMIN_URL="http://127.0.0.1:$ADMIN_PORT"

WORK=$(mktemp -d)
chmod 700 "$WORK"
forward_pid=""
cleanup() {
  if [ -n "$forward_pid" ]; then
    kill "$forward_pid" 2>/dev/null || true
    wait "$forward_pid" 2>/dev/null || true
  fi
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

if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all checks passed"
