#!/usr/bin/env bash
# Measures how much time the gateway adds to a tool call (the PRD's target:
# under 20 ms at p99). Runs loadtest/added_latency.py inside the cluster,
# with nothing else loading it.
#
#   k8s/added-latency.sh [CALLS]
#
# Needs the load test image and the load test agents' keys: run
# k8s/loadtest.sh once first.
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"

CALLS=${1:-500}
CLUSTER=toolgate
NAMESPACE=toolgate
IMAGE=toolgate/loadtest:dev
JOB=added-latency
KEYS_SECRET=loadtest-keys

if ! [[ "$CALLS" =~ ^[1-9][0-9]*$ ]]; then
  echo "usage: k8s/added-latency.sh [CALLS]" >&2
  exit 2
fi
if ! kubectl --namespace "$NAMESPACE" get secret "$KEYS_SECRET" >/dev/null 2>&1; then
  echo "no load test keys yet: run k8s/loadtest.sh once first" >&2
  exit 1
fi

kind load docker-image "$IMAGE" --name "$CLUSTER" >/dev/null
kubectl --namespace "$NAMESPACE" delete job "$JOB" --ignore-not-found >/dev/null
kubectl apply -f - >/dev/null <<YAML
apiVersion: batch/v1
kind: Job
metadata:
  name: $JOB
  namespace: $NAMESPACE
spec:
  backoffLimit: 0
  template:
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
        - name: measure
          image: $IMAGE
          imagePullPolicy: Never
          command: ["python", "/app/added_latency.py"]
          resources:
            requests: {cpu: 250m, memory: 64Mi}
            limits: {cpu: "1", memory: 256Mi}
          env:
            - name: CALLS
              value: "$CALLS"
            - name: LOAD_ANALYST_KEY
              valueFrom:
                secretKeyRef: {name: $KEYS_SECRET, key: LOAD_ANALYST_KEY}
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
YAML

if ! kubectl --namespace "$NAMESPACE" wait --for=condition=complete "job/$JOB" --timeout=600s >/dev/null; then
  kubectl --namespace "$NAMESPACE" logs "job/$JOB" >&2 || true
  echo "the measurement failed" >&2
  exit 1
fi
kubectl --namespace "$NAMESPACE" logs "job/$JOB" | grep '^ADDED_LATENCY ' | sed 's/^ADDED_LATENCY //'
