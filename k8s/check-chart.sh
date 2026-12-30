#!/usr/bin/env bash
# Checks the Helm chart without a cluster: it lints, it renders with the
# default values, it refuses tool server lists with mistakes, each with its
# own message, and it tests the alert rules with promtool. Runs in CI before
# the cluster starts; you can run it too (Docker must be running).
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"
CHART=charts/toolgate
PYTHON=${PYTHON:-.venv/bin/python}
if ! command -v "$PYTHON" >/dev/null; then
  echo "missing $PYTHON: make the Python environment first (python3 -m venv .venv; .venv/bin/pip install -r requirements-dev.txt; see README)" >&2
  exit 1
fi
# The same Prometheus image the cluster runs (k8s/monitoring-values.yaml).
PROMETHEUS_IMAGE=quay.io/prometheus/prometheus:v3.17.0-distroless@sha256:733d21052814f68f8d65a336342f7f6e946a9c0575cf5a61da8a5f81dec9dba7

failures=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; failures=$((failures + 1)); }

if helm lint --strict "$CHART" >/dev/null; then
  pass "helm lint --strict"
else
  fail "helm lint --strict"
fi

if helm template toolgate "$CHART" --namespace toolgate >/dev/null; then
  pass "renders with the default values"
else
  fail "doesn't render with the default values"
fi

# Inside the project, not /tmp: Colima only shares your home folder with
# Docker, and promtool reads these files from a container.
mkdir -p .tools/tmp
WORK=$(mktemp -d .tools/tmp/check-chart.XXXXXX)
trap 'rm -rf "$WORK"' EXIT

# Each case gives a whole toolServers list in a values file. (--set
# 'toolServers[0].port=0' would replace the whole list with one half-filled
# entry, so it can't test one mistake at a time.) Arguments: a description,
# words the error must contain, and the list as YAML.
expect_refused() {
  local description=$1
  local expected=$2
  local servers=$3
  printf 'toolServers:\n%s\n' "$servers" > "$WORK/values.yaml"
  local output
  if output=$(helm template toolgate "$CHART" --namespace toolgate --values "$WORK/values.yaml" 2>&1); then
    fail "$description: was accepted"
  elif echo "$output" | grep -q -- "$expected"; then
    pass "$description: refused"
  else
    fail "$description: refused, but with an unexpected message: $output"
  fi
}

# One correct entry, to change one field at a time.
server() {
  local name=$1
  local image=$2
  local port=$3
  local runtime=$4
  printf '  - {name: %s, image: %s, port: %s, runtime: %s}' "$name" "$image" "$port" "$runtime"
}

expect_refused "a name with _" "must start with a lowercase letter" "$(server my_notes img 8001 python)"
expect_refused "a name with capitals" "must start with a lowercase letter" "$(server Notes img 8001 python)"
expect_refused "a name ending in -" "must start with a lowercase letter" "$(server notes- img 8001 python)"
expect_refused "a name of 64 characters" "must start with a lowercase letter" "$(server "a$(printf '%063d' 0)" img 8001 python)"
expect_refused "a name used twice" "used more than once" "$(server notes img 8001 python)
$(server notes img 8002 python)"
expect_refused "a name taken by ToolGate" "taken by another part" "$(server postgres img 8001 python)"
expect_refused "the name audit-service" "taken by another part" "$(server audit-service img 8001 python)"
expect_refused "a missing name" "must start with a lowercase letter" "  - {image: img, port: 8001, runtime: python}"
expect_refused "a missing image" "needs an image" "  - {name: notes, port: 8001, runtime: python}"
expect_refused "port 0" "needs a port number" "$(server notes img 0 python)"
expect_refused "port 70000" "needs a port number" "$(server notes img 70000 python)"
expect_refused "a port with decimals" "needs a port number" "$(server notes img 8001.5 python)"
expect_refused "a port that isn't a number" "needs a port number" "$(server notes img http python)"
expect_refused "the metrics port" "it is metricsPort" "$(server notes img 9000 python)"
expect_refused "a missing port" "needs a port number" "  - {name: notes, image: img, runtime: python}"
expect_refused "an unknown runtime" "runtime must be python or spring" "$(server notes img 8001 node)"
expect_refused "an entry that isn't a mapping" "must be a mapping" "  - notes"
# The gateway won't start with no tool servers, so the chart must not install that.
expect_refused "an empty list" "at least one tool server" "  []"

# Settings given with --set, starting with the autoscaler's limits. Kubernetes itself would refuse
# these too, but only halfway through an install, with a less clear message.
expect_refused_setting() {
  local description=$1
  local expected=$2
  shift 2
  local output
  if output=$(helm template toolgate "$CHART" --namespace toolgate "$@" 2>&1); then
    fail "$description: was accepted"
  elif echo "$output" | grep -q -- "$expected"; then
    pass "$description: refused"
  else
    fail "$description: refused, but with an unexpected message: $output"
  fi
}
expect_refused_setting "an autoscaler minimum of 0" "minReplicas must be at least 1" \
  --set gateway.autoscaling.minReplicas=0
expect_refused_setting "an autoscaler minimum above its maximum" "maxReplicas must be at least minReplicas" \
  --set gateway.autoscaling.minReplicas=6
expect_refused_setting "an autoscaler CPU target of 0" "cpuUtilization must be at least 1" \
  --set gateway.autoscaling.cpuUtilization=0
# redis.maxMemory goes into Redis's shell command line.
expect_refused_setting "a Redis memory size with a shell command in it" "redis.maxMemory must be a size" \
  --set 'redis.maxMemory=160mb; touch /tmp/x'
expect_refused_setting "a Redis memory size of 0" "redis.maxMemory must be a size" \
  --set redis.maxMemory=0mb

# Every container needs CPU and memory requests and limits: without requests
# the autoscaler can't work out how busy a pod is, and without limits one
# runaway container can starve the rest of the node.
helm template toolgate "$CHART" --namespace toolgate > "$WORK/all.yaml"
if missing=$("$PYTHON" - "$WORK/all.yaml" <<'PYTHON_END'
import sys

import yaml

missing = []
with open(sys.argv[1]) as rendered:
    for document in yaml.safe_load_all(rendered):
        if not document or document.get("kind") not in ("Deployment", "StatefulSet", "DaemonSet", "Job"):
            continue
        pod = document["spec"]["template"]["spec"]
        containers = pod.get("initContainers", []) + pod["containers"]
        for container in containers:
            resources = container.get("resources") or {}
            for part in ("requests", "limits"):
                amounts = resources.get(part) or {}
                for amount in ("cpu", "memory"):
                    if amount not in amounts:
                        missing.append(f"{document['metadata']['name']}/{container['name']}: no {amount} {part}")
print("\n".join(missing))
sys.exit(1 if missing else 0)
PYTHON_END
); then
  pass "every container has CPU and memory requests and limits"
else
  echo "$missing"
  fail "every container has CPU and memory requests and limits"
fi

# The alert rules, as the chart renders them, against the made-up numbers in
# k8s/alert-rules-test.yaml. promtool wants a plain rules file, so the
# "groups" part is taken out of the PrometheusRule object first.
helm template toolgate "$CHART" --namespace toolgate --show-only templates/monitoring.yaml > "$WORK/monitoring.yaml"
"$PYTHON" - "$WORK/monitoring.yaml" "$WORK/rules.yaml" <<'PYTHON_END'
import sys

import yaml

with open(sys.argv[1]) as rendered:
    documents = list(yaml.safe_load_all(rendered))
rules = None
for document in documents:
    if document and document.get("kind") == "PrometheusRule":
        rules = document["spec"]
if rules is None:
    raise SystemExit("no PrometheusRule in the rendered chart")
with open(sys.argv[2], "w") as out:
    yaml.safe_dump(rules, out)
PYTHON_END
cp k8s/alert-rules-test.yaml "$WORK/"
# mktemp -d makes a folder only its owner can open, and promtool runs as
# another user (65534). On Linux that user can't read it; Colima on a Mac
# hides this. The folder holds only the rendered rules and their tests.
chmod -R a+rX "$WORK"
promtool() {
  docker run --rm --network none --read-only --tmpfs /tmp:size=64m --user 65534:65534 \
    --volume "$PWD/$WORK:/rules:ro" --workdir /rules --entrypoint promtool "$PROMETHEUS_IMAGE" "$@"
}
if promtool check rules rules.yaml >"$WORK/check.log" 2>&1; then
  pass "promtool check rules"
else
  cat "$WORK/check.log"
  fail "promtool check rules"
fi
if promtool test rules alert-rules-test.yaml >"$WORK/test.log" 2>&1; then
  pass "alert rules fire, and stay quiet, when they should (promtool test rules)"
else
  cat "$WORK/test.log"
  fail "promtool test rules"
fi

if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all chart checks passed"
