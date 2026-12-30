#!/usr/bin/env bash
# Runs the Locust load test (loadtest/locustfile.py) inside the cluster as a
# Kubernetes Job, so this computer's network isn't the slow part. Needs a
# cluster from "make up" and the image from "docker compose build loadtest".
#
#   k8s/loadtest.sh USERS MINUTES [SPAWN_RATE]
#
# USERS fake agents (each makes about one call a second) for MINUTES minutes,
# started SPAWN_RATE a second (default 10). While it runs, it notes every 15
# seconds how many gateway copies the autoscaler is running. At the end it
# prints Locust's numbers, the most copies seen, and the gateway's own p99
# from Prometheus, and keeps the whole log in .tools/loadtest/.
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"

NAMESPACE=toolgate
CLUSTER=toolgate
JOB=loadtest
IMAGE=toolgate/loadtest:dev
KEYS_SECRET=loadtest-keys
PYTHON=${PYTHON:-.venv/bin/python}
ADMIN_PORT=${ADMIN_PORT:-18090}
PROMETHEUS_PORT=${PROMETHEUS_PORT:-19090}
RESULTS=.tools/loadtest
FRONT_DOOR_URL=${TOOLGATE_URL:-http://localhost:8080/mcp}

usage() {
  echo "usage: k8s/loadtest.sh USERS MINUTES [SPAWN_RATE]" >&2
  exit 2
}
whole_number() {
  [[ $1 =~ ^[1-9][0-9]*$ ]]
}
if [ $# -lt 2 ] || [ $# -gt 3 ]; then
  usage
fi
USERS=$1
MINUTES=$2
SPAWN_RATE=${3:-10}
for value in "$USERS" "$MINUTES" "$SPAWN_RATE"; do
  if ! whole_number "$value"; then
    usage
  fi
done
if ! command -v "$PYTHON" >/dev/null; then
  echo "missing $PYTHON: make the Python environment first (see README)" >&2
  exit 1
fi
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "no $IMAGE image: build it with 'docker compose build loadtest'" >&2
  exit 1
fi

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

# kind skips this if the node already has this exact image.
kind load docker-image "$IMAGE" --name "$CLUSTER" >/dev/null

if ! kubectl --namespace "$NAMESPACE" get secret "$KEYS_SECRET" >/dev/null 2>&1; then
  echo "== adding the load test's agents through admin-api"
  if [ -z "${ADMIN_TOKEN:-}" ]; then
    ADMIN_TOKEN=$(grep -E '^ADMIN_TOKEN=.' .env | tail -n 1 | cut -d '=' -f 2-)
  fi
  export ADMIN_TOKEN
  export ADMIN_URL="http://127.0.0.1:$ADMIN_PORT"
  kubectl --namespace "$NAMESPACE" port-forward svc/admin-api "$ADMIN_PORT:8090" >"$WORK/forward.log" 2>&1 &
  forward_pid=$!
  for _ in $(seq 1 30); do
    if curl --silent --fail --output /dev/null --header "Authorization: Bearer $ADMIN_TOKEN" "$ADMIN_URL/agents"; then
      break
    fi
    sleep 1
  done
  "$PYTHON" scripts/seed_agents.py k8s/loadtest-agents.yaml >"$WORK/keys.env"
  kill "$forward_pid"
  wait "$forward_pid" 2>/dev/null || true
  forward_pid=""
  analyst_key=$(grep -E '^TOOLGATE_LOAD_ANALYST_KEY=' "$WORK/keys.env" | cut -d '=' -f 2- || true)
  reader_key=$(grep -E '^TOOLGATE_LOAD_READER_KEY=' "$WORK/keys.env" | cut -d '=' -f 2- || true)
  if [ -z "$analyst_key" ] || [ -z "$reader_key" ]; then
    echo "the load test's agents already have keys, but the $KEYS_SECRET Secret is gone." >&2
    echo "Turn their keys off with admin-api (DELETE /keys/<id>) and run this again." >&2
    exit 1
  fi
  # Keys go to the Secret through a file readable only by you, never on a
  # command line.
  {
    echo "LOAD_ANALYST_KEY=$analyst_key"
    echo "LOAD_READER_KEY=$reader_key"
  } >"$WORK/secret.env"
  kubectl create secret generic "$KEYS_SECRET" --namespace "$NAMESPACE" --from-env-file="$WORK/secret.env" \
    --dry-run=client --output yaml | kubectl apply -f - >/dev/null
  # The gateway reads new keys every 10 seconds (TOOLGATE_RULES_REFRESH_SECONDS),
  # so a test started at once would begin with calls refused as bad keys.
  # Wait until every gateway copy knows them: each must answer 200 several
  # times in a row, since the front door picks a copy per connection.
  echo "== waiting for the gateway to know the new keys"
  known=0
  for _ in $(seq 1 60); do
    status=$(curl --silent --output /dev/null --write-out '%{http_code}' "$FRONT_DOOR_URL" \
      --header "Authorization: Bearer $analyst_key" --header "Content-Type: application/json" \
      --header "Accept: application/json, text/event-stream" --header "MCP-Protocol-Version: 2026-07-28" \
      --header "Mcp-Method: tools/list" \
      --data '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}' || true)
    if [ "$status" = "200" ]; then
      known=$((known + 1))
      if [ "$known" -ge 10 ]; then
        break
      fi
    else
      known=0
      sleep 1
    fi
  done
  if [ "$known" -lt 10 ]; then
    echo "the gateway still refuses the new keys after a minute" >&2
    exit 1
  fi
fi

kubectl --namespace "$NAMESPACE" delete job "$JOB" --ignore-not-found --wait=true >/dev/null

echo "== $USERS agents for $MINUTES minutes, started $SPAWN_RATE a second"
kubectl apply -f - >/dev/null <<YAML
apiVersion: batch/v1
kind: Job
metadata:
  name: $JOB
  namespace: $NAMESPACE
  labels:
    app: $JOB
spec:
  # A failed load test is looked at, not run again on its own.
  backoffLimit: 0
  template:
    metadata:
      labels:
        app: $JOB
    spec:
      restartPolicy: Never
      enableServiceLinks: false
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        runAsGroup: 10001
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: locust
          image: $IMAGE
          imagePullPolicy: Never
          # One Locust process uses at most one CPU.
          resources:
            requests: {cpu: 500m, memory: 256Mi}
            limits: {cpu: "1", memory: 512Mi}
          args:
            - --headless
            - --host=http://gateway:8000
            - --users=$USERS
            - --spawn-rate=$SPAWN_RATE
            - --run-time=${MINUTES}m
            # Count only from when every agent is running, so the ramp-up
            # doesn't pull the numbers down.
            - --reset-stats
            - --only-summary
            # Let calls already sent finish when the time is up.
            - --stop-timeout=10
          env:
            - name: LOAD_ANALYST_KEY
              valueFrom:
                secretKeyRef: {name: $KEYS_SECRET, key: LOAD_ANALYST_KEY}
            - name: LOAD_READER_KEY
              valueFrom:
                secretKeyRef: {name: $KEYS_SECRET, key: LOAD_READER_KEY}
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
          volumeMounts:
            - name: tmp
              mountPath: /tmp
      volumes:
        - name: tmp
          emptyDir: {}
YAML

started=$(date +%s)
most_copies=0
echo "time   gateway copies (ready/wanted)   gateway CPU (share of request)"
while true; do
  succeeded=$(kubectl --namespace "$NAMESPACE" get job "$JOB" --output jsonpath='{.status.succeeded}')
  failed=$(kubectl --namespace "$NAMESPACE" get job "$JOB" --output jsonpath='{.status.failed}')
  if [ "${succeeded:-0}" -ge 1 ] || [ "${failed:-0}" -ge 1 ]; then
    break
  fi
  ready=$(kubectl --namespace "$NAMESPACE" get deployment gateway --output jsonpath='{.status.readyReplicas}')
  wanted=$(kubectl --namespace "$NAMESPACE" get deployment gateway --output jsonpath='{.spec.replicas}')
  cpu=$(kubectl --namespace "$NAMESPACE" get hpa gateway --output jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null || true)
  if [ "${ready:-0}" -gt "$most_copies" ]; then
    most_copies=${ready:-0}
  fi
  printf '%4ss   %s/%s                             %s%%\n' "$(($(date +%s) - started))" "${ready:-0}" "${wanted:-0}" "${cpu:-?}"
  sleep 15
done
ended=$(date +%s)

mkdir -p "$RESULTS"
log="$RESULTS/$(date +%Y%m%d-%H%M%S)-${USERS}users.log"
kubectl --namespace "$NAMESPACE" logs "job/$JOB" >"$log"
summary=$(grep '^LOADTEST_SUMMARY ' "$log" | tail -n 1 | cut -d ' ' -f 2- || true)
if [ -z "$summary" ]; then
  echo "the load test ended without a summary; see $log" >&2
  tail -n 20 "$log" >&2
  exit 1
fi

# The gateway's own p99 over the test, from its histogram: the time from the
# gateway receiving a call to answering it. Locust's p99 also includes the
# network between Locust and the gateway.
kubectl --namespace monitoring port-forward svc/monitoring-kube-prometheus-prometheus "$PROMETHEUS_PORT:9090" >"$WORK/prometheus.log" 2>&1 &
forward_pid=$!
sleep 3
window=$((ended - started))
gateway_p99=$(curl --silent --get "http://127.0.0.1:$PROMETHEUS_PORT/api/v1/query" \
  --data-urlencode "query=histogram_quantile(0.99, sum by (le) (increase(toolgate_tool_call_duration_seconds_bucket[${window}s])))" \
  | "$PYTHON" -c 'import json, sys
result = json.load(sys.stdin)["data"]["result"]
print(round(float(result[0]["value"][1]) * 1000) if result else "?")' || echo "?")

echo "== result (full log: $log)"
"$PYTHON" - "$summary" <<'PYTHON_END'
import json
import sys

summary = json.loads(sys.argv[1])
print(f"agents: {summary['users']}")
print(f"calls: {summary['requests']}, failed: {summary['failed']}")
print(f"calls per second: {summary['calls_per_second']}")
print(f"Locust p50: {summary['p50_ms']} ms, p99: {summary['p99_ms']} ms, slowest: {summary['max_ms']} ms")
# Ramp-up included, unlike the numbers above: what the audit log should have.
print(f"tool calls answered over the whole run: {summary['answered_tool_calls']}")
for failure, count in summary["failures"].items():
    print(f"  failed {count}x: {failure}")
PYTHON_END
echo "gateway p99 (Prometheus): $gateway_p99 ms"
echo "most gateway copies ready: $most_copies"
