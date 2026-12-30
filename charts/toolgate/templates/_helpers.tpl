{{/*
Shared pieces, written once so every part gets the same settings.
*/}}

{{/* Labels on every object, so "kubectl get all -l app.kubernetes.io/instance=<release>" finds them all. */}}
{{- define "toolgate.labels" -}}
app.kubernetes.io/part-of: toolgate
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/*
Pod settings for our own images: run as the unprivileged user the images
create (uid 10001), never as root. Kubernetes would otherwise put variables
like NOTES_PORT into every pod, one set per Service; nothing uses them, and
REDIS_PORT or POSTGRES_PORT can clash with settings the programs read. No
pod talks to the Kubernetes API, so none gets a token for it.
*/}}
{{- define "toolgate.podSecurity" -}}
enableServiceLinks: false
automountServiceAccountToken: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  seccompProfile:
    type: RuntimeDefault
{{- end }}

{{/* The same container locks as in docker-compose.yml. */}}
{{- define "toolgate.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: [ALL]
{{- end }}

{{/* Health checks for the Python programs, at their /healthz address. */}}
{{- define "toolgate.pythonProbes" -}}
# The timeouts are longer than Kubernetes' 1 second: under the load test,
# with every CPU busy, healthy pods sometimes took over a second to answer.
# A missed liveness check restarts the pod, so it gets the most room.
readinessProbe:
  httpGet:
    path: /healthz
    port: http
  periodSeconds: 3
  timeoutSeconds: 2
livenessProbe:
  httpGet:
    path: /healthz
    port: http
  periodSeconds: 10
  timeoutSeconds: 5
  failureThreshold: 3
{{- end }}

{{/*
Health checks for the Spring Boot programs. Spring Boot turns these two
addresses on by itself when it sees it runs on Kubernetes. Liveness: is the
program working at all. Readiness: should it get traffic right now. They are
on the management port (metricsPort), where Spring Boot serves all of
/actuator; the main port serves none of it.
*/}}
{{- define "toolgate.springProbes" -}}
startupProbe:
  httpGet:
    path: /actuator/health/liveness
    port: metrics
  # Up to 60 seconds to start; the probes below begin after that.
  periodSeconds: 2
  failureThreshold: 30
# Longer timeouts than Kubernetes' 1 second, for the same reason as the
# Python ones above.
readinessProbe:
  httpGet:
    path: /actuator/health/readiness
    port: metrics
  periodSeconds: 3
  timeoutSeconds: 2
livenessProbe:
  httpGet:
    path: /actuator/health/liveness
    port: metrics
  periodSeconds: 10
  timeoutSeconds: 5
  failureThreshold: 3
{{- end }}

{{/*
The pod annotation that changes when an image is rebuilt (see imageIds in
values.yaml). Call with (list $ "image:tag").
*/}}
{{- define "toolgate.imageIdAnnotation" -}}
{{- $root := index . 0 -}}
{{- $image := index . 1 -}}
toolgate/image-id: {{ index $root.Values.imageIds $image | default "" | quote }}
{{- end }}

{{/* One variable taken from the Secret. Call with (list $ "KEY"). */}}
{{- define "toolgate.secretEnv" -}}
{{- $root := index . 0 -}}
{{- $key := index . 1 -}}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ $root.Values.secretName }}
      key: {{ $key }}
{{- end }}

{{/*
Stops "helm install" and "helm upgrade" with a clear message when the
toolServers list has a mistake, instead of letting the gateway fail later.
*/}}
{{- define "toolgate.checkToolServers" -}}
{{- /* The gateway refuses to start with no tool servers, and "helm upgrade" would still report success. */ -}}
{{- if not (and (kindIs "slice" .Values.toolServers) (gt (len .Values.toolServers) 0)) -}}
{{- fail "toolServers must list at least one tool server" -}}
{{- end -}}
{{- $seen := dict -}}
{{- $reserved := list "gateway" "admin-api" "audit-service" "postgres" "redis" -}}
{{- range $index, $server := .Values.toolServers -}}
{{- if not (kindIs "map" $server) -}}
{{- fail (printf "toolServers[%d] must be a mapping with name, image, port and runtime" $index) -}}
{{- end -}}
{{- $name := toString (default "" $server.name) -}}
{{- /* Same rule as the gateway's (gateway/gateway_config.py). It also has to be a valid Service name, which allows at most 63 characters and no hyphen at the end. */ -}}
{{- if or (not (regexMatch "^[a-z][a-z0-9-]*$" $name)) (hasSuffix "-" $name) (gt (len $name) 63) -}}
{{- fail (printf "toolServers[%d].name must start with a lowercase letter, use only lowercase letters, digits and hyphens, not end with a hyphen, and be at most 63 characters; got %q" $index $name) -}}
{{- end -}}
{{- if hasKey $seen $name -}}
{{- fail (printf "toolServers: the name %q is used more than once" $name) -}}
{{- end -}}
{{- if has $name $reserved -}}
{{- fail (printf "toolServers[%d].name %q is taken by another part of ToolGate" $index $name) -}}
{{- end -}}
{{- $_ := set $seen $name true -}}
{{- if not $server.image -}}
{{- fail (printf "toolServers[%d] (%s) needs an image" $index $name) -}}
{{- end -}}
{{- /* Checked as text: values from a file arrive as decimals, from --set as whole numbers. */ -}}
{{- $port := toString (default "" $server.port) -}}
{{- if or (not (regexMatch "^[1-9][0-9]{0,4}$" $port)) (gt (atoi $port) 65535) -}}
{{- fail (printf "toolServers[%d] (%s) needs a port number from 1 to 65535, got %q" $index $name $port) -}}
{{- end -}}
{{- if eq (atoi $port) (int $.Values.metricsPort) -}}
{{- fail (printf "toolServers[%d] (%s) can't use port %s: it is metricsPort, where Prometheus collects numbers" $index $name $port) -}}
{{- end -}}
{{- if not (has $server.runtime (list "python" "spring")) -}}
{{- fail (printf "toolServers[%d] (%s) runtime must be python or spring, got %v" $index $name $server.runtime) -}}
{{- end -}}
{{- end -}}
{{- end }}

{{/*
Java uses at most a quarter of the container's memory limit for its heap by
default, which leaves most of the limit unused. Three quarters still leaves
room for the rest of the JVM.
*/}}
{{- define "toolgate.javaMemory" -}}
- name: JAVA_TOOL_OPTIONS
  value: -XX:MaxRAMPercentage=75
{{- end }}
