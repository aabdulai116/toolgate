# ToolGate design

Status: Step 12 of 12. Two Python tool servers, one Java tool server, the gateway, the Java admin API and the Java audit service exist, each in its own Docker image, and Docker Compose runs them with Postgres and Redis. The gateway checks agent keys, filters tools, rate limits calls with counts kept in Redis, and puts an audit event for every call on a Redis stream, which audit-service saves to Postgres and lets a reviewer search. It reads the agent rules from Postgres, where admin-api manages them. GitHub Actions tests every change and publishes the images. The same parts also run on a local kind cluster, installed by a Helm chart, where an autoscaler runs 1 to 5 gateway copies; CI starts a kind cluster and calls tools through it on every change. On the cluster, Prometheus collects numbers from the gateway and the three Java services, Grafana shows them on one dashboard, and three alert rules cover slow and failing calls and a growing audit backlog. A Locust load test runs inside the cluster; its results are in `docs/results.md`. Sections marked *(planned)* describe parts that are not built yet.

## Problem

AI agents do work by calling tools over MCP (Model Context Protocol). When every agent connects straight to every tool server, there is no single place to decide which agent may use which tool, to stop one agent from flooding a tool, or to see afterwards who called what. The MCP spec says servers must control access and rate limit tool calls, but leaving that to each tool server means doing it again, slightly differently, in every one.

## Goals

- Agents connect to one address and see only the tools they are allowed to use.
- Every tool call, allowed or blocked, is recorded in an audit log.
- Each agent has a call rate limit that holds even when the gateway runs as several copies.
- Adding a tool server, in any language, needs no gateway code change.
- The system runs on a laptop Kubernetes cluster, with metrics and alerts.

## Non goals

- Being a real product. The data is fake and the deploy target is a laptop cluster.
- OAuth. Agents use simple keys; OAuth is a stretch goal.
- Inspecting or rewriting what tools return.
- Storing full tool inputs in the audit log. They can hold private data, so only their size is kept.

## Parts

| Part | Language | Status | Job |
|---|---|---|---|
| notes-server | Python | built | `search(query)` and `read(name)` over 20 sample notes. Port 8001. |
| sql-server | Python | built | `list_tables()` and `query(sql)`, read only, over the sample shop database in Postgres. Port 8002. |
| gateway | Python | built (Steps 2–3) | The single address agents use. Checks keys, filters tools, rate limits, audits, and forwards calls. Port 8000. |
| tickets-server | Java | built (Step 4) | `search(query)` and `get(id)` over 30 sample help desk tickets. Spring Boot with Spring AI. Port 8003. |
| postgres | (Postgres 18.7) | built (Step 5) | Holds two databases: `shop` (sample data for sql-server) and `toolgate` (the audit log and the agent rules). |
| redis | (Redis 8.8.6) | used since Step 11 | Holds the rate limit counts, shared by every gateway copy, and (since Step 12) the `audit` stream of events not yet saved. |
| admin-api | Java | built (Step 6) | REST API that manages agents, keys and rules in Postgres. Port 8090. |
| audit-service | Java | built (Step 12) | Saves audit events from the Redis stream to Postgres in batches, and answers `GET /audit` searches. Port 8091. |

All servers speak MCP version 2026-07-28 over Streamable HTTP at the path `/mcp`. In that version each request stands on its own, with no session kept between calls.

## How the gateway works (Step 2)

- The tool servers are listed in `toolgate.yaml`. The loader refuses a bad file with one clear message: a missing file, bad YAML, a duplicate name, a non-http URL, or a timeout that isn't a positive number.
- **Names.** Each tool is shown to agents as `<server>_<tool>`, for example `notes_search`. Server names may only use lowercase letters, digits and `-`. No `_` is allowed, so the gateway can split a name at the first `_` and always find the right server.
- **Listing.** The gateway asks all servers for their tools at the same time, with a 2 second limit for each. A slow or down server doesn't hold up the others. Its last known tools stay in the list, so a call to one gets "the sql server is unavailable right now" rather than "unknown tool".
- **Refreshing.** The gateway asks the servers again at most every 5 seconds. Without that limit, each `tools/list` or call to a made-up tool name made the gateway ask every server again, so one caller could flood all the tool servers. Found in the Step 2 bug hunt. The cost: a new tool on a server can take up to 5 seconds to show up.
- **Forwarding.** A call goes to the right server with its original tool name, with a 10 second limit, and the result comes back unchanged. Errors from the tool itself pass through. A timeout, a refusal or a server that is down each become a clear error result for the agent, never a crash.
- **MCP versions.** Agents can use either the older handshake versions or 2026-07-28. Logged during the Step 2 check: the SDK's own client used 2026-07-28, and MCP Inspector 2.18.0 used 2025-11-25. The gateway handled both. (Found in Step 4: Inspector has a per-server "Protocol Era" setting that defaults to Legacy; set it to Modern to use 2026-07-28.) Toward the tool servers the gateway always uses 2026-07-28.
- **Known cost.** The gateway opens a fresh upstream client for every forwarded call, which costs 2 HTTP requests to the tool server per call. It keeps the code simple and stateless. In the Step 11 load test the gateway used about 8 ms of CPU per call, the largest share of the cluster's CPU; reusing connections is the first thing to try if that matters.

## The rules (Step 3)

For each agent the rules hold: SHA-256 hashes of its keys, the tools it may use (patterns like `notes_*`), and its calls per minute. In Step 3 they lived in `policy.yaml`; since Step 6 they live in Postgres (see below). A request goes through four checks, in this order:

1. **Key.** A small piece of code in front of the MCP server reads `Authorization: Bearer <key>` on every HTTP request. It hashes the key and compares the hash to each agent's with a comparison that takes the same time whether or not the first characters match. No key or a wrong key gets `401` before MCP ever sees the request. The MCP SDK has its own bearer token support, but it is built for OAuth and needs an OAuth server address (`issuer_url`). OAuth is a stretch goal in the PRD, so we check keys ourselves.
2. **Rate limit.** Each agent has a token bucket: it holds up to `calls_per_minute` tokens and refills at that rate. Since Step 11 the bucket lives in Redis (see "Shared rate limits" below); before that it was in each gateway's memory. Every tool call takes a token, **including calls that end up blocked**, so an agent can't guess hidden tool names without limit. An empty bucket gets "rate limit reached ... slow down".
3. **Permission.** The tool list an agent gets shows only the tools it may use. Every call is checked again before it's forwarded, so guessing a hidden tool's name doesn't help. A hidden tool and a made-up name get the same "not permitted" answer, so the reply doesn't reveal which hidden tools exist.
4. **Forward**, as in Step 2.

**Audit log.** One Postgres row per tool call and per refused request: a call ID, time, agent, method, tool, outcome (`allowed`, `blocked` or `error`), reason, duration, and the size of the inputs in bytes. The inputs themselves are never stored, because they can hold private data. Error reasons from tool servers are cut to 200 characters, because they can echo parts of the inputs. `tools/list` requests are not audited, because they don't call any tool. Since Step 12 the gateway doesn't write the row itself; see "The audit queue (Step 12)".

**Why plain SHA-256 for keys:** slow password hashes such as bcrypt exist to stop guessing of short passwords that people choose. Our keys are 256-bit random strings (made by admin-api with Java's `SecureRandom`), which can't be guessed, so a fast hash is enough and keeps each request fast.

**Known gaps (accepted for now):**
- Requests with a wrong key aren't rate limited, because there's no agent to count them against. Each one also writes an audit row, so a flood of bad requests can grow the audit log. Guessing a key is not practical, but the flood is. Not addressed in Step 8 (the PRD's Step 8 doesn't cover it); a limit per caller address at the front door is one option for later.
- (Fixed in Step 11.) The rate limit lived in one gateway's memory, so two copies each kept their own count: in Step 8 the reader agent (30 calls a minute) got 60 of 60 calls through the front door. With the count in Redis, the same test gave 32 of 60.
- If an audit entry can't be written anywhere (since Step 12: neither to Redis nor straight to Postgres), the gateway logs the whole entry, counts it as `lost` and still returns the call's result. The call has already happened by then, so failing it would not undo it. A missing audit table at startup stops the gateway with a clear error.
- The audit log grows without limit. Step 12 put a queue in front of it, which takes the database off each call's path but keeps every row; nothing deletes old rows yet.
- Changing an agent's rate limit keeps the tokens it has saved, up to the new limit. Lowering a limit takes effect at once; raising it lets the bucket fill at the new rate rather than filling it at once.
- (Changed in Step 12.) Every tool call waited for its audit row in Postgres; if Postgres was down, each call waited up to 2 seconds. Now a call waits only for one XADD to Redis, which it already needs for the rate limit.

## tickets-server, the Java tool server (Step 4)

**Why a tool server can be in any language:** the gateway and a tool server only exchange MCP messages (JSON over HTTP), so the gateway never sees what language the server is written in. Adding tickets-server took two lines in `toolgate.yaml` and no change to the gateway's code.

- **Stack.** Java 25 (Temurin), Spring Boot 4.2.1, Spring AI 2.1.1, MCP Java SDK 2.2.1, built with the Maven Wrapper (`./mvnw`), which downloads a pinned Maven 3.10.3 and checks its SHA-256. The PRD says Spring AI 2.1.0; 2.1.1 is a bug fix release in the same line.
- **Tools.** Each tool is a method marked `@McpTool`, with its input marked `@McpToolParam`. Spring AI builds the tool's input schema from the method. The tickets live in `tickets.json` and are loaded once at startup into Java records.
- **No Host check.** Unlike the Python servers, tickets-server doesn't check the `Host` header (we tested it in Step 5; the `400` seen in Step 4 came from an incomplete test request, not a Host check). It does refuse requests from a web page on another site by their `Origin` (`403`), which is what blocks a browser attack.
- **Modern only.** `spring.ai.mcp.server.protocol=MODERN` means tickets-server speaks only 2026-07-28. A client using the older handshake versions gets `Missing required header: Mcp-Method`. This doesn't matter behind the gateway, which always speaks 2026-07-28 upstream. Agents that use an older version still work, because they talk to the gateway, not to tickets-server.
- **Structured output.** `generateOutputSchema = true` makes each tool also return its result as JSON with a schema, like the Python servers do. MCP needs that result to be an object, so `search` returns `{"matches": [...]}` instead of a bare list.
- **Read only hints.** All six tools (notes, sql and tickets) declare that they only read and don't reach outside services. Without these hints an MCP client must assume a tool might delete data. Found when Inspector labeled the tickets tools "destructive".
- **Errors.** A bad input, such as an unknown id, throws an exception, which Spring AI turns into an error result for the caller. Known quirk: Spring AI adds the message of the exception's root cause to its own message, so when there is no deeper cause the text appears twice, for example "no ticket with id 'T-9999'" on two lines. It's harmless, so we left it.

## How the tool servers protect themselves

The gateway will check who may call what, but each tool server still refuses unsafe input on its own. That way a bug in the gateway, or a caller that reaches a server directly, can't do much damage.

- **notes-server** loads every note into memory at startup. `read(name)` only accepts a name from that fixed set, so input like `../../etc/passwd` can't reach a file outside the notes folder.
- **sql-server** (since Step 5, on Postgres) has four layers:
  1. It logs in as `sql_reader`, a role that may only `SELECT` the three shop tables. It may not connect to the other databases or make temporary tables, which every role may do by default. Postgres checks this, whatever the query text says.
  2. Every transaction is read only, set both on the role and by sql-server.
  3. Each call may hold one statement only. Without this, `SET statement_timeout = 0; SELECT pg_sleep(100)` turns off the time limit for its second half; we tested it, and the sleep really ran. The query is sent as a prepared statement, which Postgres allows to hold only one command.
  4. At most 100 rows come back, and a query is stopped after 2 seconds (on the role and on each connection).

  Known gap: a query that is allowed but builds one huge value (for example `repeat('x', 500000000)`) can use a lot of memory before the time limit stops it. Acceptable while it only holds fake data and only the gateway can reach it.
- **tickets-server** has no write tools and keeps its tickets in memory. A search query may be at most 200 characters and an id at most 20, so one call can't make it do a huge amount of work. Like the Python servers it listens only on 127.0.0.1, and we checked that it refuses requests that come from a web page on another site (`403`).

## Containers and Postgres (Step 5)

- **Images.** One Dockerfile per service, each in two stages: the first installs libraries or builds the jar, the second gets only the finished result and the service's own files. Python services run on `python:3.14.11-slim-trixie`, tickets-server builds on `eclipse-temurin:25.0.5.1_2-jdk` and runs on `25.0.5.1_2-jre-alpine`. Every base image is pinned by tag and digest. Each service runs as user 10001, not root.
- **Compose.** `docker-compose.yml` runs the four services plus `postgres:18.7` and `redis:8.8.6`. Only the gateway (8000), admin-api (8090, since Step 6) and Postgres (5432, for tests and psql) are reachable from the computer, and only on 127.0.0.1. The tool servers are reachable only by the gateway. Our four containers can't write to their own files, have no Linux capabilities, and can't gain more rights.
- **Settings.** Every address and password comes from environment variables; passwords live only in `.env`. Inside Compose the gateway reads `toolgate.compose.yaml`, which names the servers by their Compose names (`http://notes:8001/mcp`).
- **Host check.** A server inside a container must listen on `0.0.0.0`, and the Python MCP SDK turns its `Host` header check off completely for that address. We always pass the check's settings ourselves (`common/http_settings.py`), with the service's own Compose name added through `ALLOWED_HOSTS`.
- **Health.** `/healthz` on the Python services and `/actuator/health` on tickets-server say only that the process is up. They don't check Postgres or the tool servers, because Kubernetes restarts a service whose check fails, and restarting it can't fix something else that is down. Since Step 10 the Java services serve health on a separate management port (tickets-server 9003, admin-api 9090; 9000 in Kubernetes), not on their main port; see "Monitoring".
- **Postgres setup.** `db/init.sh` runs once, when the Postgres volume is empty: it makes the `toolgate_gateway`, `sql_reader` and (since Step 6) `toolgate_admin` roles and loads `db/shop.sql` and `db/toolgate.sql` (called `audit.sql` in Step 5). `servers/sql/seed_db.py` writes `db/shop.sql` from the same fixed random seed as before, so the rows didn't change. The tests build fresh databases from the same SQL files.
- **Maven in Docker.** The JDK image has no `unzip`, so the Maven Wrapper downloads the `.tar.gz` but still checks it against the `.zip` checksum, and always fails. The Dockerfile downloads Maven 3.10.3 itself with `ADD --checksum` instead.

## The admin API (Step 6)

admin-api is a Spring Boot 4.2 service on port 8090 with Spring Web, Spring Data JPA, Flyway, Bean Validation and Actuator. It is the only way to change the agent rules.

| Request | What it does | Errors |
|---|---|---|
| `POST /agents` `{"name", "calls_per_minute"}` | Adds an agent with no tools and no keys. `201`. | `400` bad input, `409` name taken |
| `GET /agents` | Lists agents with their tools and keys (id, on or off, times). Never shows a key or its hash. | |
| `PUT /agents/{name}/tools` `{"tools": [...]}` | Replaces the agent's tool patterns. | `400`, `404` |
| `PUT /agents/{name}/rate-limit` `{"calls_per_minute"}` | Sets calls per minute, 1 to 100000. | `400`, `404` |
| `POST /agents/{name}/keys` | Makes a key with `SecureRandom`, stores its SHA-256 hash, and shows the key once. `201`. | `404` |
| `DELETE /keys/{id}` | Turns the key off. | `400`, `404` |

- **Tables.** Flyway makes four tables in their own `admin` schema of the `toolgate` database: `agents`, `agent_keys` (hash, made, turned off), `agent_tools` and `admin_log`. The migration file also holds the rules as Postgres `CHECK`s, so a bad name, hash, pattern or limit can't get in even past the API. Hibernate only checks that the Java classes match the tables (`ddl-auto=validate`); it never changes them.
- **Who may do what.** admin-api logs in as `toolgate_admin`, which owns the `admin` schema and nothing else: it can't read the audit log or the shop data. The gateway's user gets read only rights on every table in that schema, through default privileges set in `db/toolgate.sql`, so a later migration's tables are readable too.
- **The admin token.** Every request needs `Authorization: Bearer <ADMIN_TOKEN>`, checked by a servlet filter with a constant time comparison. admin-api refuses to start with no token or one shorter than 32 characters. Until Step 10, `GET /actuator/health` (and from Step 8 the two probe paths) worked without it, matched on the exact path so tricks like `/actuator/health/../../agents` still needed the token. Since Step 10 all of `/actuator` is on the separate management port, which the filter doesn't cover, so the admin port has no exceptions at all: every request on it needs the token.
- **`DELETE` turns a key off instead of erasing it.** A change from the PRD, agreed before building: the row keeps when the key was made and when it was turned off, which is the history an audit needs.
- **`admin_log`.** Each change and its log row are saved in one transaction, so neither can exist without the other. Failed requests, and requests that set a value to what it already is, change nothing and log nothing. A key appears in the log only by its id.
- **Strict input.** JSON is read strictly: `1.5`, `"5"`, a field sent twice, an unknown field and anything after the JSON object are all refused with `400`. Jackson's defaults would have stored `1`, `5`, the second value, and silently ignored the rest (found in the bug hunt). Bodies over 64 KB are refused.
- **Postgres down.** admin-api answers `503` within about 3 seconds (the connection pool's wait, down from its default 30), and its health check stays `UP`, like the other services' (both found in the bug hunt).
- **Starting data.** `policy.yaml` now holds only the starting agents' names, tools and limits. `scripts/seed_agents.py` creates them through the API and asks it for a key for each agent that has none, printing the keys once. It can't bring over old keys, because the API only hands out keys it makes itself; an endpoint that accepted a ready-made hash would be one more way in.

### How the gateway gets the rules

The gateway reads `admin.agents`, the keys that are on, and `admin.agent_tools` in one read only transaction, so it never sees half of a change. A background thread repeats this every 10 seconds (`TOOLGATE_RULES_REFRESH_SECONDS`, 1 to 300), on a fixed schedule measured from the start of each read. Each request uses whichever set of rules is current; swapping in a new set is one assignment, so a request never sees a mix. If a read fails, the gateway keeps the last rules and logs a warning. At startup it must load the rules once, or it stops with one clear line.

When a rate limit changes, the agent's bucket switches to the new limit: time before the change refills at the old rate, saved tokens above the new limit are dropped.

## CI/CD (Step 7)

One workflow, `.github/workflows/ci.yml`, with four jobs (the kubernetes job came in Step 9):

- **python:** installs `requirements-dev.txt` on Python 3.14.11 (the same as the images), runs `ruff check`, starts the Compose Postgres with passwords made for that run, and runs pytest with `--cov-fail-under=80`.
- **java:** for each Java project, `./mvnw verify` on Temurin 25.0.5: compiles, runs JUnit (Testcontainers starts its own Postgres), and JaCoCo fails the build under 80% line coverage.
- **kubernetes:** installs the pinned kind, kubectl and Helm with `scripts/install-k8s-tools.sh`, runs `k8s/check-chart.sh` (since Step 10 that includes `promtool` tests of the alert rules), writes a throwaway `.env`, runs `make up` (the same command as on a Mac, which since Step 10 also installs the monitoring stack) and then `k8s/check.sh` (since Step 10 that also asks Prometheus whether the numbers and alerts arrived). Only on failure it prints pods, events and the last log lines. It runs next to the test jobs, not after them, so a broken chart shows up as soon as a broken test.
- **images:** runs only after both test jobs pass. For each of the five services: build, scan with Trivy, and on pushes to `main` publish to `ghcr.io/<owner>/toolgate-<service>:<commit SHA>`. Pull requests build and scan but never publish.

Choices:

- **Triggers.** Every pull request and every push to `main`, not every push to every branch: each change reaches `main` through a pull request (branch protection), so it is tested there, and again once merged. Testing every branch push too would run the same code twice.
- **Pinned to full SHAs.** Every action, with its version in a comment. Trivy's own action tags were taken over in March 2026; a SHA can't be moved.
- **Least privilege.** The workflow's token may only read the repo. Only the images job may write packages, and it publishes only on `main`. Checkout doesn't keep the token in `.git/config`. No secrets besides GitHub's built-in token.
- **Scan before publish.** Each image is built into the runner first and scanned; only a clean image is pushed.
- **Trivy fails on fixable critical holes only** (`ignore-unfixed`). A critical hole with no fix yet in a base image can't be fixed by any change of ours, and failing on it would block every build until the base image's makers fix it. Those are listed in the log by a second scan that doesn't fail. Agreed with Amos before building.
- **Coverage counts only real code**, every file of it, including files no test imports. Tests themselves aren't counted. Starting coverage: Python 85% (the hand-run `demo_agent.py` has no test), tickets-server 92%, admin-api 94%.
- **Ruff** runs its default rules except three that ask for shorter one-line forms (merged `with` blocks, `enumerate`, `max()`), which this project writes out step by step on purpose. Two deliberate `except Exception` catches in the gateway carry a `noqa` comment saying why.

## Kubernetes on kind (Steps 8 and 9)

Everything runs in the `toolgate` namespace. In Step 8 it was one plain YAML file per part; since Step 9 a Helm chart, `charts/toolgate`, makes them (see "The Helm chart" below). `k8s/up.sh` makes the rest from the real files, before it installs the chart: the `toolgate-db` ConfigMap from `db/` and the `toolgate-secrets` Secret from eight values in `.env` (Step 11 added `REDIS_PASSWORD`, Step 12 `AUDIT_DB_PASSWORD` and `AUDIT_TOKEN`).

| Part | Kind | Copies | Notes |
|---|---|---|---|
| postgres | StatefulSet + headless Service | 1 | 1 Gi disk of its own; `db/init.sh` sets it up on first start, as in Compose |
| redis | StatefulSet (since Step 12) | 1 | Rate limit counts (since Step 11) and the audit stream (since Step 12); 1 Gi disk for its append-only file; password from the Secret |
| notes, sql, tickets | Deployment | 1 each | No route from outside |
| admin-api | Deployment | 1 | No route from outside; reached with `kubectl port-forward` |
| audit-service | Deployment | 1 | No route from outside; reached with `kubectl port-forward` |
| gateway | Deployment | 1 to 5 | The only part behind the front door; the autoscaler sets the count (since Step 11) |

- **Same locks as Compose** for our services: user 10001, read-only files, no Linux capabilities, no privilege escalation, plus the default seccomp profile. Each pod also gets no Kubernetes API token (`automountServiceAccountToken: false`), and `enableServiceLinks: false`, so Kubernetes doesn't add variables like `REDIS_PORT` that can clash with settings programs read.
- **Probes.** Python services: `/healthz` for readiness and liveness. Java services: Spring Boot's `/actuator/health/liveness` and `/readiness` (on the `metrics` port since Step 10), with a startup probe allowing 60 seconds. Postgres: `pg_isready` over TCP, so it isn't ready until the first-start scripts finish. Bug found: admin-api's token check only let `/actuator/health` through, so Kubernetes' liveness probe got 401 and kept restarting a healthy admin-api. Fixed by allowing the two probe paths exactly (still GET only, still refusing path tricks), with a test that failed first.
- **Start order.** Kubernetes has no `depends_on`. The gateway, admin-api and audit-service exit while Postgres, admin-api's tables or (since Step 12) the audit table aren't there yet, and Kubernetes restarts them until they are: a fresh start shows two to four restarts, then everything is ready in about a minute.
- **Images** are loaded with `kind load docker-image` and use `imagePullPolicy: Never`, so pods run exactly what was built locally. A rebuilt image keeps its `:dev` tag, so in Step 8 the pods kept running the old one until the Deployment was restarted by hand, and the README's "run it again after rebuilding an image" was wrong (checked in Step 9: the new image reached the node, the pod didn't change). Since Step 9, `up.sh` passes each image's ID to the chart, which puts it on the pods that use it, so `make up` after a rebuild replaces exactly those pods.

### The front door on a Mac

The PRD's plan: Gateway API, served by cloud-provider-kind. Two problems came up with Colima, and the setup works around both:

- **cloud-provider-kind runs as a container** (its official image, pinned by digest), not as a program: on macOS the program needs `sudo`.
- **Envoy's admin page was open to the local network.** cloud-provider-kind runs each Gateway as an Envoy container and always publishes all its ports, the admin page included, on every address. Colima turned that into a port open on the Mac's Wi-Fi address (checked: HTTP 200 from the LAN address, with the macOS firewall off). Docker's daemon-wide `ip` setting doesn't help, because it only covers Docker's default network (tried, and checked). The fix: the cluster runs on its own Docker network, `toolgate-kind`, created with `com.docker.network.bridge.host_binding_ipv4=127.0.0.1`, so every port published on it binds to 127.0.0.1 only. kind and cloud-provider-kind are pointed at it with `KIND_EXPERIMENTAL_DOCKER_NETWORK`. `up.sh` checks Envoy's published ports after every run and deletes the Gateway if any is open beyond this computer.
- **The mapped port didn't work.** cloud-provider-kind's own port mapping publishes Envoy's port, but Colima connects to it over IPv6 and Envoy only answers on IPv4, so every call got an empty reply. Instead, a tiny `socat` container (`toolgate-front-door`, read-only, no capabilities, user nobody) listens on `127.0.0.1:8080` and forwards to the Gateway's IPv4 address on the cluster's network.

### The Helm chart (Step 9)

`charts/toolgate` holds the Step 8 YAML as templates, with every setting that differs between parts in `values.yaml`. `make up` runs `docker compose build` and `k8s/up.sh`, which installs it with `helm upgrade --install`, so the same command installs and upgrades. `make down` deletes the cluster and its helper containers.

- **Tool servers are a list.** Each entry in `toolServers` (name, image, port, `python` or `spring`, and optional variables) becomes a Deployment, a Service and a line in the gateway's `toolgate.yaml`, which the chart now builds instead of reading `toolgate.compose.yaml`. The chart sets `PORT` from the entry, so the port in `values.yaml` is the one the program listens on. Adding a server is one entry and `helm upgrade`: tested by adding `wiki` (a second notes-server on port 8004); its tools appeared for an agent allowed `wiki_*` and were refused for the reader, and `helm rollback` removed it again.
- **The gateway notices a new list.** It reads `toolgate.yaml` once, when it starts, so the gateway's pods carry a checksum of that ConfigMap. A changed list changes the checksum, and `helm upgrade` replaces the two gateway pods one at a time (Kubernetes' default for two copies: one new pod first, then one old pod removed). Tested: 52 calls during such an upgrade, 0 failed. An upgrade with no changes replaces nothing (tested).
- **Mistakes stop the install.** The chart refuses a tool server list the gateway couldn't use, with a clear message: a bad or repeated name, a name another part already has, a missing image, a bad port, an unknown runtime, or an empty list. `k8s/check-chart.sh` tries each one. The empty list was a bug found in the bug hunt: the chart accepted it, `helm upgrade` reported success, and the gateway would have refused to start.
- **Secrets stay out of Helm.** Helm keeps every revision's values and objects in the cluster for `helm rollback`, so the passwords never go through it: `up.sh` makes the Secret with kubectl, and the chart only names it. Checked: none of the five values appear in any release record (Step 9).
- **Fixed names.** Objects are called `gateway`, `postgres` and so on, not `<release>-gateway`, because the services find each other by those names, as in Compose. So there is one ToolGate per namespace.
- **Uninstall keeps the data.** `helm uninstall` leaves the Postgres disk (Kubernetes keeps a StatefulSet's disks), the Secret and the `toolgate-db` ConfigMap. Tested: after uninstall and `make up`, the old keys still worked.
- **Our own Postgres and Redis templates**, from the official images, as the PRD says, instead of Bitnami's charts.
- **Step 8 leftovers.** Helm won't take over objects that kubectl made. `up.sh` checks for them and says to run `make down` first, instead of Helm's unclear error.

## Monitoring (Step 10)

```mermaid
flowchart LR
    gateway["gateway x2<br/>:9000/metrics"] --> prom["Prometheus<br/>every 15 s"]
    tickets["tickets-server<br/>:9000/actuator/prometheus"] --> prom
    adminapi["admin-api<br/>:9000/actuator/prometheus"] --> prom
    auditsvc["audit-service<br/>:9000/actuator/prometheus"] --> prom
    prom --> grafana["Grafana<br/>ToolGate dashboard"]
    prom -->|3 alert rules| am["Alertmanager"]
```

- **Stack.** kube-prometheus-stack 96.11.1 in its own `monitoring` namespace, installed by `k8s/up.sh` before ToolGate's chart (whose ServiceMonitors and PrometheusRule need the types it adds). Settings in `k8s/monitoring-values.yaml`: node-exporter, kube-state-metrics, the built-in Kubernetes alerts and dashboards and the scraping of Kubernetes' own parts are off. They cost memory in a 6 GB VM, ToolGate doesn't use them, and several of the built-in alerts fire on kind for reasons unrelated to ToolGate. Collection and rule checks every 15 seconds, one day of history.
- **Pinning.** Helm 4 can't pin an OCI chart by digest (it compares the OCI manifest's digest with the chart file's and always fails), so `up.sh` downloads the chart by version and checks the file's SHA-256, which matches the file attached to the chart's GitHub release. All six images are pinned by digest, each read twice: with `docker buildx imagetools inspect` and from the registry's own manifest header.
- **Separate metrics port.** The numbers name agents and tools, so they are not served where agents can reach them. The gateway serves `/metrics` on 9000; the front door routes only to 8000. Spring Boot serves all of `/actuator` (health and Prometheus) on its management port, which also listens on 127.0.0.1 only when run outside a container (Spring's default for that port is every address). In Kubernetes every pod uses 9000, from `metricsPort` in `values.yaml`; the chart refuses a tool server on that port.
- **Gateway metrics** (`gateway/metrics.py`, `prometheus-client` 0.27.0, its own registry so tests can build many gateways):

  | Metric | Labels | Notes |
  |---|---|---|
  | `toolgate_tool_calls_total` | agent, tool, outcome | Every call that reached the agent rules. A tool name the gateway doesn't know is labelled `unknown`, so made-up names can't create unlimited series in Prometheus. The label is taken after forwarding: before it, a fresh gateway hasn't fetched any tool lists and every name looks unknown (found by a test). |
  | `toolgate_tool_call_duration_seconds` | tool | Only calls sent to a tool server. Blocked calls answer in microseconds and would hide slow servers. Prometheus's default buckets, which include 0.5 s exactly, the alert's line. |
  | `toolgate_blocked_calls_total` | reason | `not_permitted`, `rate_limited`, `bad_key`. `bad_key` counts every refused HTTP request, not only tool calls, because the key is checked before the request is read. |
  | `toolgate_upstream_errors_total` | server, kind | `unavailable`, `timeout`, `rejected`, and `tool_error` (the tool answered with an error, usually bad input). |
  | `toolgate_audit_writes_total` | path | Since Step 12: `queue` (the Redis stream), `database` (straight to Postgres because Redis failed) or `lost` (both failed). All three start at 0. |

- **Java metrics.** Micrometer's Prometheus registry (1.18.1, from Spring Boot's list) adds JVM and HTTP request numbers to tickets-server, admin-api and audit-service. Only audit-service has its own: `toolgate_audit_backlog` (events waiting in the stream, read from Redis on each scrape, -1 when Redis can't be asked) and counters for events saved, already saved (`repeated`), claimed from a stopped copy, moved to `audit-dead`, and failed rounds.
- **Alerts** (`templates/monitoring.yaml`, thresholds in `values.yaml`):
  - `ToolGateSlowCalls`: p99 of forwarded calls above 500 ms for 2 minutes (warning).
  - `ToolGateFailingCalls`: more than 5% of forwarded calls failing for 2 minutes (critical). Failing means `unavailable`, `timeout` or `rejected`, and since Step 11 also calls refused because Redis couldn't be reached (found in the Step 11 bug hunt: those calls never reach a tool server, so a Redis outage failed every call and the alert stayed quiet). Blocked calls are left out of both sides of the ratio, so a flood of blocked calls can't hide real failures; `tool_error` is left out because it is the agent's input, not an outage. With no traffic the ratio has no value and nothing fires.
  - `ToolGateAuditBacklog` (Step 12, critical): for 5 minutes, either more than 1,000 events waiting and the backlog still growing, or audit-service reporting -1 (it can't read Redis), or no audit-service numbers at all (nothing is saving events). A large backlog that is shrinking or steady is audit-service catching up, so it doesn't fire.
  - All three are tested with `promtool test rules` (`k8s/alert-rules-test.yaml`, thirteen cases). Each rule was broken on purpose once to check the tests catch it.
- **Dashboard.** `dashboards/toolgate.json`, four panels, with the Prometheus data source as a variable so the file imports into any Grafana. A chart can only read its own folder, so `up.sh` loads the file as a ConfigMap that Grafana's sidecar picks up. Grafana's stored copy matched the file except for the `id` Grafana assigns.
- **Checks.** `k8s/check.sh` asks Prometheus, through a port-forward, whether the gateway, admin-api, audit-service and tickets-server targets are up, whether all three alerts are loaded and whether the calls it just made were counted. Removing the gateway ServiceMonitor's `release` label made it fail with "no healthy gateway target".
- **Access.** Grafana, Prometheus and Alertmanager have no route from outside the cluster; they are reached with `kubectl port-forward` on 127.0.0.1. Grafana's admin password comes from `.env` through a Secret made by `up.sh`, so it isn't in any values file or in Helm's history.
- **Known gap.** Alertmanager has no receiver: alerts show on its page and go nowhere else (see `docs/postmortems/2026-12-28-sql-server-down.md`).
- **The drill.** With sql-server scaled to zero, `ToolGateFailingCalls` went pending after about 30 seconds and fired 2.5 minutes after the break. Latency didn't move, because refused connections fail fast; only the error alert catches that kind of outage.

## Scaling and load (Step 11)

### Shared rate limits

- **Where.** Each agent's bucket is a Redis hash, `toolgate:rate:<agent>`, with the tokens left, the time of the last call and the capacity. A small Lua script reads it, refills it, takes a token and writes it back. Redis runs a script all at once, so two gateway copies can't both take the last token. Tested with 50 calls at once from 5 copies for an agent allowed 20: 20 or 21 got through. The same test against a version that read and wrote in two steps let all 50 through.
- **Clock.** The script uses Redis's own clock (`TIME`), so copies with slightly different clocks still agree. Tests pass their own time instead.
- **Cleanup.** Each key expires 61 seconds after the agent's last call. Any bucket is full again after 60 seconds, so a missing key and an old one mean the same thing.
- **When Redis is down,** the gateway refuses tool calls with "the gateway can't check rate limits right now; try again shortly", logs the error, counts it in `toolgate_rate_limit_errors_total` and writes an audit row. The alternative was to let calls through with no limit, which would turn a Redis outage into an open door. Agreed with Amos. A Redis call gives up after 1 second (it was 0.5 s until the load test, below). The gateway checks Redis once when it starts and refuses to start without it, as it does for Postgres.
- **Password.** Redis now needs a password, in Compose and on the cluster. It goes to `redis-server` on standard input, so it doesn't show in the process list. Health checks use `REDISCLI_AUTH` and look for `PONG`, because `redis-cli ping` exits 0 even when the password is wrong (checked).

### Resources and the autoscaler

- **Requests and limits** for every container are in `values.yaml`. They started from `kubectl top` at idle and were adjusted after the load test. `k8s/check-chart.sh` fails if any container in the chart lacks a CPU or memory request or limit.
- **The gateway's CPU request** is 250m. It started at 100m, and the autoscaler then ran 5 copies at only 25 calls a second, because each call costs the gateway about 8 ms of CPU.
- **Java** gets `-XX:MaxRAMPercentage=75`. By default the JVM uses only a quarter of the container's memory limit for its heap.
- **metrics-server** v0.9.2, installed by `up.sh`, its manifest checked by SHA-256 and its image pinned by digest. It runs with `--kubelet-insecure-tls`, because kind's kubelet certificates aren't signed for the node's address. That flag is for a local cluster only.
- **The autoscaler** (`HorizontalPodAutoscaler`) keeps the gateway between 1 and 5 copies, adding copies above 70% of the CPU request. With it on, the chart leaves out the Deployment's `replicas`, so a `helm upgrade` doesn't reset the count the autoscaler chose.
- **Health checks** wait 2 seconds (readiness) and 5 seconds (liveness) instead of Kubernetes' 1 second. Under load, with every CPU busy, many healthy pods missed the 1-second limit at the same moment.

### Load test

- `loadtest/locustfile.py` with Locust 2.49.0, run by `k8s/loadtest.sh USERS MINUTES` as a Kubernetes Job in headless mode, aimed at the gateway's Service inside the cluster. Nine in ten fake agents are analysts that list tools and call all six; one in ten is a reader that also tries `sql_query`, which must be refused. Every answer is checked, not just its HTTP status: a wrong tool list, a tool error or a refusal for the wrong reason counts as a failure.
- The load test uses two agents of its own (`k8s/loadtest-agents.yaml`) with a limit of 100,000 calls a minute, so the test measures the gateway rather than its rate limit. Their keys are made once and kept in a Secret.
- `k8s/loadtest.sh` also records how many gateway copies were ready and asks Prometheus for the gateway's own p99, so the client's view and the server's view can be compared.
- The numbers describe a laptop: kind on one node in a 4-CPU, 6 GB Colima VM, with the load test running on the same CPUs. Results are in `docs/results.md`.

### Rolling upgrades without failed calls

A plain rolling upgrade of the gateway under 50 agents failed 24 calls. Two things fixed it:

- **Lame duck mode.** On SIGTERM, uvicorn (0.58) keeps serving for 5 seconds, still accepting new connections, while every answer tells the client to close its connection (`timeout_lame_duck`). Kubernetes takes the pod out of the Service at the same moment, but that takes a moment to reach everyone, and a client that reuses its connection would keep sending calls to the old copy. Within the 5 seconds each client reconnects and reaches a copy that is staying. A `preStop` sleep alone got the failures down to 1, a connection that the old copy closed just as a call was sent on it.
- **A shutdown limit.** After the 5 seconds, uvicorn waits up to 20 seconds for calls in progress (`timeout_graceful_shutdown`), longer than the 10-second limit for a tool call. The pod's `terminationGracePeriodSeconds` is 35.

`k8s/upgrade-under-load.sh` runs the load test, rebuilds the gateway image after a minute and runs `up.sh` (`helm upgrade`), then checks every old copy was replaced.

### New copies get calls too

Found while rehearsing the demo, after Step 12. Kubernetes spreads *connections* over the gateway copies, not calls, and an agent sends all its calls over one connection that it keeps open. In a load test that started at 1 copy, all 100 agents connected to that copy within 10 seconds; the autoscaler added 4 more, and they got no calls at all, while the first did all the work. Step 11's numbers weren't affected, because each of those runs started with the copies already there.

So the gateway closes connections once they are 30 seconds old (`gateway/connection_age.py`): the next answer on such a connection says `Connection: close`, the agent opens a new one, and Kubernetes may send it to any copy. It is the same mechanism uvicorn's lame duck mode uses on shutdown, applied all the time. The connection is known by the client's address and port; entries for connections that went away are dropped after a minute unused. The cost is one new connection per agent every 30 seconds. MCP here keeps no session in the gateway, so an agent can move between copies at any call.

## The audit queue (Step 12)

Until Step 11 the gateway wrote each audit row to Postgres before it answered the agent. Since Step 12 the gateway is the producer and audit-service the consumer of a Redis stream named `audit`:

```mermaid
flowchart LR
    gw["gateway"] -->|"XADD audit (one event per call)"| stream[("Redis stream<br/>audit")]
    gw -.->|"only if Redis fails"| pg[("Postgres<br/>audit.audit_log")]
    stream -->|"XREADGROUP, up to 100"| svc["audit-service"]
    svc -->|"one batch insert,<br/>ON CONFLICT DO NOTHING"| pg
    svc -->|"then XACKDEL"| stream
    reviewer["security reviewer"] -->|"GET /audit + AUDIT_TOKEN"| svc
```

- **The event.** The gateway gives every call a random UUID, the call ID, and the time the call ended, then sends the fields with one `XADD` (`gateway/audit_queue.py`). The call waits only for that command, on the same Redis connection the rate limit already uses. A missing value (no agent for a bad key, for example) is left out of the event, because Redis can't store "no value".
- **If Redis can't take it,** the gateway writes the row straight to Postgres with the same call ID, and counts `database` in `toolgate_audit_writes_total`. Agreed with Amos. When Redis is down, tool calls are refused anyway (Step 11), but each refusal still needs its row. A timeout doesn't prove the `XADD` failed, so an event can reach both Redis and Postgres; the unique call ID keeps that to one row.
- **Who owns the table.** audit-service, which logs in as a new role, `toolgate_audit`, and makes `audit.audit_log` with Flyway, as admin-api does with its tables. A change from the PRD, agreed with Amos: until Step 11 the table was made by `db/toolgate.sql`, which only runs on an empty database, so a new column would never reach an existing one. The migration grants the gateway `INSERT` and `SELECT` on that one table (for the fallback and for its tests); a default privilege on the schema would also have covered Flyway's own history table. `db/upgrade-step12.sql` adds the role and schema to a database made before Step 12, and leaves the old `public.audit_log` as it was.
- **Reading in batches.** One loop on its own thread (`AuditStream.java`). Each round reads up to 100 events as a member of the consumer group `audit-service`, saves them with one `JdbcTemplate.batchUpdate`, and only then acknowledges them. The PRD named Spring's `StreamMessageListenerContainer`; we checked its jar (Spring Data Redis 4.2.1) and its listener only has `onMessage(record)`, one record at a time, which doesn't fit "save a batch, then acknowledge it". A blocking read (`BLOCK`) also takes a new Redis connection for each call in Spring Data Redis, so the loop reads without blocking and pauses 200 ms when the stream is empty.
- **Acknowledge and delete.** A change from the PRD, agreed with Amos: audit-service sends `XACKDEL` (Spring's `acknowledgeAndDelete`), which acknowledges the events and deletes them from the stream in one command. With only `XACK` every saved event would stay in Redis forever, so its memory and its append-only file would keep growing. Nothing ever trims the stream with `MAXLEN`, which could drop events nobody has saved. Because saved events are deleted, the stream's length is exactly the backlog.
- **Crashes.** Events read but not acknowledged stay in the group's pending list. Each round first reads this copy's own pending events (from ID `0`), which covers a failed batch insert and a container restarted under the same name. Every 10 seconds it also asks `XPENDING` for events another consumer has left alone for over 30 seconds and takes them with `XCLAIM`, which covers a pod replaced under a new name (in Kubernetes the consumer name is the pod's name). Spring Data Redis has no call for `XAUTOCLAIM`, as the PRD said. 30 seconds is long enough that a copy still working on its batch keeps it.
- **Saving twice is harmless.** `call_id` is unique, and the insert says `ON CONFLICT (call_id) DO NOTHING`, so an event saved, then claimed and saved again after a crash, is still one row. audit-service counts those as `toolgate_audit_repeated_total`.
- **Events that can't be saved** (a missing call ID, an unknown outcome: only a gateway bug could make one) are moved to a second stream, `audit-dead`, with the problem written next to them, and counted. Otherwise one bad event would fail its batch on every retry and block everything behind it.
- **Redis must keep the events.** Redis now writes every change to its append-only file, flushed to disk once a second (`appendfsync everysec`, Redis's default), on a volume in Compose and a 1 Gi disk of its own in Kubernetes, where it became a StatefulSet. A Redis crash can lose up to about one second of events that the gateway already counted as sent; `always` would lose none but write to disk on every event. Agreed with Amos. Redis also refuses new writes past `maxmemory` 160 MB (limit 256 Mi), instead of being killed for using too much memory; the backlog alert fires long before.
- **Redis's CPU.** Every tool call now waits on Redis twice: the rate limit, then the audit event. Redis uses little CPU, but when the node is busy, Kubernetes shares CPU by what each pod asked for, and at 50m Redis waited its turn long enough for gateway calls to time out under the load test. It asks for 250m now; `docs/results.md` has the before and after.
- **A stream that disappears.** Bug found by the tests: if the stream or the group is gone (a Redis that lost its data, or a deleted key), every read fails with `NOGROUP`, and the loop had remembered that it already made the group. It now makes the group again after `NOGROUP`.
- **The search API.** `GET /audit` on port 8091, with `agent`, `tool`, `outcome`, `from` (included) and `to` (not included, both ISO 8601 with an offset), `limit` (1 to 500, default 50) and `cursor`. Newest first. Pages follow the last row's `(time, id)`, given back as an opaque `next_cursor`, not `OFFSET`, so rows saved while someone pages can't make a row appear twice or be skipped. It needs `Authorization: Bearer <AUDIT_TOKEN>`, a token separate from admin-api's, so a reviewer can read the log without being able to change agents. Health and Prometheus are on the management port, as for admin-api.
- **One copy.** audit-service runs as one pod. A second would share the work through the consumer group without any change, but one keeps up with the load test (see `docs/results.md`).

Before-and-after numbers and the crash test are in `docs/results.md`.

## Tradeoffs

**1. Python for the gateway, Java for three services.** Python is the language I already know, and the MCP docs list its SDK as Tier 1 (the Java SDK is Tier 2), so the gateway, the core of the project, gets built without also learning a new language. Java was named in 10 of the 16 internship postings I read, so the tickets server, admin API and audit service are in Java. The cost is two toolchains (pip and Maven), two test setups and two sets of Docker images. It also proves something useful: the gateway only speaks MCP, so it doesn't care what language a tool server uses.

**2. Tool servers stay separate from the gateway.** Each tool server is its own program, and only the gateway talks to them. A slow or crashing tool server can't take down the gateway or the other servers, each can be scaled and deployed on its own, and adding one is a settings change. The cost is an extra network hop on every call, and one more program to run per tool server. The PRD sets a target of under 20 ms added per call at p99; see `docs/results.md`.

**3. Tests need a running Postgres.** The tests use the same Postgres as the real system, so they can't pass with SQLite while the real thing breaks, and the read only rules are tested against Postgres itself. The cost: `docker compose up -d postgres` before `pytest`, and CI will need a Postgres service (Step 7).

**4. Rules are read every 10 seconds, not on every call.** Reading them on a timer keeps the database out of every tool call: no extra query per call, and a slow or restarting Postgres doesn't slow calls or lock agents out. The cost: a change takes up to 10 seconds to reach the gateway, so a key you turn off keeps working for up to 10 seconds (in six timed tries it was refused after 1.8 to 6.5 seconds), and a new key works only after the next read. The PRD said 30 seconds; we chose 10 to shorten that window, at the cost of one small set of queries every 10 seconds per gateway. Reading on every call would close the window completely but put Postgres in the path of every request.

**5. The audit log goes through a queue.** The agent gets its answer without waiting for Postgres, and a slow or restarting Postgres no longer slows tool calls: events wait in Redis and are saved when it is back. The cost: a row shows up a moment after the call (`saved_at` minus `time`; about 0.1 to 0.2 seconds when idle), a reviewer searching right after a call may not see it yet, and we now depend on Redis to hold events until they are saved, so Redis needs a disk, a memory limit and an alert, and a Redis crash can lose up to about a second of events. It is also one more service to run and watch.

## Decisions log

- **Step 1:** Each server is a single module run as a script, with names like `notes_server.py`, not packaged. Different names keep the two test suites from importing the wrong `server` module.
- **Step 1:** `sample.db` is not committed. `seed_db.py` rebuilds it, with a fixed random seed so the rows are always the same. (Step 5: replaced by the committed `db/shop.sql`, still made by `seed_db.py`.)
- **Step 2:** The gateway uses the low-level MCP `Server` instead of `MCPServer`, because its tool list changes at run time and comes from other servers rather than from Python functions.
- **Step 2:** Tool names use `_` between server and tool (`notes_search`), so server names can't contain `_`.
- **Step 2:** Tool lists are refreshed at most every 5 seconds (see above).
- **Step 3:** Keys are checked in our own small layer in front of the MCP app, not with the SDK's OAuth-based bearer support.
- **Step 3:** Blocked calls use up rate limit tokens.
- **Step 3:** Requests that arrive while a tool refresh is running wait for it instead of skipping it (bug found in the Step 3 bug hunt).
- **Step 4:** tickets-server uses Spring AI's MCP starter, not the plain MCP Java SDK. It's the path the PRD names, and the annotations keep each tool to one method.
- **Step 4:** Maven runs through the Maven Wrapper (`./mvnw`) so everyone gets the same pinned Maven without installing it. The PRD's done check says `mvn test`; `./mvnw test` is the same thing with the pinned version.
- **Step 4:** Every tool declares itself read only (bug found in the Step 4 bug hunt).
- **Step 5:** Postgres 18.7, not 19.0: 19.0's first image came out the day we chose, and 18.7 has a year of fixes.
- **Step 5:** Colima instead of Docker Desktop to run Docker on the Mac: free, open source and lighter on disk.
- **Step 5:** sql-server opens a new Postgres connection for each call; the gateway keeps a small pool for audit writes and tests each connection before use (bug found in the Step 5 bug hunt).
- **Step 5:** Runtime and test libraries are split (`requirements.txt` and `requirements-dev.txt`), so the images don't carry pytest.
- **Step 6:** The gateway refreshes the rules every 10 seconds, not the PRD's 30 (Amos's choice), so a turned off key stops working sooner.
- **Step 6:** `DELETE /keys/{id}` turns a key off and keeps its row, instead of deleting it.
- **Step 6:** The setup script makes new keys rather than importing old hashes; `policy.yaml` no longer holds hashes.
- **Step 6:** The agent tables live in an `admin` schema owned by admin-api's own database user, so Flyway never touches the audit log and the gateway can only read the rules.
- **Step 6:** No Spring Security: one admin token checked by a small filter is all the PRD asks for, and is easier to read and test.
- **Step 7:** CI runs on pull requests and pushes to `main`, not on every push to every branch.
- **Step 7:** Trivy fails only on critical holes that have a fix (`ignore-unfixed`); unfixed ones are listed.
- **Step 7:** `ruff check` only, not `ruff format`: the PRD asks for the linter, and reformatting 23 files would have buried real changes.
- **Step 8:** plain YAML plus a script (`k8s/up.sh`) that makes the ConfigMaps and Secret from the real files, instead of copying `db/` and `toolgate.yaml` into YAML. Helm replaces it in Step 9.
- **Step 8:** the cluster runs on its own Docker network that binds published ports to 127.0.0.1, because cloud-provider-kind exposed Envoy's admin page to the local network.
- **Step 8:** a socat forwarder on `127.0.0.1:8080` instead of cloud-provider-kind's port mapping, which doesn't work with Colima.
- **Step 8:** admin-api's liveness and readiness probes are reachable without the admin token, like `/actuator/health`.
- **Step 9:** `k8s/apps/` was deleted once the chart replaced it, so there is one copy of each object's settings. Agreed with Amos.
- **Step 9:** the in-cluster CI test goes through the same front door as on a Mac (cloud-provider-kind and the localhost forwarder), using `make up` itself, instead of a separate CI-only setup with `kubectl port-forward`.
- **Step 9:** the fourth tool server for the done check is a second copy of notes-server (`wiki`), not new code; it shows the chart's list works without adding a feature the PRD doesn't ask for. It isn't kept in `values.yaml`. Agreed with Amos.
- **Step 9:** `scripts/install-k8s-tools.sh` also covers Linux x86-64, so CI installs the same pinned, checksummed tools as a Mac, with no extra third-party actions.
- **Step 10:** the numbers are served on a separate port (gateway 9000, Spring Boot's management port) instead of on the main port as the PRD's "add a `/metrics` address" could suggest, so agents and anyone reaching the front door can't read agent names and call counts. Agreed with Amos.
- **Step 10:** moving Spring Boot's `/actuator` to the management port also moved health. The probes, Compose health checks and `k8s/check.sh` moved with it, and admin-api's token filter lost its health exemption, so the admin port has no unauthenticated address left.
- **Step 10:** "calls that fail" in the error alert means forwarded calls that failed (unavailable, timeout, rejected); blocked calls and tool errors are not failures of the system. Agreed with Amos.
- **Step 10:** most of kube-prometheus-stack is turned off to fit a 6 GB VM and to keep unrelated built-in alerts out; the cost is no node or Kubernetes-object numbers (for example, no "deployment has no ready pods" alert).
- **Step 10:** the dashboard lives in `dashboards/` as the PRD asks and is loaded by `up.sh`, instead of inside the chart folder where Helm could read it directly.
- **Step 11:** when Redis can't be reached, tool calls are refused, not let through without a limit. Agreed with Amos.
- **Step 11:** the latency target for the load test is p99 under 500 ms, the same line as the `ToolGateSlowCalls` alert. Agreed with Amos.
- **Step 11:** the load test uses its own agents with very high limits, so it measures the gateway rather than the rate limiter.
- **Step 11:** the rate limit uses Redis's clock, not each gateway's, so copies agree on time.
- **Step 11:** zero-loss upgrades use uvicorn's built-in lame duck mode instead of a `preStop` sleep. It covers the same gap and also moves clients off connections they keep open.
- **Step 11:** calls refused because Redis is down count as failing calls in `ToolGateFailingCalls`. Otherwise a Redis outage would fail every call with no alert.
- **Step 12:** if Redis can't take an audit event, the gateway writes the row straight to Postgres with the same call ID. Agreed with Amos.
- **Step 12:** audit-service owns the audit table, with its own role and Flyway, instead of `db/toolgate.sql`. Agreed with Amos.
- **Step 12:** audit-service reads in a plain loop instead of `StreamMessageListenerContainer`, whose listener takes one record at a time (checked in the Spring Data Redis 4.2.1 jar). Agreed with Amos.
- **Step 12:** saved events are acknowledged and deleted in one command (`XACKDEL`), so the stream holds only the backlog and doesn't grow forever. Agreed with Amos.
- **Step 12:** Redis's append-only file is flushed once a second (`everysec`), accepting up to about a second of lost events on a Redis crash. Agreed with Amos.
- **Step 12:** the search API has its own token, separate from admin-api's.
- **Step 12:** Redis asks for 250m of CPU instead of 50m, found by the before-and-after load test.
- **After Step 12:** the gateway closes agent connections after 30 seconds, so copies the autoscaler adds get calls. Agreed with Amos.
