# ToolGate

[![CI](https://github.com/aabdulai116/toolgate/actions/workflows/ci.yml/badge.svg)](https://github.com/aabdulai116/toolgate/actions/workflows/ci.yml)

ToolGate is a gateway that sits between AI agents and the tool servers they use over MCP (Model Context Protocol). Agents connect to one address instead of to every tool server. The gateway checks each agent's key, shows it only the tools it may use, limits how fast it can call them, and records every call in an audit log.

**Status: all 12 steps of the plan are built.** Three tool servers (two in Python, one in Java) and the gateway are built, with keys, tool permissions, rate limits and an audit log. An admin API in Java manages the agents, their keys and their rules in Postgres. The gateway puts an audit event for every call on a Redis queue, and an audit service in Java saves them to Postgres in batches and lets a reviewer search them. Each part runs in its own Docker container, and one command starts everything, with Postgres and Redis. GitHub Actions tests every change and publishes the images. It also runs on a local Kubernetes cluster (kind), installed by a Helm chart with one command, where an autoscaler runs 1 to 5 gateway copies that share their rate limit counts in Redis, and CI tests it there too. On the cluster, Prometheus collects the gateway's and the Java services' numbers, a Grafana dashboard shows them, and three alerts with a runbook cover slow calls, failing calls and a growing audit backlog. A load test measured how much it handles on a laptop; see [docs/results.md](docs/results.md). The full plan is in [docs/PRD.md](docs/PRD.md).

## Demo

<!-- DEMO VIDEO: replace this line with the link GitHub gives when the video is dropped into the README editor. -->

The demo, scene by scene: an agent sees only its own tools, calls one, is refused one it isn't allowed and the audit log shows the attempt; then a load test makes the autoscaler add gateway copies, and deleting a copy doesn't stop the calls. It runs from [scripts/demo.sh](scripts/demo.sh).

```mermaid
flowchart LR
    agent["AI agents"] -->|"MCP + key"| door["front door"]
    door --> gw["gateway<br/>1 to 5 copies"]
    gw --> tools["tool servers<br/>notes, sql, tickets"]
    gw <--> redis[("Redis<br/>rate limits, audit queue")]
    redis --> audit["audit-service"]
    audit --> pg[("Postgres")]
    admin["admin-api"] --> pg
    gw -. "rules" .-> pg
    gw -.-> prom["Prometheus, Grafana"]
```

Everything starts on a local Kubernetes cluster with one command (needs Docker and a filled-in `.env`, see below):

```bash
make up
```

Measured on a laptop ([docs/results.md](docs/results.md)):

| | |
|---|---|
| Peak load with p99 under 500 ms | 145 tool calls a second (150 agents), 1 to 5 gateway copies |
| Rolling upgrade under load | 0 failed calls in each of three runs |
| Time the gateway adds to a call | 14.8 ms at p99 |
| Audit queue, before and after | p99 1,100 ms before, 830 ms after, at 150 agents on a slower day |
| audit-service deleted under load | 8,004 calls, 8,004 audit rows, no gaps, no doubles |


## How the parts fit today

```mermaid
flowchart LR
    agent["AI agent<br/>(sends its key)"] -->|MCP over HTTP| gateway["gateway<br/>port 8000<br/>key, permissions, rate limit"]
    gateway --> notes["notes-server<br/>port 8001"]
    gateway --> sql["sql-server<br/>port 8002"]
    gateway --> tickets["tickets-server (Java)<br/>port 8003"]
    gateway --> redis[("Redis<br/>rate limit counts,<br/>audit stream")]
    redis --> auditsvc["audit-service (Java)<br/>port 8091"]
    auditsvc --> audit[("Postgres<br/>audit log")]
    reviewer["security reviewer<br/>(audit token)"] -->|GET /audit| auditsvc
    gateway -. "reads the rules<br/>every 10 s" .-> rules[("Postgres<br/>agents, keys, rules")]
    admin["you, the admin<br/>(admin token)"] -->|REST over HTTP| adminapi["admin-api (Java)<br/>port 8090"]
    adminapi --> rules
    sql --> shop[("Postgres<br/>shop data, read only")]
```

Each box runs in its own Docker container, started together by [docker-compose.yml](docker-compose.yml). Only the gateway, admin-api and audit-service are reachable from outside, and only from this computer; the tool servers can only be reached by the gateway. The gateway, tickets-server, admin-api and audit-service also serve their numbers for Prometheus (and the Java ones their health checks) on a second port that isn't published: 9000, 9003, 9090 and 9091. Redis holds each agent's rate limit count, so every gateway copy counts against the same limit. If Redis can't be reached, the gateway refuses tool calls rather than letting them through with no limit. Redis also holds the audit stream: the gateway adds one event per call and answers the agent without waiting for Postgres, and audit-service saves the events a moment later (if Redis can't take an event, the gateway writes the row to Postgres itself). Redis keeps the stream on disk, so a restart doesn't lose waiting events.

The agent sees each tool with its server's name in front: `notes_search`, `notes_read`, `sql_list_tables`, `sql_query`, `tickets_search` and `tickets_get`. Which of those it sees depends on its key.

| Part | Language | What it does |
|---|---|---|
| [notes-server](servers/notes/notes_server.py) | Python | Searches and reads 20 sample notes. |
| [sql-server](servers/sql/sql_server.py) | Python | Runs read only `SELECT` queries on a small sample shop database in Postgres, as a database user that can only read. |
| [tickets-server](servers/tickets/src/main/java/dev/toolgate/tickets/TicketTools.java) | Java (Spring Boot) | Searches and reads 30 sample help desk tickets. The gateway needed no code change to use it, because it only speaks MCP. |
| [gateway](gateway/gateway_server.py) | Python | One address for all tools. Checks each agent's key, shows and allows only its tools, limits its calls per minute, forwards each call to the right server, and puts an audit event for every call on the Redis stream. Reads the agent rules from Postgres every 10 seconds. |
| [admin-api](services/admin-api/src/main/java/dev/toolgate/admin/AgentController.java) | Java (Spring Boot) | A REST API for managing agents: add one, set its tools and rate limit, give it a key, turn a key off. Saves everything in Postgres and writes each change to an `admin_log` table. |
| [audit-service](services/audit-service/src/main/java/dev/toolgate/audit/AuditStream.java) | Java (Spring Boot) | Reads the audit events from the Redis stream, saves them to Postgres in batches, and only then removes them; takes back events a stopped copy left half done. Saving an event twice makes no second row. [GET /audit](services/audit-service/src/main/java/dev/toolgate/audit/AuditController.java) searches the log. |

The tool servers are listed in [toolgate.yaml](toolgate.yaml). The agents live in Postgres and are managed through admin-api. [policy.yaml](policy.yaml) holds the two starting agents, `reader` (notes tools only, 30 calls a minute) and `analyst` (notes, sql and tickets tools, 60 calls a minute), which [scripts/seed_agents.py](scripts/seed_agents.py) loads through admin-api. Only a hash of each key is stored, never the key itself.

## Run it on your computer

You need Docker (for example [Colima](https://github.com/abiosoft/colima) or Docker Desktop), Python 3.12 or newer (developed on 3.14) for the setup script, demo and tests, and Java 25 (for example [Eclipse Temurin](https://adoptium.net)) for the Java tests. If `java -version` doesn't say 25, point `JAVA_HOME` at your Java 25 folder first. You don't need to install Maven; `./mvnw` downloads the pinned version. Run these from the repo folder. With Colima, keep the repo inside your home folder: Colima only shares that folder with Docker, and Postgres can't read its setup files from anywhere else.

Set up once:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
```

Fill in `.env`: the admin and audit tokens, the five Postgres passwords and the Redis password. Make each token with the first command, and each password with the second:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

```bash
python3 -c "import secrets; print(secrets.token_hex(24))"
```

Git ignores `.env`, so the tokens and passwords never get committed. If you choose your own Redis password, use only letters and digits: the gateway puts it inside an address, where `/`, `#` and `?` have a meaning of their own.

Build and start everything (the first build takes a few minutes):

```bash
docker compose up --build --wait
```

If your `.env` is from an earlier step, add the lines it is missing from `.env.example` (`REDIS_PASSWORD` since Step 11, `AUDIT_DB_PASSWORD` and `AUDIT_TOKEN` since Step 12); Compose won't start without them. If your Postgres data is from before Step 12, it has no user for audit-service. Either reset it with `docker compose down -v` (this deletes the data), or add the user and keep the data:

```bash
set -a; . ./.env; set +a
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d toolgate -v audit_password="$AUDIT_DB_PASSWORD" < db/upgrade-step12.sql
```

The old audit rows stay in `public.audit_log`; new ones go to `audit.audit_log`.

Load the two starting agents from `policy.yaml`. The script creates them through admin-api and prints a new key for each. Put the two `TOOLGATE_..._KEY` lines it prints in `.env` in place of the `tg_replace_me` lines:

```bash
set -a; . ./.env; set +a; .venv/bin/python scripts/seed_agents.py
```

The gateway reads new rules every 10 seconds, so wait 10 seconds before using a new key. Then act as an agent. As `reader`, `notes_search` works and `sql_query` is not permitted:

```bash
set -a; . ./.env; set +a; TOOLGATE_KEY=$TOOLGATE_READER_KEY .venv/bin/python gateway/demo_agent.py
```

You can also call one tool by name, with its inputs as JSON. As `analyst`, `tickets_search` works; as `reader` it is not permitted:

```bash
set -a; . ./.env; set +a; TOOLGATE_KEY=$TOOLGATE_ANALYST_KEY .venv/bin/python gateway/demo_agent.py tickets_search '{"query": "vpn"}'
```

Any MCP client works too, as long as it sends the header `Authorization: Bearer <agent key>` to `http://127.0.0.1:8000/mcp`.

### Manage agents with admin-api

Every request needs the admin token. Load it into your shell first:

```bash
set -a; . ./.env; set +a
```

Add an agent that may make 20 calls a minute, let it use the notes tools, and give it a key. The key is shown only once:

```bash
curl -X POST http://127.0.0.1:8090/agents -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{"name": "notes-bot", "calls_per_minute": 20}'
```

```bash
curl -X PUT http://127.0.0.1:8090/agents/notes-bot/tools -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{"tools": ["notes_*"]}'
```

```bash
curl -X POST http://127.0.0.1:8090/agents/notes-bot/keys -H "Authorization: Bearer $ADMIN_TOKEN"
```

Change its rate limit, list all agents, and turn a key off by its `id` (the key stays in the database, marked as off):

```bash
curl -X PUT http://127.0.0.1:8090/agents/notes-bot/rate-limit -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{"calls_per_minute": 5}'
```

```bash
curl http://127.0.0.1:8090/agents -H "Authorization: Bearer $ADMIN_TOKEN"
```

```bash
curl -X DELETE http://127.0.0.1:8090/keys/3 -H "Authorization: Bearer $ADMIN_TOKEN"
```

Changes reach the gateway within 10 seconds. A key you turn off keeps working until then.

### See the logs

Every tool call is written to the audit log, and every admin change to `admin_log`. Search the audit log through audit-service, newest first. Filters: `agent`, `tool`, `outcome` (`allowed`, `blocked` or `error`), `from` and `to` (times like `2026-12-30T09:00:00Z`) and `limit` (up to 500). If the answer's `next_cursor` isn't null, send it back as `cursor=` with the same filters for the next page:

```bash
set -a; . ./.env; set +a
curl "http://127.0.0.1:8091/audit?outcome=blocked&limit=5" -H "Authorization: Bearer $AUDIT_TOKEN"
```

Or read the table directly:

```bash
docker compose exec postgres psql -U postgres -d toolgate -c "SELECT time, agent, tool, outcome, reason, input_bytes FROM audit.audit_log ORDER BY time DESC LIMIT 10"
```

```bash
docker compose exec postgres psql -U postgres -d toolgate -c "SELECT time, action, agent, detail FROM admin.admin_log ORDER BY id"
```

Stop everything with `docker compose down`. Add `-v` to also delete the database, for example after changing the Postgres passwords in `.env`.

## Run the tests

The Python tests need Postgres and Redis running. This also lints the code with ruff and fails if the tests cover less than 80% of it, the same as CI:

```bash
docker compose up -d --wait postgres redis
.venv/bin/ruff check .
.venv/bin/python -m pytest -q --cov --cov-fail-under=80
```

The Java tests for admin-api start their own Postgres in Docker with [Testcontainers](https://testcontainers.com), and audit-service's a Postgres and a Redis. With Colima, tell Testcontainers where Docker is first:

```bash
export DOCKER_HOST=unix://$HOME/.colima/default/docker.sock TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock
```

`verify` runs the tests and then fails if they cover less than 80% of the lines (the report is in `target/site/jacoco/index.html`):

```bash
(cd services/admin-api && ./mvnw verify)
(cd services/audit-service && ./mvnw verify)
(cd servers/tickets && ./mvnw verify)
```

## Run it on Kubernetes (kind)

The same parts on a local Kubernetes cluster: Postgres and Redis as StatefulSets, each with a disk of its own, everything else as Deployments, and 1 to 5 copies of the gateway, set by an autoscaler. A Helm chart in [charts/toolgate](charts/toolgate) installs them. Needs Docker (Colima) and a `.env` as above.

```bash
make tools
make up
```

`make tools` downloads kind v0.33.0, kubectl v1.37.4 and Helm v4.3.3 into `.tools/bin` (nothing system-wide) and checks each against a SHA-256 written in the script. `make up` builds the images, creates the cluster, loads the images into it, makes the Secrets from `.env`, installs metrics-server (which the autoscaler reads CPU use from) and Prometheus, Grafana and Alertmanager (below), and installs the chart with `helm upgrade --install`. It can be run again at any time, for example after rebuilding an image.

The cluster with its monitoring used about 3 GB of Docker's memory when measured. With Colima's 6 GB, stop the Compose stack first (`docker compose stop`; `docker compose start` brings it back with its data).

Then check it from the outside, the way an agent sees it. This adds the agents from `policy.yaml` through admin-api, saves their new keys in `.tools/cluster-keys.env` (readable only by you; git ignores it), and checks that an allowed call works, a blocked call is refused and a wrong key is turned away. Then it asks Prometheus whether it collects from the gateway, admin-api and tickets-server, counted those calls and has both alerts:

```bash
k8s/check.sh
```

The front door is a Gateway API Gateway, run by [cloud-provider-kind](https://github.com/kubernetes-sigs/cloud-provider-kind), reachable only from this computer at `http://localhost:8080/mcp`:

```bash
export PATH="$PWD/.tools/bin:$PATH"
kubectl -n toolgate get pods
set -a; . .tools/cluster-keys.env; set +a
TOOLGATE_URL=http://localhost:8080/mcp TOOLGATE_KEY=$TOOLGATE_READER_KEY .venv/bin/python gateway/demo_agent.py
```

admin-api has no route from outside the cluster. To use it, `kubectl port-forward` connects a port on this computer to it (18090, since Compose may hold 8090):

```bash
kubectl -n toolgate port-forward svc/admin-api 18090:8090 &
set -a; . ./.env; set +a
curl http://127.0.0.1:18090/agents -H "Authorization: Bearer $ADMIN_TOKEN"
```

audit-service is reached the same way, on 18091:

```bash
kubectl -n toolgate port-forward svc/audit-service 18091:8091 &
curl "http://127.0.0.1:18091/audit?outcome=blocked&limit=5" -H "Authorization: Bearer $AUDIT_TOKEN"
```

A cluster whose Postgres was made before Step 12 has no user for audit-service, and the gateway keeps restarting until there is one. Add it once, then run `make up` again:

```bash
kubectl -n toolgate exec -i postgres-0 -- psql -v ON_ERROR_STOP=1 -U postgres -d toolgate -v audit_password="$AUDIT_DB_PASSWORD" < db/upgrade-step12.sql
```

### Add a tool server

The tool servers are a list in [charts/toolgate/values.yaml](charts/toolgate/values.yaml). The chart makes a Deployment and a Service for each one and adds it to the gateway's settings, then replaces the gateway pods one at a time so they read the new list. For example, a second copy of notes-server named `wiki`:

```yaml
  - name: wiki
    image: toolgate/notes-server:dev
    port: 8004
    runtime: python
```

```bash
helm upgrade toolgate charts/toolgate -n toolgate
```

Its tools show up as `wiki_read` and `wiki_search` to agents allowed `wiki_*` (set with `PUT /agents/<name>/tools`). `helm rollback toolgate <revision> -n toolgate` goes back to an earlier version, and `helm history toolgate -n toolgate` lists them. `k8s/check-chart.sh` checks the chart without a cluster, including that it refuses a broken list.

### Watch it: Prometheus, Grafana and alerts

`make up` installs [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack) 96.11.1 in the `monitoring` namespace, with the parts ToolGate doesn't use turned off ([k8s/monitoring-values.yaml](k8s/monitoring-values.yaml)). The chart file is checked against a SHA-256 and every image is pinned by digest. ToolGate's chart adds what Prometheus should collect and the three alerts ([templates/monitoring.yaml](charts/toolgate/templates/monitoring.yaml)), and the dashboard is [dashboards/toolgate.json](dashboards/toolgate.json).

The gateway counts, on port 9000 at `/metrics`:

| Metric | Labels | What it counts |
|---|---|---|
| `toolgate_tool_calls_total` | agent, tool, outcome | Tool calls: allowed, blocked or error. Names the gateway doesn't know are counted as `unknown`. |
| `toolgate_tool_call_duration_seconds` | tool | How long calls sent to a tool server took (a histogram). |
| `toolgate_blocked_calls_total` | reason | Refusals: `not_permitted`, `rate_limited`, `bad_key`. |
| `toolgate_upstream_errors_total` | server, kind | Forwarded calls that failed: `unavailable`, `timeout`, `rejected`, `tool_error`. |

Open Grafana (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`), then the **ToolGate** dashboard:

```bash
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
```

Send steady traffic so the panels move (keys from `k8s/check.sh`):

```bash
.venv/bin/python scripts/traffic.py --minutes 10
```

![The ToolGate dashboard while sql-server was down](docs/screenshots/step10-dashboard-sql-down.png)

The three alerts: **ToolGateSlowCalls** (p99 above 500 ms for 2 minutes), **ToolGateFailingCalls** (more than 5% of forwarded calls failing for 2 minutes) and **ToolGateAuditBacklog** (audit events piling up in Redis for 5 minutes). `k8s/check-chart.sh` tests all three with Prometheus's `promtool` against made-up numbers. See them firing at http://localhost:9093 after `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093`. What to do when one fires is in [docs/runbook.md](docs/runbook.md). To try it, turn sql-server off while the traffic runs, and back on after the alert fires:

```bash
kubectl -n toolgate scale deployment sql --replicas=0
kubectl -n toolgate scale deployment sql --replicas=1
```

That drill's write-up is [docs/postmortems/2026-12-28-sql-server-down.md](docs/postmortems/2026-12-28-sql-server-down.md). Alertmanager isn't connected to email or chat, so alerts show only on its page.

To remove the cluster and its helpers:

```bash
make down
```

### Load test

[Locust](https://locust.io) runs inside the cluster as a Kubernetes Job and sends fake agents at the gateway: most list tools and call all six, a few try a tool they aren't allowed. Every answer is checked, not only its HTTP status. Build the image once, then give the number of agents and minutes:

```bash
docker compose build loadtest
k8s/loadtest.sh 50 3
```

The first run adds two load-test agents with very high limits through admin-api ([k8s/loadtest-agents.yaml](k8s/loadtest-agents.yaml)) and keeps their keys in a Secret. It prints calls per second, failures, p50 and p99 as Locust saw them, the gateway's own p99 from Prometheus, and how many gateway copies the autoscaler ran. Full logs go to `.tools/loadtest/`.

To check that upgrading the gateway loses no calls, this runs the load test, rebuilds the gateway image after a minute and upgrades the release while the load runs:

```bash
k8s/upgrade-under-load.sh 50 4
```

To check that no audit row is lost when audit-service dies, this runs the load test, stops audit-service in the middle, and compares the audit rows with the calls the load test got answers to. `delete` deletes the pod at once, as a node failure would; `kill` kills its Java process so it restarts in the same pod:

```bash
k8s/audit-kill-test.sh delete 50 3
k8s/audit-kill-test.sh kill 50 3
```

The results, with the exact commands, are in [docs/results.md](docs/results.md).

## CI/CD

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on every pull request and every push to `main`:

1. **Python:** ruff, then all pytest tests against Postgres and Redis, failing under 80% coverage. This includes the test that several gateway copies share one rate limit.
2. **Java:** `./mvnw verify` for tickets-server, admin-api and audit-service, failing under 80% coverage. audit-service's tests include a crash before XACK still ending with exactly one row.
3. **Kubernetes:** checks the chart and tests the alert rules, runs `make up` on a kind cluster inside the runner, then `k8s/check.sh`: an allowed call through the front door works, a blocked one is refused, a wrong key is turned away, and Prometheus collects all of it and has all three alerts.
4. **Images**, only once Python and Java pass: builds the six images and scans each with [Trivy](https://trivy.dev), failing on any critical security hole that has a fix. On `main` it then publishes them to GitHub Container Registry as `ghcr.io/aabdulai116/toolgate-<service>:<commit>`.

Every action is pinned to a full commit SHA.

## Docs

- [docs/PRD.md](docs/PRD.md): the plan, in 12 steps.
- [docs/design.md](docs/design.md): how it works and why, plus the tradeoffs.
- [docs/results.md](docs/results.md): load test results.
- [docs/runbook.md](docs/runbook.md): what to do when an alert fires.
- [docs/postmortems/](docs/postmortems/): write-ups of incidents and drills.
- [docs/ai-log.md](docs/ai-log.md): how I used an AI coding assistant, what it got wrong, and how I checked its work.
