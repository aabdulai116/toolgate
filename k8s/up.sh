#!/usr/bin/env bash
# Runs ToolGate on a local kind cluster, installed with the Helm chart in
# charts/toolgate. Safe to run again: each step skips or updates what already
# exists, and the chart is installed with "helm upgrade --install".
# "make up" builds the images and then runs this.
#
# Needs: Docker running, the images built (docker compose build), kind,
# kubectl and helm (scripts/install-k8s-tools.sh on a Mac), and a .env with
# the passwords and admin token (see .env.example).
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$PATH"
# Helm's cache and settings stay inside the project, like the tools.
export HELM_CACHE_HOME="$PWD/.tools/helm/cache"
export HELM_CONFIG_HOME="$PWD/.tools/helm/config"
export HELM_DATA_HOME="$PWD/.tools/helm/data"

CLUSTER=toolgate
# The cluster's own Docker network, instead of kind's shared "kind" network.
# Its host_binding_ipv4 option makes every port published on it bind to
# 127.0.0.1 only. That matters because cloud-provider-kind publishes all of
# Envoy's ports, Envoy's admin page included, and Docker would otherwise put
# them on every address of this computer. (Docker's daemon-wide "ip" setting
# doesn't help: it only covers Docker's default network.)
NETWORK=toolgate-kind
# kind and cloud-provider-kind both read this to pick the network. kind has
# called it experimental since 2020; it is how kind supports custom networks.
export KIND_EXPERIMENTAL_DOCKER_NETWORK=$NETWORK
NAMESPACE=toolgate
RELEASE=toolgate
IMAGES="toolgate/gateway:dev toolgate/notes-server:dev toolgate/sql-server:dev toolgate/tickets-server:dev toolgate/admin-api:dev toolgate/audit-service:dev"
CPK_NAME=toolgate-cloud-provider-kind
CPK_IMAGE=registry.k8s.io/cloud-provider-kind/cloud-controller-manager:v0.12.0@sha256:1b97632e5dfec8f83c7e970cf18cedb9e6b707e272011d712cabf6ab59d323c9
FRONT_DOOR_NAME=toolgate-front-door
FRONT_DOOR_IMAGE=alpine/socat:1.8.1.3@sha256:c20bdf9720e300a0bf4995b28f795e45ff76ad1ad154a659e8e5f4e8e91e9ef6
FRONT_DOOR_PORT=${FRONT_DOOR_PORT:-8080}
SECRET_KEYS="POSTGRES_PASSWORD GATEWAY_DB_PASSWORD SQL_READER_DB_PASSWORD ADMIN_DB_PASSWORD AUDIT_DB_PASSWORD ADMIN_TOKEN AUDIT_TOKEN REDIS_PASSWORD"
# Prometheus, Grafana and Alertmanager (Step 10), from the kube-prometheus-stack
# chart. The SHA-256 is of the chart file, and the same file is attached to
# the chart's GitHub release; the download is refused if it differs. (Helm 4
# can't pin an OCI chart by digest: it compares the manifest's digest with the
# file's and always fails.)
MONITORING_NAMESPACE=monitoring
MONITORING_RELEASE=monitoring
MONITORING_CHART_URL=oci://ghcr.io/prometheus-community/charts/kube-prometheus-stack
MONITORING_CHART_VERSION=96.11.1
MONITORING_CHART_SHA256=1127cfb0cdc3615b8a60936d3001a1bc471fdec05eef4a299ef513e6eaf6ff6f
MONITORING_CHART=.tools/charts/kube-prometheus-stack-$MONITORING_CHART_VERSION.tgz
# metrics-server (Step 11), which the gateway's autoscaler reads CPU use from.
# kind doesn't include it. The manifest's SHA-256 is the one GitHub lists for
# the release file; the image is pinned by digest below.
METRICS_SERVER_VERSION=v0.9.2
METRICS_SERVER_URL=https://github.com/kubernetes-sigs/metrics-server/releases/download/$METRICS_SERVER_VERSION/components.yaml
METRICS_SERVER_SHA256=2c8b89d78dadd8e0b73c8d00a684d5e5e067f622616ef0f6af9b0278638cf504
METRICS_SERVER_MANIFEST=.tools/manifests/metrics-server-$METRICS_SERVER_VERSION.yaml
METRICS_SERVER_IMAGE=registry.k8s.io/metrics-server/metrics-server:$METRICS_SERVER_VERSION
METRICS_SERVER_DIGEST=sha256:4d9d1c00911c693b5c17f5306c76955822a9c4b822ae6e8d37ff6829b5eadbd1

for tool in kind kubectl helm docker shasum curl; do
  if ! command -v "$tool" >/dev/null; then
    echo "missing $tool: run scripts/install-k8s-tools.sh first (docker: start Colima)" >&2
    exit 1
  fi
done
if [ ! -f .env ]; then
  echo "missing .env: copy .env.example and fill it in (see README)" >&2
  exit 1
fi

echo "== network"
if docker network inspect "$NETWORK" >/dev/null 2>&1; then
  binding=$(docker network inspect "$NETWORK" --format '{{index .Options "com.docker.network.bridge.host_binding_ipv4"}}')
  if [ "$binding" != "127.0.0.1" ]; then
    echo "network $NETWORK exists but doesn't bind ports to 127.0.0.1; delete the cluster and the network, then run this again" >&2
    exit 1
  fi
else
  docker network create --driver bridge \
    --opt com.docker.network.bridge.host_binding_ipv4=127.0.0.1 \
    --opt com.docker.network.bridge.enable_ip_masquerade=true \
    "$NETWORK" >/dev/null
fi

echo "== cluster"
if kind get clusters | grep -qx "$CLUSTER"; then
  echo "cluster $CLUSTER already exists"
  node_network=$(docker inspect "$CLUSTER-control-plane" --format '{{range $name, $settings := .NetworkSettings.Networks}}{{$name}}{{end}}')
  if [ "$node_network" != "$NETWORK" ]; then
    echo "cluster $CLUSTER is on the Docker network '$node_network', not $NETWORK." >&2
    echo "Delete it (kind delete cluster --name $CLUSTER) and run this again." >&2
    exit 1
  fi
else
  kind create cluster --config k8s/kind.yaml
fi
kubectl config use-context "kind-$CLUSTER" >/dev/null

echo "== images"
for image in $IMAGES; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "missing image $image: run docker compose build first" >&2
    exit 1
  fi
done
# Copies the images from Docker into the cluster's node. Nothing is pulled
# from a registry, so the pods run exactly what was just built.
# shellcheck disable=SC2086
kind load docker-image --name "$CLUSTER" $IMAGES

echo "== cloud-provider-kind (serves the Gateway API front door)"
# Its official container image, instead of the program: on macOS the program
# needs sudo. In the container it talks to Docker through the socket, and
# starts one Envoy proxy container for each Gateway.
#
# Its own port mapping (--enable-lb-port-mapping) is left off: with Colima it
# doesn't work (Colima connects over IPv6, Envoy only answers on IPv4). The
# front-door step below does it instead, on a fixed port.
#
# It still publishes every Envoy port, Envoy's admin page included. On the
# $NETWORK network those land on 127.0.0.1 only; the front-door step checks
# this and deletes the Gateway if any port is open beyond this computer.
if [ -z "$(docker ps --quiet --filter "name=^${CPK_NAME}$")" ]; then
  docker rm --force "$CPK_NAME" >/dev/null 2>&1 || true
  docker run --detach --name "$CPK_NAME" --restart unless-stopped \
    --network "$NETWORK" \
    --env "KIND_EXPERIMENTAL_DOCKER_NETWORK=$NETWORK" \
    --volume /var/run/docker.sock:/var/run/docker.sock \
    "$CPK_IMAGE" >/dev/null
fi
# It installs the Gateway API resource types (CRDs) itself when it starts.
for _ in $(seq 1 60); do
  if kubectl get crd gateways.gateway.networking.k8s.io >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
kubectl wait --for condition=Established --timeout=60s crd/gateways.gateway.networking.k8s.io crd/httproutes.gateway.networking.k8s.io

echo "== namespace, database files and secrets"
# Made here, not by the chart. Helm keeps a copy of everything a release
# installs (in the cluster, for "helm rollback"), and the passwords should
# not be in it. These also have to exist before the chart's pods start.
kubectl create namespace "$NAMESPACE" --dry-run=client --output yaml | kubectl apply -f -
# Made from the real files, so there is one copy of each to keep up to date.
# "create --dry-run | apply" turns create into "create or update".
kubectl create configmap toolgate-db --namespace "$NAMESPACE" --from-file=db/ \
  --dry-run=client --output yaml | kubectl apply --server-side --force-conflicts -f -

# Only the values the cluster needs go into Secrets, not the whole .env
# (which also holds agent keys). The temporary file is readable only by you
# and deleted at once; values never appear on a command line.
SECRET_FILE=$(mktemp)
chmod 600 "$SECRET_FILE"
trap 'rm -f "$SECRET_FILE"' EXIT
env_line() {
  local line
  line=$(grep -E "^${1}=." .env | tail -n 1 || true)
  if [ -z "$line" ]; then
    echo "set $1 in .env (see .env.example)" >&2
    exit 1
  fi
  echo "$line"
}
for key in $SECRET_KEYS; do
  env_line "$key" >> "$SECRET_FILE"
done
kubectl create secret generic toolgate-secrets --namespace "$NAMESPACE" --from-env-file="$SECRET_FILE" \
  --dry-run=client --output yaml | kubectl apply --server-side --force-conflicts -f -

kubectl create namespace "$MONITORING_NAMESPACE" --dry-run=client --output yaml | kubectl apply -f -
# Grafana reads its admin login from these two keys (k8s/monitoring-values.yaml).
grafana_line=$(env_line GRAFANA_ADMIN_PASSWORD)
{
  echo "admin-user=admin"
  echo "admin-password=${grafana_line#GRAFANA_ADMIN_PASSWORD=}"
} > "$SECRET_FILE"
kubectl create secret generic grafana-admin --namespace "$MONITORING_NAMESPACE" --from-env-file="$SECRET_FILE" \
  --dry-run=client --output yaml | kubectl apply --server-side --force-conflicts -f -
rm -f "$SECRET_FILE"

echo "== metrics-server"
if [ ! -f "$METRICS_SERVER_MANIFEST" ]; then
  mkdir -p .tools/manifests
  curl --fail --silent --show-error --location --output "$METRICS_SERVER_MANIFEST" "$METRICS_SERVER_URL"
fi
if ! echo "$METRICS_SERVER_SHA256  $METRICS_SERVER_MANIFEST" | shasum -a 256 --check --status; then
  rm -f "$METRICS_SERVER_MANIFEST"
  echo "the downloaded $METRICS_SERVER_MANIFEST doesn't match its pinned SHA-256; deleted it" >&2
  exit 1
fi
# Two changes to the official file. The image gets its digest. And
# --kubelet-insecure-tls, because kind's kubelet serves a certificate it
# signed itself, which metrics-server can't check; this skips that check,
# which is fine only on a local cluster (see design.md).
METRICS_SERVER_CHANGED=$(awk -v image="$METRICS_SERVER_IMAGE" -v digest="$METRICS_SERVER_DIGEST" '
  $1 == "image:" && $2 == image { sub(image, image "@" digest) }
  { print }
  $1 == "-" && $2 == "--metric-resolution=15s" { print "        - --kubelet-insecure-tls" }
' "$METRICS_SERVER_MANIFEST")
# If a later version changes the file's layout, stop instead of quietly
# installing it without one of the two changes.
if ! echo "$METRICS_SERVER_CHANGED" | grep -q -F "image: $METRICS_SERVER_IMAGE@$METRICS_SERVER_DIGEST" \
  || ! echo "$METRICS_SERVER_CHANGED" | grep -q -F -- "- --kubelet-insecure-tls"; then
  echo "couldn't make the two changes to $METRICS_SERVER_MANIFEST; see up.sh" >&2
  exit 1
fi
echo "$METRICS_SERVER_CHANGED" | kubectl apply --server-side --force-conflicts -f -
kubectl --namespace kube-system rollout status deployment/metrics-server --timeout=180s

echo "== monitoring (Prometheus, Grafana, Alertmanager)"
if [ ! -f "$MONITORING_CHART" ]; then
  mkdir -p .tools/charts
  helm pull "$MONITORING_CHART_URL" --version "$MONITORING_CHART_VERSION" --destination .tools/charts
fi
if ! echo "$MONITORING_CHART_SHA256  $MONITORING_CHART" | shasum -a 256 --check --status; then
  rm -f "$MONITORING_CHART"
  echo "the downloaded $MONITORING_CHART doesn't match its pinned SHA-256; deleted it" >&2
  exit 1
fi
# The dashboard is kept in dashboards/ so anyone can import it into any
# Grafana. A chart can only read files inside its own folder, so it is loaded
# here, like db/. Grafana's sidecar picks up ConfigMaps with this label.
kubectl create configmap toolgate-dashboard --namespace "$MONITORING_NAMESPACE" --from-file=dashboards/toolgate.json \
  --dry-run=client --output yaml \
  | kubectl label --local --filename - grafana_dashboard=1 --output yaml \
  | kubectl apply --server-side --force-conflicts -f -
# --wait: ToolGate's chart below adds ServiceMonitors and alert rules, which
# need the stack's resource types and its rule-checking webhook to be ready.
helm upgrade --install "$MONITORING_RELEASE" "$MONITORING_CHART" --namespace "$MONITORING_NAMESPACE" \
  --values k8s/monitoring-values.yaml --wait --timeout 10m

echo "== helm chart"
# Step 8 made these objects with kubectl apply. Helm refuses to take over
# objects it didn't make, with an error that doesn't say what to do.
if kubectl --namespace "$NAMESPACE" get deployment gateway >/dev/null 2>&1; then
  owner=$(kubectl --namespace "$NAMESPACE" get deployment gateway --output jsonpath='{.metadata.annotations.meta\.helm\.sh/release-name}')
  if [ "$owner" != "$RELEASE" ]; then
    echo "this cluster still has ToolGate objects that weren't made by Helm (from Step 8)." >&2
    echo "Run 'make down' to delete the cluster, then run this again." >&2
    exit 1
  fi
fi
# The images keep the same :dev tag when they are rebuilt, so without this
# a rebuilt image would be loaded into the node but the running pods would
# keep the old one. Each image's ID goes to the chart, which puts it on the
# pods that use it; a changed ID makes Helm replace just those pods.
IMAGE_IDS_FILE=$(mktemp)
trap 'rm -f "$SECRET_FILE" "$IMAGE_IDS_FILE"' EXIT
echo "imageIds:" > "$IMAGE_IDS_FILE"
for image in $IMAGES; do
  echo "  \"$image\": \"$(docker image inspect "$image" --format '{{.Id}}')\"" >> "$IMAGE_IDS_FILE"
done
helm upgrade --install "$RELEASE" charts/toolgate --namespace "$NAMESPACE" --values "$IMAGE_IDS_FILE"
echo "waiting for everything to be ready (the gateway restarts until admin-api and audit-service have made their tables; that is expected)"
kubectl --namespace "$NAMESPACE" rollout status statefulset/postgres --timeout=180s
kubectl --namespace "$NAMESPACE" rollout status statefulset/redis --timeout=180s
# Every Deployment the chart made, tool servers included, whatever their names.
for deployment in $(kubectl --namespace "$NAMESPACE" get deployments --selector "app.kubernetes.io/instance=$RELEASE" --output name); do
  kubectl --namespace "$NAMESPACE" rollout status "$deployment" --timeout=300s
done

echo "== front door"
kubectl --namespace "$NAMESPACE" wait --for condition=Programmed --timeout=120s gateway/toolgate
gateway_ip=$(kubectl --namespace "$NAMESPACE" get gateway toolgate --output jsonpath='{.status.addresses[0].value}')

# Every port Envoy publishes must be on 127.0.0.1 only.
envoy=$(docker ps --quiet --filter "label=io.x-k8s.cloud-provider-kind.gateway.name=$NAMESPACE/toolgate/toolgate")
open_ports=$(docker inspect "$envoy" --format '{{range $port, $bindings := .NetworkSettings.Ports}}{{range $bindings}}{{.HostIp}}:{{.HostPort}} {{end}}{{end}}' \
  | tr ' ' '\n' | grep -v '^$' | grep -v '^127\.0\.0\.1:' || true)
if [ -n "$open_ports" ]; then
  kubectl --namespace "$NAMESPACE" delete gateway toolgate
  echo "stopped: the Gateway's Envoy proxy was published beyond this computer ($open_ports)," >&2
  echo "including Envoy's admin page, so the Gateway was deleted again. Envoy must run on" >&2
  echo "the $NETWORK network, which binds ports to 127.0.0.1. Check that the" >&2
  echo "$CPK_NAME container has KIND_EXPERIMENTAL_DOCKER_NETWORK=$NETWORK." >&2
  exit 1
fi
# A tiny forwarder from 127.0.0.1 on this computer to the Gateway's address
# inside Docker. Only this computer can reach it, like the ports in Compose.
# Made again on each run, because the Gateway's address can change.
docker rm --force "$FRONT_DOOR_NAME" >/dev/null 2>&1 || true
docker run --detach --name "$FRONT_DOOR_NAME" --restart unless-stopped \
  --network "$NETWORK" \
  --publish "127.0.0.1:$FRONT_DOOR_PORT:8080" \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true --user 65534:65534 \
  "$FRONT_DOOR_IMAGE" "TCP-LISTEN:8080,fork,reuseaddr" "TCP:$gateway_ip:80" >/dev/null

kubectl --namespace "$NAMESPACE" get pods
echo "ToolGate is reachable from this computer at http://localhost:$FRONT_DOOR_PORT/mcp"
