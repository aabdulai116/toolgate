# ToolGate

ToolGate is a gateway that sits between AI agents and the tool servers they use over MCP (Model Context Protocol). Agents connect to one address instead of to every tool server. The goal is for the gateway to check each agent's key, show it only the tools it may use, limit how fast it can call them, and record every call in an audit log.

**Status: work in progress, Step 2 of 12.** The two tool servers and the gateway core are built. The gateway lists and forwards tools today, but it doesn't check keys yet. That comes in Step 3. The full plan is in [docs/PRD.md](docs/PRD.md).

<!-- A 2 minute demo video goes here once the project is finished. -->

## How the parts fit today

```mermaid
flowchart LR
    agent["AI agent<br/>(for example MCP Inspector)"] -->|MCP over HTTP| gateway["gateway<br/>port 8000"]
    gateway --> notes["notes-server<br/>port 8001"]
    gateway --> sql["sql-server<br/>port 8002"]
```

The agent sees each tool with its server's name in front: `notes_search`, `notes_read`, `sql_list_tables` and `sql_query`.

| Part | Language | What it does |
|---|---|---|
| [notes-server](servers/notes/notes_server.py) | Python | Searches and reads 20 sample notes. |
| [sql-server](servers/sql/sql_server.py) | Python | Runs read only `SELECT` queries on a small sample shop database. |
| [gateway](gateway/gateway_server.py) | Python | One address for all tools. Finds every server's tools and forwards each call to the right server. |

The tool servers to use are listed in [toolgate.yaml](toolgate.yaml).

## Run it on your computer

You need Python 3.12 or newer (developed on 3.14). Run these from the repo folder.

Set up once:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python servers/sql/seed_db.py
```

Start each part in its own terminal:

```bash
.venv/bin/python servers/notes/notes_server.py
```

```bash
.venv/bin/python servers/sql/sql_server.py
```

```bash
.venv/bin/python gateway/gateway_server.py
```

Then connect any MCP client to `http://127.0.0.1:8000/mcp`. For example, with [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```bash
npx -y @modelcontextprotocol/inspector@2.18.0
```

## Run the tests

```bash
.venv/bin/python -m pytest -q
```

## Docs

- [docs/PRD.md](docs/PRD.md): the plan, in 12 steps.
- [docs/design.md](docs/design.md): how it works and why, plus the tradeoffs.
- [docs/ai-log.md](docs/ai-log.md): how I used an AI coding assistant, what it got wrong, and how I checked its work.
