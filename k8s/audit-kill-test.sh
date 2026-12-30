#!/usr/bin/env bash
# The Step 12 crash test. Runs the load test, stops audit-service in the
# middle of it, and then checks that the audit log has exactly one row for
# every tool call the load test got an answer to: no gaps, no doubles.
#
#   k8s/audit-kill-test.sh delete|kill [USERS] [MINUTES]
#
# delete: deletes the audit-service pod at once (no grace period), as the PRD
#   asks. Kubernetes starts a new pod with a new name, so it is a new member
#   of the consumer group and must claim what the old pod left pending.
# kill: kills the Java process with SIGKILL, so it can't finish or
#   acknowledge the batch it is on. Kubernetes restarts the container in the
#   same pod, under the same consumer name, so it reads its own pending list.
#
# USERS (default 50) agents for MINUTES (default 3) minutes. Needs a cluster
# from "make up" and the load test image (see k8s/loadtest.sh).
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"

NAMESPACE=toolgate
NODE=toolgate-control-plane
# Long enough that the load test has ramped up and audit-service is busy.
STOP_AFTER_SECONDS=60
RESULTS=.tools/audit-kill-test

usage() {
  echo "usage: k8s/audit-kill-test.sh delete|kill [USERS] [MINUTES]" >&2
  exit 2
}
if [ $# -lt 1 ] || [ $# -gt 3 ]; then
  usage
fi
MODE=$1
USERS=${2:-50}
MINUTES=${3:-3}
if [ "$MODE" != "delete" ] && [ "$MODE" != "kill" ]; then
  usage
fi
for value in "$USERS" "$MINUTES"; do
  if ! [[ $value =~ ^[1-9][0-9]*$ ]]; then
    usage
  fi
done

run_kubectl() {
  kubectl --namespace "$NAMESPACE" "$@"
}
rows() {
  run_kubectl exec postgres-0 -- psql -U postgres -d toolgate -tAc \
    "SELECT count(*) FROM audit.audit_log WHERE agent IN ('load-analyst', 'load-reader')"
}
doubles() {
  run_kubectl exec postgres-0 -- psql -U postgres -d toolgate -tAc \
    "SELECT count(*) - count(DISTINCT call_id) FROM audit.audit_log"
}
redis_cli() {
  # REDISCLI_AUTH is set in the Redis container, so the password never goes
  # on a command line.
  run_kubectl exec redis-0 -- redis-cli "$@"
}
backlog() {
  redis_cli XLEN audit
}
pending() {
  redis_cli XPENDING audit audit-service | head -n 1
}
audit_pod() {
  run_kubectl get pods --selector app=audit-service --field-selector status.phase=Running --output name | head -n 1
}

mkdir -p "$RESULTS"
log="$RESULTS/$(date +%Y%m%d-%H%M%S)-$MODE.log"

if [ "$(backlog)" != "0" ]; then
  echo "the audit stream isn't empty before the test; wait for audit-service to catch up" >&2
  exit 1
fi
before=$(rows)
echo "rows for the load test's agents before: $before"

k8s/loadtest.sh "$USERS" "$MINUTES" >"$log" 2>&1 &
load_pid=$!
sleep "$STOP_AFTER_SECONDS"

pod=$(audit_pod)
echo "$(date +%T) backlog before stopping audit-service: $(backlog)"
if [ "$MODE" = "delete" ]; then
  echo "$(date +%T) deleting $pod with no grace period"
  run_kubectl delete "$pod" --grace-period=0 --force --wait=false 2>/dev/null
else
  # The container's main process, as the node sees it. SIGKILL can't be
  # caught, so nothing in Spring gets to run.
  container=$(run_kubectl get "$pod" --output jsonpath='{.status.containerStatuses[0].containerID}')
  container=${container#containerd://}
  pid=$(docker exec "$NODE" crictl inspect --output go-template --template '{{.info.pid}}' "$container")
  echo "$(date +%T) killing the Java process of $pod (pid $pid on the node) with SIGKILL"
  docker exec "$NODE" kill -KILL "$pid"
fi

while kill -0 "$load_pid" 2>/dev/null; do
  echo "$(date +%T) backlog $(backlog), pending $(pending)"
  sleep 10
done
if ! wait "$load_pid"; then
  cat "$log"
  echo "the load test failed" >&2
  exit 1
fi

echo "waiting for audit-service to save what is left"
for _ in $(seq 1 60); do
  if [ "$(backlog)" = "0" ]; then
    break
  fi
  sleep 2
done

answered=$(grep -E '^tool calls answered over the whole run: ' "$log" | grep -oE '[0-9]+$')
after=$(rows)
added=$((after - before))
grep -E '^(calls|Locust p50|  failed)' "$log" || true
pod=$(audit_pod)
# shellcheck disable=SC2016 # $MANAGEMENT_PORT is the container's, not ours.
claimed=$(run_kubectl exec "${pod#pod/}" -- sh -c 'wget -q -O - "http://127.0.0.1:$MANAGEMENT_PORT/actuator/prometheus"' \
  | grep -E '^toolgate_audit_claimed_total ' | grep -oE '[0-9.]+$' || echo "?")
restarts=$(run_kubectl get "$pod" --output jsonpath='{.status.containerStatuses[0].restartCount}')

echo "tool calls answered: $answered"
echo "audit rows added:    $added"
echo "doubles (same call_id twice): $(doubles)"
echo "left in the stream:  $(backlog)"
echo "left pending:        $(pending)"
echo "events claimed by $pod since it started: $claimed (container restarts: $restarts)"
if [ "$added" = "$answered" ] && [ "$(backlog)" = "0" ] && [ "$(pending)" = "0" ]; then
  echo "PASS  one audit row for every call, nothing left behind"
else
  echo "FAIL  the audit log doesn't match the calls"
  exit 1
fi
