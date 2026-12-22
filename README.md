# ToolGate

ToolGate is a gateway that sits between AI agents and the tool servers they use over MCP (Model Context Protocol). Agents connect to one address instead of to every tool server. The gateway checks each agent's key, shows it only the tools it may use, limits how fast it can call them, and records every call in an audit log.

**Status: work in progress, Step 5 of 12.** Three tool servers (two in Python, one in Java) and the gateway are built, with keys, tool permissions, rate limits and an audit log. Each runs in its own Docker container, and one command starts everything, with Postgres and Redis. The full plan is in [docs/PRD.md](docs/PRD.md).

<!-- A 2 minute demo video goes here once the project is finished. -->

## How the parts fit today

```mermaid
flowchart LR
    agent["AI agent<br/>(sends its key)"] -->|MCP over HTTP| gateway["gateway<br/>port 8000<br/>key, permissions, rate limit"]
    gateway --> notes["notes-server<br/>port 8001"]
    gateway --> sql["sql-server<br/>port 8002"]
    gateway --> tickets["tickets-server (Java)<br/>port 8003"]
    gateway --> audit[("Postgres<br/>audit log")]
    sql --> shop[("Postgres<br/>shop data, read only")]
```

Each box runs in its own Docker container, started together by [docker-compose.yml](docker-compose.yml). Only the gateway is reachable from outside; the tool servers can only be reached by the gateway. Redis runs too, but nothing uses it until Step 11.

The agent sees each tool with its server's name in front: `notes_search`, `notes_read`, `sql_list_tables`, `sql_query`, `tickets_search` and `tickets_get`. Which of those it sees depends on its key.

| Part | Language | What it does |
|---|---|---|
| [notes-server](servers/notes/notes_server.py) | Python | Searches and reads 20 sample notes. |
| [sql-server](servers/sql/sql_server.py) | Python | Runs read only `SELECT` queries on a small sample shop database in Postgres, as a database user that can only read. |
| [tickets-server](servers/tickets/src/main/java/dev/toolgate/tickets/TicketTools.java) | Java (Spring Boot) | Searches and reads 30 sample help desk tickets. The gateway needed no code change to use it, because it only speaks MCP. |
| [gateway](gateway/gateway_server.py) | Python | One address for all tools. Checks each agent's key, shows and allows only its tools, limits its calls per minute, forwards each call to the right server, and writes an audit row for every call. |

The tool servers are listed in [toolgate.yaml](toolgate.yaml). The agents, and what each may do, are in [policy.yaml](policy.yaml). It holds only a hash of each agent's key, never the key itself. It ships with two agents: `reader` (notes tools only, 30 calls a minute) and `analyst` (notes, sql and tickets tools, 60 calls a minute).

## Run it on your computer

You need Docker (for example [Colima](https://github.com/abiosoft/colima) or Docker Desktop), Python 3.12 or newer (developed on 3.14) for the keys, demo and tests, and Java 25 (for example [Eclipse Temurin](https://adoptium.net)) for the Java tests. If `java -version` doesn't say 25, point `JAVA_HOME` at your Java 25 folder first. You don't need to install Maven; `./mvnw` downloads the pinned version. Run these from the repo folder.

Set up once:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
```

Make a key for each agent. Run this twice, once for `reader` and once for `analyst`:

```bash
.venv/bin/python gateway/make_key.py
```

Each run prints a `key` and a `key_sha256`. Put the `key_sha256` in [policy.yaml](policy.yaml) under that agent, and the key in `.env`. Then make the three Postgres passwords for `.env` (run this three times):

```bash
python3 -c "import secrets; print(secrets.token_hex(24))"
```

Git ignores `.env`, so the keys and passwords never get committed.

Build and start everything (the first build takes a few minutes):

```bash
docker compose up --build --wait
```

Then act as an agent. As `reader`, `notes_search` works and `sql_query` is not permitted:

```bash
set -a; . ./.env; set +a; TOOLGATE_KEY=$TOOLGATE_READER_KEY .venv/bin/python gateway/demo_agent.py
```

You can also call one tool by name, with its inputs as JSON. As `analyst`, `tickets_search` works; as `reader` it is not permitted:

```bash
set -a; . ./.env; set +a; TOOLGATE_KEY=$TOOLGATE_ANALYST_KEY .venv/bin/python gateway/demo_agent.py tickets_search '{"query": "vpn"}'
```

Any MCP client works too, as long as it sends the header `Authorization: Bearer <agent key>` to `http://127.0.0.1:8000/mcp`.

Every call is written to the audit log in Postgres. To see the latest rows:

```bash
docker compose exec postgres psql -U postgres -d toolgate -c "SELECT time, agent, tool, outcome, reason, input_bytes FROM audit_log ORDER BY id DESC LIMIT 10"
```

Stop everything with `docker compose down`. Add `-v` to also delete the database, for example after changing the Postgres passwords in `.env`.

## Run the tests

The Python tests need Postgres running:

```bash
docker compose up -d --wait postgres
.venv/bin/python -m pytest -q
(cd servers/tickets && ./mvnw test)
```

## Docs

- [docs/PRD.md](docs/PRD.md): the plan, in 12 steps.
- [docs/design.md](docs/design.md): how it works and why, plus the tradeoffs.
- [docs/ai-log.md](docs/ai-log.md): how I used an AI coding assistant, what it got wrong, and how I checked its work.
