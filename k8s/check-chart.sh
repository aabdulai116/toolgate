#!/usr/bin/env bash
# Checks the Helm chart without a cluster: it lints, it renders with the
# default values, and it refuses tool server lists with mistakes, each with
# its own message. Runs in CI before the cluster starts; you can run it too.
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"
CHART=charts/toolgate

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

WORK=$(mktemp -d)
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

if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all chart checks passed"
