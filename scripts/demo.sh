#!/usr/bin/env bash
# The README's demo, scene by scene, on the kind cluster (`make up` first).
# It waits for Enter between scenes so the recording can follow at its own
# pace; DEMO_AUTO=1 runs straight through, for a rehearsal.
#
#   scripts/demo.sh [AGENTS=100] [MINUTES=3]
#
# Needs .env and the keys k8s/check.sh saved in .tools/cluster-keys.env.
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"

AGENTS=${1:-100}
MINUTES=${2:-3}
NAMESPACE=toolgate
FRONT_DOOR=http://localhost:8080/mcp
GRAFANA_PORT=3000
AUDIT_PORT=18091
WORK=.tools/demo
mkdir -p "$WORK"

if [ ! -f .tools/cluster-keys.env ]; then
  echo "no .tools/cluster-keys.env: run k8s/check.sh once first, it saves the agents' keys there" >&2
  exit 1
fi
set -a
# shellcheck disable=SC1091
. ./.env
# shellcheck disable=SC1091
. .tools/cluster-keys.env
set +a

# Background helpers are stopped however the script ends, so a second run
# finds the ports free.
helpers=()
cleanup() {
  for pid in "${helpers[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT

scene() {
  echo
  printf '\033[1m== %s\033[0m\n' "$1"
}

next() {
  if [ "${DEMO_AUTO:-0}" = 1 ]; then
    return
  fi
  read -r -p "(Enter for the next scene) " _
}

gateway_copies() {
  # Ready copies out of the copies the autoscaler wants, and the gateway's
  # CPU use against its target, as the autoscaler sees them.
  kubectl -n "$NAMESPACE" get hpa gateway --no-headers \
    -o custom-columns='WANTED:.status.desiredReplicas,READY:.status.currentReplicas,CPU:.status.currentMetrics[0].resource.current.averageUtilization' |
    awk '{printf "gateway copies: %s running, %s wanted   CPU: %s%% of request\n", $2, $1, $3}'
}

kubectl -n monitoring port-forward svc/monitoring-grafana "$GRAFANA_PORT:80" >"$WORK/grafana-forward.log" 2>&1 &
helpers+=($!)
kubectl -n "$NAMESPACE" port-forward svc/audit-service "$AUDIT_PORT:8091" >"$WORK/audit-forward.log" 2>&1 &
helpers+=($!)
sleep 2

echo "Grafana: http://localhost:$GRAFANA_PORT  (user admin, the ToolGate dashboard)"
echo "Agents connect to the front door: $FRONT_DOOR"
gateway_copies
next

scene "1-3. The reader agent lists its tools, searches the notes, and tries sql_query"
TOOLGATE_URL=$FRONT_DOOR TOOLGATE_KEY=$TOOLGATE_READER_KEY .venv/bin/python gateway/demo_agent.py
next

scene "3. The audit log has the blocked attempt"
# audit-service saves events a moment after the call.
sleep 1
curl -s "http://127.0.0.1:$AUDIT_PORT/audit?agent=reader&outcome=blocked&limit=1" \
  -H "Authorization: Bearer $AUDIT_TOKEN" | python3 -m json.tool
next

scene "4. $AGENTS agents at once for $MINUTES minutes; watch Grafana and the gateway copies"
k8s/loadtest.sh "$AGENTS" "$MINUTES" 10 >"$WORK/loadtest.log" 2>&1 &
loadtest=$!
helpers+=("$loadtest")
# Enough time for the autoscaler to add copies, with the count printed as it goes.
for _ in $(seq 1 9); do
  sleep 10
  gateway_copies
done
next

scene "5. Delete a gateway copy while the load test runs"
victim=$(kubectl -n "$NAMESPACE" get pods -l app=gateway -o jsonpath='{.items[0].metadata.name}')
kubectl -n "$NAMESPACE" delete pod "$victim" --wait=false
for _ in $(seq 1 3); do
  sleep 5
  gateway_copies
done
echo "waiting for the load test to finish..."
wait "$loadtest" || true
grep -E "^(calls:|calls per second:|Locust p50:|tool calls answered|  failed)" "$WORK/loadtest.log"
echo
echo "Full load test output: $WORK/loadtest.log"
