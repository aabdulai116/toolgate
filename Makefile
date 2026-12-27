# One-command start and stop for ToolGate on a local kind cluster.
#   make tools   download pinned kind, kubectl and helm into .tools/bin (macOS)
#   make up      build the images, then create the cluster and install the chart
#   make down    delete the cluster and the containers k8s/up.sh started
# Docker Compose (docker compose up) still works on its own; see the README.

CLUSTER := toolgate
NETWORK := toolgate-kind
# Set inside each command, not with make's "export PATH": make runs simple
# commands without a shell and looks them up in its own PATH, so an exported
# PATH isn't used to find kind. Quoted because this folder's path can have spaces.
TOOLS_PATH := PATH="$(CURDIR)/.tools/bin:$$PATH"

.PHONY: tools up down

tools:
	scripts/install-k8s-tools.sh

up:
	docker compose build
	k8s/up.sh

# The leading "-" keeps going when something is already gone.
# cloud-provider-kind starts one Envoy container per Gateway. It normally
# removes them itself, but not if it was stopped first, so they are removed
# here by its label.
down:
	-$(TOOLS_PATH) kind delete cluster --name $(CLUSTER)
	-docker rm --force toolgate-cloud-provider-kind toolgate-front-door
	-docker ps --all --quiet --filter "label=io.x-k8s.cloud-provider-kind.cluster=$(CLUSTER)" | xargs -r docker rm --force
	-docker network rm $(NETWORK)
	# Keys k8s/check.sh saved for this cluster; they die with it.
	rm -f .tools/cluster-keys.env
