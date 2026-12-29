#!/usr/bin/env bash
# Upgrades the gateway while the load test runs, to check that a rolling
# update loses no calls.
#
#   k8s/upgrade-under-load.sh [USERS] [MINUTES]
#
# Starts k8s/loadtest.sh (default 50 agents for 4 minutes). After a minute it
# rebuilds the gateway image with a new label, so the image gets a new ID
# while its code stays the same, and runs k8s/up.sh, which loads it and runs
# "helm upgrade". Kubernetes then replaces the gateway copies a few at a
# time. The load test's failed-call count is the answer.
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"

USERS=${1:-50}
MINUTES=${2:-4}
UPGRADE_AFTER_SECONDS=60

log=$(mktemp)
trap 'rm -f "$log"' EXIT

k8s/loadtest.sh "$USERS" "$MINUTES" >"$log" 2>&1 &
loadtest_pid=$!

sleep "$UPGRADE_AFTER_SECONDS"
old_pods=$(kubectl --namespace toolgate get pods -l app=gateway --output name | sort | tr '\n' ' ')
echo "== $(date +%H:%M:%S) upgrading the gateway; copies now: $old_pods"
docker build --quiet --label "toolgate.rebuilt=$(date +%s)" --tag toolgate/gateway:dev --file gateway/Dockerfile . >/dev/null
k8s/up.sh >/dev/null
kubectl --namespace toolgate rollout status deployment/gateway --timeout=300s
# Old copies are still listed while they finish their calls and shut down,
# so wait for them to be gone before checking that all were replaced.
# shellcheck disable=SC2086 # one argument per pod
kubectl --namespace toolgate wait --for=delete $old_pods --timeout=60s >/dev/null 2>&1 || true
new_pods=$(kubectl --namespace toolgate get pods -l app=gateway --output name | sort | tr '\n' ' ')
echo "== $(date +%H:%M:%S) upgrade done; copies now: $new_pods"
for pod in $old_pods; do
  if [[ " $new_pods " == *" $pod "* ]]; then
    echo "$pod was not replaced, so this didn't test an upgrade" >&2
    wait "$loadtest_pid" || true
    exit 1
  fi
done

wait "$loadtest_pid"
sed -n '/^== result/,$p' "$log"
