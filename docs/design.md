# ToolGate design

Status: Step 1 of 12. Only the two Python tool servers exist so far. Sections marked *(planned)* describe parts that are not built yet.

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
| sql-server | Python | built | `list_tables()` and `query(sql)`, read only, over a SQLite sample database. Port 8002. |
| gateway | Python | *(planned, Step 2)* | The single address agents use. Checks keys, filters tools, rate limits, audits. Port 8000. |
| tickets-server | Java | *(planned, Step 4)* | A third tool server, to show the gateway works with any language. |
| admin-api | Java | *(planned, Step 6)* | Manages agents, keys and rules in Postgres. |
| audit-service | Java | *(planned, Step 12)* | Saves audit events from a Redis queue to Postgres. |

All servers speak MCP version 2026-07-28 over Streamable HTTP at the path `/mcp`. In that version each request stands on its own, with no session kept between calls.

## How the tool servers protect themselves

The gateway will check who may call what, but each tool server still refuses unsafe input on its own. That way a bug in the gateway, or a caller that reaches a server directly, can't do much damage.

- **notes-server** loads every note into memory at startup. `read(name)` only accepts a name from that fixed set, so input like `../../etc/passwd` can't reach a file outside the notes folder.
- **sql-server** has three layers:
  1. The database is opened read only.
  2. A SQLite authorizer allows only reading actions. This is needed because read only mode on its own still let `ATTACH` create and write a separate file; we tested it. The authorizer checks what a query does, not what its text starts with.
  3. At most 100 rows come back, and a query is stopped after 2 seconds.

  Known gap: a query that is allowed but builds one huge value (for example `randomblob(1000000000)`) can use a lot of memory before the time limit stops it. That is acceptable while the server only listens on localhost with fake data. Revisit when it moves to Postgres in Step 5.

## Tradeoffs

**1. Python for the gateway, Java for three services.** Python is the language I already know, and the MCP docs list its SDK as Tier 1 (the Java SDK is Tier 2), so the gateway, the core of the project, gets built without also learning a new language. Java was named in 10 of the 16 internship postings I read, so the tickets server, admin API and audit service are in Java. The cost is two toolchains (pip and Maven), two test setups and two sets of Docker images. It also proves something useful: the gateway only speaks MCP, so it doesn't care what language a tool server uses.

**2. Tool servers stay separate from the gateway.** Each tool server is its own program, and only the gateway talks to them. A slow or crashing tool server can't take down the gateway or the other servers, each can be scaled and deployed on its own, and adding one is a settings change. The cost is an extra network hop on every call, and one more program to run per tool server. The PRD sets a target of under 20 ms added per call at p99; it gets measured in Step 11.

## Decisions log

- **Step 1:** Each server is a single module run as a script, with names like `notes_server.py`, not packaged. Different names keep the two test suites from importing the wrong `server` module.
- **Step 1:** `sample.db` is not committed. `seed_db.py` rebuilds it, with a fixed random seed so the rows are always the same.
