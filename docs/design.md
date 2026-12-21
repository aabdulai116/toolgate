# ToolGate design

Status: Step 3 of 12. The two Python tool servers and the gateway exist. The gateway checks agent keys, filters tools, rate limits calls and writes an audit log. Sections marked *(planned)* describe parts that are not built yet.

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
| gateway | Python | built (Steps 2–3) | The single address agents use. Checks keys, filters tools, rate limits, audits, and forwards calls. Port 8000. |
| tickets-server | Java | *(planned, Step 4)* | A third tool server, to show the gateway works with any language. |
| admin-api | Java | *(planned, Step 6)* | Manages agents, keys and rules in Postgres. |
| audit-service | Java | *(planned, Step 12)* | Saves audit events from a Redis queue to Postgres. |

All servers speak MCP version 2026-07-28 over Streamable HTTP at the path `/mcp`. In that version each request stands on its own, with no session kept between calls.

## How the gateway works (Step 2)

- The tool servers are listed in `toolgate.yaml`. The loader refuses a bad file with one clear message: a missing file, bad YAML, a duplicate name, a non-http URL, or a timeout that isn't a positive number.
- **Names.** Each tool is shown to agents as `<server>_<tool>`, for example `notes_search`. Server names may only use lowercase letters, digits and `-`. No `_` is allowed, so the gateway can split a name at the first `_` and always find the right server.
- **Listing.** The gateway asks all servers for their tools at the same time, with a 2 second limit for each. A slow or down server doesn't hold up the others. Its last known tools stay in the list, so a call to one gets "the sql server is unavailable right now" rather than "unknown tool".
- **Refreshing.** The gateway asks the servers again at most every 5 seconds. Without that limit, each `tools/list` or call to a made-up tool name made the gateway ask every server again, so one caller could flood all the tool servers. Found in the Step 2 bug hunt. The cost: a new tool on a server can take up to 5 seconds to show up.
- **Forwarding.** A call goes to the right server with its original tool name, with a 10 second limit, and the result comes back unchanged. Errors from the tool itself pass through. A timeout, a refusal or a server that is down each become a clear error result for the agent, never a crash.
- **MCP versions.** Agents can use either the older handshake versions or 2026-07-28. Logged during the Step 2 check: the SDK's own client used 2026-07-28, and MCP Inspector 2.18.0 used 2025-11-25. The gateway handled both. Toward the tool servers the gateway always uses 2026-07-28.
- **Known cost.** The gateway opens a fresh upstream client for every forwarded call, which costs 2 HTTP requests to the tool server per call. It keeps the code simple and stateless. Measure it in Step 11 against the 20 ms target before deciding whether to reuse connections.

## The rules (Step 3)

The rules live in `policy.yaml`. For each agent: a SHA-256 hash of its key, the tools it may use (patterns like `notes_*`), and its calls per minute. A request goes through four checks, in this order:

1. **Key.** A small piece of code in front of the MCP server reads `Authorization: Bearer <key>` on every HTTP request. It hashes the key and compares the hash to each agent's with a comparison that takes the same time whether or not the first characters match. No key or a wrong key gets `401` before MCP ever sees the request. The MCP SDK has its own bearer token support, but it is built for OAuth and needs an OAuth server address (`issuer_url`). OAuth is a stretch goal in the PRD, so we check keys ourselves.
2. **Rate limit.** Each agent has a token bucket in the gateway's memory: it holds up to `calls_per_minute` tokens and refills at that rate. Every tool call takes a token, **including calls that end up blocked**, so an agent can't guess hidden tool names without limit. An empty bucket gets "rate limit reached ... slow down".
3. **Permission.** The tool list an agent gets shows only the tools it may use. Every call is checked again before it's forwarded, so guessing a hidden tool's name doesn't help. A hidden tool and a made-up name get the same "not permitted" answer, so the reply doesn't reveal which hidden tools exist.
4. **Forward**, as in Step 2.

**Audit log.** One SQLite row per tool call and per refused request: time, agent, method, tool, outcome (`allowed`, `blocked` or `error`), reason, duration, and the size of the inputs in bytes. The inputs themselves are never stored, because they can hold private data. Error reasons from tool servers are cut to 200 characters, because they can echo parts of the inputs. `tools/list` requests are not audited, because they don't call any tool.

**Why plain SHA-256 for keys:** slow password hashes such as bcrypt exist to stop guessing of short passwords that people choose. Our keys are 256-bit random strings from `make_key.py`, which can't be guessed, so a fast hash is enough and keeps each request fast.

**Known gaps (accepted for now):**
- Requests with a wrong key aren't rate limited, because there's no agent to count them against. Each one also writes an audit row, so a flood of bad requests can grow the audit log. Guessing a key is not practical, but the flood is. Revisit with Kubernetes ingress limits (Step 8).
- The rate limit lives in one gateway's memory. It resets on restart, and two gateway copies each keep their own count. The PRD fixes this in Step 11.
- If writing an audit row fails, the gateway logs the error and still returns the call's result. The call has already happened by then, so failing it would not undo it. A broken audit log at startup stops the gateway with a clear error.
- The audit log grows without limit. Step 12 moves it to Postgres through a queue.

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
- **Step 2:** The gateway uses the low-level MCP `Server` instead of `MCPServer`, because its tool list changes at run time and comes from other servers rather than from Python functions.
- **Step 2:** Tool names use `_` between server and tool (`notes_search`), so server names can't contain `_`.
- **Step 2:** Tool lists are refreshed at most every 5 seconds (see above).
- **Step 3:** Keys are checked in our own small layer in front of the MCP app, not with the SDK's OAuth-based bearer support.
- **Step 3:** Blocked calls use up rate limit tokens.
- **Step 3:** Requests that arrive while a tool refresh is running wait for it instead of skipping it (bug found in the Step 3 bug hunt).
