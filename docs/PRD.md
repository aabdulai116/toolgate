# PRD: ToolGate, a Gateway for AI Agents on Kubernetes

Dec 6, 2026 · @Amos Abdulai

Every fact in this doc was checked against official sources on December 6, 2026. Things that change fast, like version numbers, are worth checking again when you reach that step.

## What ToolGate is

ToolGate is a program that sits between AI agents and the tools they use. An AI agent is an AI, like Claude, that can take actions by calling tools, such as "search my notes" or "look something up in a database".

With ToolGate, every agent connects to one address instead of connecting to each tool on its own. ToolGate then does four jobs:

1. It checks who the agent is.
2. It lets the agent use only the tools it is allowed to use.
3. It limits how many calls each agent can make per minute.
4. It writes down every call in a log, and shows live charts of what is happening.

Think of it as the security desk at the front of an office building. Every visitor (agent) shows a badge, can only go to the floors they are allowed on, and every visit goes in the sign in book.

"ToolGate" is only a working name. You can pick your own.

**What MCP is.** The tools are offered through MCP, short for Model Context Protocol. A protocol is an agreed set of rules for how two programs talk to each other. MCP is the open standard that AI apps use to connect to tools. An **MCP server** is a program that offers tools. An **MCP client** is the app that uses them, like Claude Code.

### Why companies want this right now

Companies are giving AI agents real work. That means they need a safe way to let agents reach company tools, and a record of what the agents did. The piece in the middle is called an MCP gateway. Here is what the sources say:

- **Red Hat** made its MCP gateway for OpenShift (Red Hat's Kubernetes platform) generally available on October 16, 2026. "Generally available" means ready for paying customers. The release notes say it writes an audit log entry for tool calls, filters what each caller can see based on their permissions, and exposes Prometheus metrics. ([Red Hat](https://www.redhat.com/en/blog/model-context-protocol-gateway-red-hat-openshift-now-generally-available))
- **Snowflake's** engineering blog (September 2, 2026) lists the problems a gateway solves: keeping secret keys out of agents, controlling which teams see which tools, recording what agents tried to do (including calls that were denied), and setting spending limits per agent. ([Snowflake](https://www.snowflake.com/en/blog/engineering/enterprise-mcp-gateway-ai-agent-governance/))
- **The MCP standard itself** says servers must control access and rate limit tool calls, and that clients should log tool use for audits. Its newest version, released July 28, 2026, made every MCP request stand on its own, so MCP traffic can be spread across many copies of a server. ([MCP tools spec](https://modelcontextprotocol.io/specification/2026-07-28/server/tools), [MCP announcement](https://blog.modelcontextprotocol.io/posts/2026-07-28/))
- **Kubernetes** now has a community project for running AI agents, called Agent Sandbox, run by SIG Apps (one of the Kubernetes working groups). ([Kubernetes blog](https://kubernetes.io/blog/2026/03/20/running-agents-on-kubernetes-with-agent-sandbox), March 20, 2026)

### Why it stands out to recruiters

- It solves a problem that infrastructure, platform and AI teams are working on this year, so a reviewer understands it quickly.
- It is not a copy of a tutorial. It has real engineering problems: security, several copies of a program that must agree, speed, and handling failures.
- It covers many of the skills big tech internship postings ask for: Python, Java with Spring Boot, testing and CI/CD, Docker, Kubernetes, Helm, monitoring, a message queue, autoscaling and load testing. Each one is explained when you reach it.
- It is easy to show in two minutes: an allowed call goes through, a blocked call gets stopped, and the dashboard shows both.
- It has nothing to do with trading, so it reads as a software engineering project.

### Two choices made for you

**Languages: Python and Java.** You already know Python, so the gateway and the first two tool servers are in Python, and you learn one new thing at a time. Java is the language the postings name most (10 of 16), so three parts of ToolGate are written in Java with Spring Boot: a tool server (Step 4), an admin API (Step 6) and the audit service (Step 12). That is about a third of the project. Use Java 25, the newest long term support (LTS) version, which means it gets fixes for years. Java 27 is newer, but it is not LTS. Many of the cloud tools you will use (Kubernetes, Docker, Helm and Prometheus) are written in Go, so rewriting the gateway in Go is a stretch goal for the end.

**Use the newest version of MCP.** MCP changed a lot on July 28, 2026. The old version kept a "session" for each connection, meaning the server remembered who you were between calls. The new version removed sessions. Now every request carries everything the server needs. Build on the official MCP Python SDK. An SDK is a ready made library that does the hard parts for you. On PyPI (the Python package store), its newest stable version was 2.3.0 when this doc was checked, and its main server class is called `MCPServer`. Older tutorials call it `FastMCP`, so don't be confused if you see that name. Pin the exact version you use, which means writing it down in your requirements file so it never changes by surprise.

### What big tech postings ask for, and where ToolGate covers it

This section is based on 16 current summer 2027 software engineering intern postings from 14 companies, read on December 6, 2026. The full counts are in [Big Tech SWE Intern Postings vs Your Resume](https://claude.ai/artifact/7ymBvcPDV3f8MjasSHp5CM). This table shows the common asks that ToolGate can cover, and the step where it covers each one.

| What postings ask for | Postings (of 16) | Where ToolGate covers it |
| --- | --- | --- |
| Python | 8 | Steps 1 to 3, and the gateway in every later step |
| Using AI coding tools well | 10 | The AI log habit, every step |
| Java | 10 | Steps 4, 6 and 12: a tool server, an admin API and the audit service, all in Spring Boot |
| Scale, reliability and performance | 8 | Steps 8, 11 and 12 |
| Cloud or infrastructure | 7 | Steps 5, 8 and 9, plus the cloud stretch goal |
| Monitoring and operations | 7 | Step 10: dashboard, alerts, runbook, postmortem |
| Design, tradeoffs and written docs | 7 | Step 1 design doc, the Step 6 and Step 12 tradeoffs, results.md |
| Testing, code review and CI | 5 | Steps 1, 4, 6, 7 and 9, plus the pull request habit |
| APIs and web services | 4 | Steps 1 to 3, the Step 6 admin API and the Step 12 audit API |
| Concurrency, queues and async work | 2 for concurrency, 1 for queues | Step 2 and Step 12 |

What ToolGate does not cover: data structures and algorithms (12 of 16) and C or C++ (7 of 16). No single project fixes those. Keep up your daily LeetCode for the first. Kubernetes by name shows up in only 1 of 16 postings, so in interviews talk about what it taught you (reliability, deploys, scaling), not just the tool name.

## How it works

Agents talk to ToolGate. Only ToolGate talks to the tool servers.

**Who uses it**

| Who | What they do with ToolGate |
| --- | --- |
| An AI agent (Claude Code, or a test script you write) | Connects to one address with its own key, and sees only the tools it may use |
| You, as the admin | Set the rules: which agent may call which tool, and how often. First in one file, then from Step 6 through the admin API |
| A security reviewer | Reads the audit log of every call, allowed or blocked |
| An on call engineer (the person who fixes problems when they happen) | Watches the dashboard and gets an alert when errors or slow calls go up |

**The parts.** ToolGate is made of small programs. Each one does one job.

| Part | What it does |
| --- | --- |
| gateway | The front door, written in Python. Checks the agent's key, shows it only its allowed tools, applies the rate limit, passes the call on, writes the audit log, and counts everything for the charts |
| notes-server | A sample tool server. It can search and read a folder of notes |
| sql-server | A sample tool server. It answers read only questions about a small sample database |
| tickets-server | Added in Step 4, written in Java. A sample tool server that searches a set of help desk tickets |
| admin-api | Added in Step 6, written in Java. Lets you add agents, give them keys, set their tools and rate limits, and turn keys off. The gateway reads these rules from Postgres |
| postgres | The database. It stores the audit log, the agent rules and the sample data |
| redis | A very fast shared memory. All copies of the gateway keep their rate limit counts here, so they agree. From Step 12 it also holds the audit queue |
| Prometheus and Grafana | Prometheus collects numbers from each part. Grafana draws them as live charts |
| audit-service | Added in Step 12, written in Java. Takes audit events off a Redis queue and saves them to Postgres in batches, so the gateway doesn't wait on the database. It also has a small API for searching the audit log |

**One tool call, step by step**

1. Claude asks ToolGate for its list of tools, and sends its agent key.
2. ToolGate looks up the rules for that key. It sends back only the allowed tools, with names like `notes_search` and `sql_query`.
3. Claude calls `sql_query`. ToolGate checks the rule again, checks the rate limit in Redis, and passes the call to sql-server.
4. The answer comes back through ToolGate to Claude. ToolGate writes one audit row: who called, which tool, allowed or blocked, and how long it took.
5. If the agent was not allowed, ToolGate sends back a clear "not permitted" error, and still writes the audit row.

## Your path: 12 steps, one at a time

Do the steps in this order. Finish each step before you start the next one. Each step ends with a done check. When it passes, commit your code and move on. Steps 1 to 3 build the product in Python. Steps 4 and 6 add two Java services. The other steps turn it into a real cloud service, and Step 12 adds the third Java service.

| Step | What you learn | What you end up with | Evenings |
| --- | --- | --- | --- |
| 1. Two tool servers | How AI agents call tools, and writing a design doc | Two small tool servers you can test, and a one page design doc | 4 |
| 2. Gateway core | How a gateway passes calls through, and async code | One address that serves tools from both servers | 3 |
| 3. Safety rules | Keys, permissions, rate limits, audit logs | Agents can only call what they are allowed to, and every call is recorded | 3 |
| 4. A tool server in Java | Java, Maven and Spring Boot, with the MCP Java SDK | A third tool server, in Java, behind the gateway | 4 |
| 5. Docker | Containers, for Python and Java | The whole system starts with one command | 3 |
| 6. Admin API in Java | REST APIs, databases and migrations in Spring Boot | Agents, keys and rules managed through an API instead of a file | 4 |
| 7. GitHub Actions | CI/CD (automatic testing and building) and test coverage, for Python and Java | Every push tests the code and publishes images | 3 |
| 8. Kubernetes | Running containers that fix themselves | ToolGate on a small cluster on your laptop | 3 |
| 9. Helm | Packaging for Kubernetes | One command installs everything | 3 |
| 10. Prometheus and Grafana | Watching a live system and handling incidents | A dashboard, alerts, a runbook and a postmortem | 4 |
| 11. Autoscaling and load test | Growing with traffic | Proof that it grows under load and shrinks back | 4 |
| 12. Audit queue in Java | Queues and background work, in Spring Boot | Faster calls, no audit row lost, and an API to search the log | 5 |

That is about 43 evenings, or about nine weeks if you work five evenings a week. About 14 of those evenings are Java work (Steps 4 and 6, most of Step 12, and the Java parts of Steps 5 and 7), so roughly a third of the project is Java. Every step leaves the project working, so you can stop after any step and still have something real to show.

**How to spend each evening:** spend about 20 minutes on the "Learn first" part (free official docs), then build. Commit your work before you stop, even if the step is not finished.

**Two habits for every step:**

1. Work in pull requests. Even working alone, open a pull request for each step, write what changed and how you tested it, and merge only when the checks are green (from Step 7 on). This gives you real answers to code review and CI questions.
2. Use AI coding tools, and keep a log. Use an assistant like Claude Code or GitHub Copilot while you build, and add a few lines to docs/ai-log.md each evening: what you asked, what it got wrong, and how you checked it. 10 of the 16 postings mention AI tools (7 of 13 if you count Microsoft's three postings as one), and the log gives you honest examples for interviews.

## Step 1: Two small tool servers

**What it is, in plain words:** An MCP server is a small program that offers tools to an AI agent. Each tool has a name, a short description, and inputs. For example, `search(query)` takes a search word and returns matching notes. An MCP client, like Claude Code, connects to the server, reads the list of tools, and calls them when it needs them.

**Why it comes first:** ToolGate sits in front of tool servers. So you need tool servers first. You also need to see what an MCP message looks like before you can pass one along.

**Learn first (free):**

- The MCP introduction and the "build a server" guide on modelcontextprotocol.io.
- The official MCP Python SDK on GitHub (modelcontextprotocol/python-sdk). Read the README and its first server example.
- MCP Inspector, the official tool for testing MCP servers in your browser. You will use it in every step.

**What you build:**

1. A new GitHub repo called `toolgate`, with the folders `servers/notes`, `servers/sql` and `gateway`.
2. notes-server, with two tools. `search(query)` returns matching notes, and `read(name)` returns one note. Use a folder of about 20 sample markdown files (simple text files).
3. sql-server, with two tools: `list_tables()` and `query(sql)`. For now it opens a small SQLite file in read only mode. SQLite is a database stored in a single file. Read only mode stops writes to that file, but on its own it does not stop a query from using `ATTACH` to create and write a different file (tested on December 7, 2026). So sql-server also refuses anything that is not a SELECT query. You move to Postgres in Step 5.
4. Run both servers over HTTP, on ports 8001 and 8002. MCP calls this the Streamable HTTP transport, which is simply the way MCP messages travel over the web.
5. A few tests for each tool, using pytest (the standard Python testing tool).
6. A one page design doc, docs/design.md: the problem, goals and non goals, the parts, and two tradeoffs you chose and why (for example, Python for the gateway and Java for three services, and keeping the tool servers separate from the gateway). Keep it up to date as the project grows. Interviewers often ask you to walk through a design like this.

**Done check:** MCP Inspector connects to each server, and you can call every tool. docs/design.md is in the repo.

**Bonus check:** connect Claude Code to one server with `claude mcp add --transport http notes <the address your server prints>`, then ask it a question it answers with your tool. If it won't connect, check that your SDK and your Claude Code version support the same MCP version.

**Words you now know:** MCP, MCP server, MCP client, tool, transport, agent, SDK, design doc, tradeoff, pull request.

## Step 2: The gateway core

**What it is, in plain words:** A gateway takes in a request, decides where it should go, sends it there, and passes the answer back. ToolGate acts as an MCP server to the agent, and as an MCP client to your tool servers, at the same time.

**Why it comes now:** Your two tool servers work. Get simple passing through working before you add any rules, so later bugs are easier to find.

**Learn first (free):**

- The MCP specification on modelcontextprotocol.io. Read only the "Tools" page (how tools are listed and called) and the "Streamable HTTP" transport page.
- The client example in the MCP Python SDK.

**What you build:**

1. A settings file, `toolgate.yaml`, that lists your tool servers and their addresses.
2. When the gateway starts, it asks each server for its tools.
3. When an agent asks for tools, the gateway returns all of them with the server's name in front. So `search` from the notes server becomes `notes_search`. This way two servers can each have a tool called `search`. The MCP spec suggests exactly this kind of prefix for programs that combine tools from several servers. The spec also allows dots in tool names, but some AI apps reject dots, so underscores are the safer choice.
4. When an agent calls `notes_search`, the gateway removes the prefix, sends the call to the notes server, and returns the answer.
5. If a tool server is down, the gateway returns a clear error for that server's tools, and keeps serving the others.
6. Ask all the tool servers for their tools at the same time, using Python's async and await, instead of one after another. Give each server a time limit (for example 2 seconds), so one slow server can't hold up the rest. Doing several things at once like this is called concurrency.
7. Tests: list the tools, call one tool on each server, call a tool while its server is stopped, and check that one slow server doesn't slow down the tool list.

**Done check:** MCP Inspector, connected to the gateway on port 8000, sees all four tools from both servers and can call each one.

**Words you now know:** gateway, proxy (a program that passes requests on for someone else), routing (choosing where a request goes), namespacing (adding a prefix so names don't clash), upstream (the servers behind the gateway), concurrency (doing several things at once), timeout (a time limit on a call).

## Step 3: Keys, permissions, rate limits and an audit log

**What it is, in plain words:** This step is what makes ToolGate worth using. It adds four things:

- **Authentication** answers "who are you?" Each agent sends its own secret key.
- **Authorization** answers "what are you allowed to do?" A rule list says which tools each agent may use.
- A **rate limit** stops one agent from flooding the tools with calls.
- An **audit log** is a permanent record of who called what, and when.

**Why it comes now:** Passing calls through works, so now you add rules on top. This is the heart of the project and the part interviewers will ask about most. The MCP spec itself says servers must control access and rate limit tool calls.

**Learn first (free):**

- The OWASP API Security Top 10 (2023 edition) on owasp.org. OWASP is a well known nonprofit that lists the most common security mistakes in software. Read three items: API2 Broken Authentication, API4 Unrestricted Resource Consumption, and API5 Broken Function Level Authorization.
- The token bucket idea for rate limits. Picture a bucket that gets one new token every few seconds. Each call uses up one token. When the bucket is empty, calls have to wait. Any short explainer online is enough.

**What you build:**

1. A rules file, `policy.yaml`. For each agent it lists: a hash of its key (a scrambled version, so the real key is never stored), the tools it may use (patterns like `notes_*` are fine), and how many calls per minute it gets.
2. Every request must carry an agent key in its Authorization header (a standard place in a web request for credentials). No key, or a wrong key, gets refused.
3. Each agent sees only its allowed tools in the tool list. The newest MCP spec says the tool list may change based on the credentials sent with the request, so this is allowed. Every call is also checked again before it goes through, so an agent can't call a hidden tool just by guessing its name.
4. A token bucket rate limit for each agent, kept in the gateway's memory for now. Too many calls gets a clear "slow down" error.
5. An audit log, with one row per call: the time, the agent, the tool, allowed or blocked, the reason, and how long it took. Save it to SQLite for now. Do not save the full tool inputs, because they can hold private data. Save their size instead.
6. Tests for each rule: an allowed call, a blocked tool, a guessed hidden tool, a missing key, a rate limit hit, and an audit row for every one of those.

**Done check:** Set up two agents in `policy.yaml`: "reader" (notes tools only) and "analyst" (notes and sql tools). Using the reader key, from MCP Inspector or a short Python test script, `notes_search` works and `sql_query` gets "not permitted". The audit log shows both calls.

**Words you now know:** authentication, authorization, least privilege (give each agent only what it needs), policy, rate limit, token bucket, audit log, hash.

## Step 4: A tool server in Java

**What it is, in plain words:** You build a third tool server, this time in Java. Java code runs on the JVM (Java Virtual Machine), a program that runs compiled Java the same way on any computer. Spring Boot is the most used framework for Java web services. A framework is a ready made skeleton that you fill in. Spring AI is a Spring project with MCP support, built on the official MCP Java SDK.

**Why it comes now:** The gateway works with Python servers. A Java server proves it works with any MCP server, whatever its language. It also brings Java into every later step: Docker, CI, Kubernetes, Helm and monitoring.

**Learn first (free):**

- The "Learn Java" tutorials on dev.java, Oracle's official Java site. Read the basics: classes, records, lists and maps, and exceptions.
- The "Building a RESTful Web Service" guide on spring.io. It shows how a Spring Boot project is laid out.
- The MCP Java SDK docs (java.sdk.modelcontextprotocol.io). Read the overview. It calls the newest MCP, with no sessions, "modern", and the older one "legacy".
- The Spring AI page "MCP 2026-07-28 (Modern) Servers" on docs.spring.io.

**What you build:**

1. Install a JDK (Java Development Kit) for Java 25, for example Eclipse Temurin. Create the project in `servers/tickets` with Spring Initializr (start.spring.io): Maven, Java 25 and Spring Boot 4.2. Maven is the tool that downloads libraries and builds Java code.
2. Add Spring AI 2.1.0 through its BOM (a list that keeps library versions in step with each other), and the starter `spring-ai-starter-mcp-server-webmvc`. Set `spring.ai.mcp.server.protocol` to `MODERN`, so it speaks the same new MCP version as the rest of ToolGate. Spring AI 2.1 needs the MCP Java SDK 2.2 line, the first one with the new version. Pin all of these versions.
3. tickets-server, on port 8003, with two tools: `search(query)` returns matching tickets, and `get(id)` returns one ticket. When it starts, it loads about 30 sample help desk tickets from a JSON file into a list of Java records. A record is a short way to write a class that only holds data. Mark each tool method with `@McpTool` and each input with `@McpToolParam`.
4. Add tickets-server to `toolgate.yaml`. The gateway lists its tools as `tickets_search` and `tickets_get`, with no change to the gateway's code. Give the "analyst" agent `tickets_*` in `policy.yaml`.
5. Tests with JUnit 5, the standard Java testing tool: search finds the right tickets, get returns one ticket, and an unknown id gives a clear error.
6. One line in `docs/design.md` on why a tool server can be written in any language.

The MCP docs list the Java SDK as Tier 2, one level below the Python SDK. If the Spring AI starter gives you trouble, you can use the SDK's own modern server instead, because Spring AI is a layer on top of it.

**Done check:** `mvn test` passes. MCP Inspector connects to tickets-server and calls both tools. Through the gateway, the "analyst" key can call `tickets_search`, and the "reader" key gets "not permitted".

**Words you now know:** JVM, JDK, LTS, Maven, dependency, BOM, Spring Boot, annotation (a tag like `@McpTool` that tells a framework what to do with your code), record, JUnit.

## Step 5: Docker and Docker Compose

**What it is, in plain words:** Docker packs a program and everything it needs into a box called a **container**, so it runs the same way on any computer. The recipe for the box is called a **Dockerfile**. The finished box is called an **image**. **Docker Compose** starts many containers together from one file, and lets them find each other by name.

**Why it comes now:** The product works on your laptop. Every later step (CI/CD, Kubernetes, Helm) moves images around, so you need images first.

**Learn first (free):**

- Docker's "Get started" guide on docs.docker.com: images, containers, Dockerfiles and multi stage builds.
- Docker's Compose "Getting started" guide on docs.docker.com: services, networks, volumes and environment variables.

**What you build:**

1. A Dockerfile for each of gateway, notes-server, sql-server and tickets-server. Keep each image small with a multi stage build, which means one stage builds the program and a smaller second stage only runs it. For tickets-server, the first stage builds the jar file (the packaged Java program) with Maven on `eclipse-temurin:25-jdk`, and the second runs it on the smaller `eclipse-temurin:25-jre`. Run each one as a non root user (a user without admin powers), and copy in only what that program needs.
2. A `docker-compose.yml` with your four services plus the official `postgres` and `redis` images from Docker Hub.
3. Move the audit log and the sample SQL data from SQLite to Postgres. Give sql-server its own Postgres user that can only read.
4. Pass every setting (addresses, passwords) through environment variables, which are settings handed to a program when it starts. Never write them in the code or bake them into an image.
5. Add a `/healthz` address to every Python service that answers "I'm OK". In tickets-server, add Spring Boot Actuator, which gives you one ready made at `/actuator/health`. Kubernetes will use these in Step 8.

**Done check:** `docker compose up` starts all six containers, the Step 3 done check still passes through the containers, and `docker images` shows your four images.

**Words you now know:** container, image, Dockerfile, multi stage build, Compose, volume (storage that survives a restart), environment variable.

## Step 6: An admin API in Java

**What it is, in plain words:** Right now the rules live in `policy.yaml`, so changing them means editing a file and restarting. An admin API is a small web service for managing agents: add an agent, give it a key, set its tools and rate limit, and turn a key off. It is a REST API. Each address names a thing, like `/agents`, and the request type says what to do with it: GET reads, POST creates, PUT changes and DELETE removes. It keeps everything in Postgres, and the gateway reads the rules from there.

**Why it comes now:** Postgres runs in Docker since Step 5, and you know the basics of Spring Boot from Step 4. Almost every company backend has an API like this, so it is the Java work interviewers recognize most.

**Learn first (free):**

- The "Accessing Data with JPA" guide on spring.io. JPA is the standard way Java code saves objects to a database.
- The "Database Initialization" how to guide in the Spring Boot docs, the part on Flyway. Flyway runs numbered SQL files, called migrations, so every database gets the same tables in the same order.
- The Testcontainers page in the Spring Boot docs. Testcontainers starts a real Postgres in Docker for your tests.

**What you build:**

1. admin-api, in `services/admin-api`, on port 8090: a Spring Boot 4.2 project with Spring Web, Spring Data JPA, Flyway, the Postgres driver and Spring Boot Actuator.
2. Flyway migrations for three tables: `agents` (name and calls per minute), `agent_keys` (a hash of each key, when it was made, and whether it is turned off) and `agent_tools` (the tool patterns each agent may use).
3. These addresses: `POST /agents`, `GET /agents`, `PUT /agents/{name}/tools`, `PUT /agents/{name}/rate-limit`, `POST /agents/{name}/keys` and `DELETE /keys/{id}`. Make each new key with Java's `SecureRandom` and show it only once. Store only its hash, made the same way as in Step 3, so the gateway can check it.
4. Check every input with Bean Validation (annotations like `@NotBlank` and `@Min`), and send back clear errors, for example 404 when an agent doesn't exist and 409 when a name is already taken.
5. Protect the API with one admin token, passed in as an environment variable. Write every change into an `admin_log` table: what changed, and when.
6. In the gateway (Python), read the rules from these tables instead of `policy.yaml`, and refresh them every 30 seconds. Keep `policy.yaml` only as starting data, loaded through the API by a small setup script.
7. Add admin-api to `docker-compose.yml`.
8. Tests: MockMvc tests for every address and its errors, and repository tests against a real Postgres with Testcontainers.
9. Write the tradeoff in `docs/design.md`: reading the rules every 30 seconds keeps the database out of every call, but a key you turn off keeps working for up to 30 seconds.

**Done check:** Using only `curl` and the admin token, create an agent that may use `notes_*` only, get its key, and call `notes_search` through the gateway. `sql_query` is refused. Turn the key off, and within 30 seconds every call with it is refused. `admin_log` shows each change.

**Words you now know:** REST, endpoint, HTTP status code, JPA, entity (a Java class saved as a table row), repository, migration, Flyway, validation, Testcontainers, cache.

## Step 7: GitHub Actions for CI/CD

**What it is, in plain words:** CI stands for continuous integration. It means a robot runs your tests every time you push code. CD stands for continuous delivery. It means the same robot then builds your images and publishes them, ready to run. GitHub Actions is that robot. It is free for public repos on GitHub's standard runners (a runner is the computer that runs your job).

**Why it comes now:** You have tests and images. From here on, every change should be checked and built the same way every time, not by hand.

**Learn first (free):**

- The GitHub Actions quickstart on docs.github.com: workflows, jobs, steps and triggers.
- Docker's page on GitHub Actions on docs.docker.com: building and pushing images from a workflow.

**What you build:**

1. A workflow that runs on every push and every pull request. It installs your code, checks it with ruff (a fast Python linter, which is a tool that flags messy or risky code), and runs all your pytest tests.
2. Measure test coverage with pytest-cov, a plugin that shows which lines your tests actually run. Make the build fail if coverage drops under 80 percent, using its --cov-fail-under setting.
3. A Java job that runs mvn verify for tickets-server and admin-api, which compiles the code and runs all the JUnit tests. Add JaCoCo, the standard Java coverage tool, and make its check fail the build under 80 percent, the same bar as Python.
4. A second job that runs only after the tests pass, and builds an image for each service.
5. Tag each image with the commit it came from, so you always know which code is running.
6. Scan each image with Trivy, a free tool that looks for known security holes, and fail the build on critical problems.
7. Push the images to GitHub Container Registry (ghcr.io), which is free for public images and lives next to your repo.
8. Pin every GitHub Action you use to its full commit SHA (the long unique ID of one exact version), not to a tag like `v1`. This matters: in March 2026, attackers took over almost all version tags of Trivy's own GitHub Action and used them to steal secrets from people's workflows. Aqua Security, the company behind Trivy, now says pinning to a full commit SHA is the only reliable protection.
9. Protect the main branch, so a pull request can only be merged when the checks are green.

**Done check:** You open a pull request, the checks turn green, you merge it, and a new image for each service, tagged with that commit, appear under Packages on your GitHub profile.

**Later, in Step 9:** you come back and add a job that starts a throwaway Kubernetes cluster inside the runner, installs ToolGate, and calls a tool through it.

**Words you now know:** CI, CD, workflow, job, runner, container registry, image scanning, pinning, branch protection, test coverage.

## Step 8: Kubernetes on your laptop

**What it is, in plain words:** Kubernetes is a manager for containers. You write down what you want, for example "two gateways, one notes server, one sql server", and Kubernetes keeps it true. If a container crashes, it starts a new one. If you ask for more copies, it adds them. A group of machines run by Kubernetes is called a **cluster**. **kind** (short for Kubernetes in Docker) runs a small cluster inside Docker on your laptop, for free.

**Why it comes now:** Compose runs containers, but it doesn't heal them or spread them across machines. Kubernetes does, and it is what companies use in production.

**Learn first (free):**

- The "Kubernetes Basics" tutorial on kubernetes.io.
- The kind "Quick Start" on kind.sigs.k8s.io.
- Just these words for now:
  - **Pod:** one running container. Pods can die and get replaced.
  - **Deployment:** keeps a set number of identical pods running, and updates them a few at a time. Use it for the gateway, the tool servers, admin-api and Redis.
  - **StatefulSet:** like a Deployment, but for programs that store data, like a database. Each pod keeps its own disk. Use it for Postgres.
  - **Service:** a fixed address inside the cluster that reaches whichever pods are alive.
  - **Gateway and HTTPRoute:** the front door that lets traffic from outside the cluster reach your gateway. These come from Gateway API, the newer replacement for the older Ingress. The popular Ingress NGINX controller stopped getting updates, including security fixes, in March 2026, and Kubernetes recommends Gateway API instead.
  - **ConfigMap:** settings, like `toolgate.yaml`, handed to pods.
  - **Secret:** passwords and keys handed to pods without baking them into images.
  - **Probes:** health checks that use your `/healthz` addresses. Kubernetes only sends traffic to pods that are ready, and restarts pods that stop answering. In the Java services, Spring Boot Actuator turns on ready made liveness and readiness checks by itself when it runs on Kubernetes.

**What you build:**

1. Create a kind cluster and load your images into it with `kind load docker-image`.
2. Write plain YAML files (simple settings files), one per part. Start with one tool server, then the gateway, then the rest. Run Postgres as a StatefulSet and Redis as a Deployment, both from the official images.
3. Put `toolgate.yaml` in a ConfigMap, and the database password and the admin token in Secrets.
4. Run two copies of the gateway from the start. You will notice each copy keeps its own rate limit count, so an agent that lands on both copies gets about double its limit. Write that down. You fix it in Step 11.
5. Reach the gateway from your laptop. Start with `kubectl port-forward`, a command that connects a port on your laptop to a Service in the cluster. When that works, add a Gateway and an HTTPRoute. On kind, a helper called cloud-provider-kind supports Gateway API out of the box, so you don't need to install anything else.

**Done check:** `kubectl get pods` shows everything running. You can call tools through the cluster. When you run `kubectl delete pod` on one gateway pod, calls keep working, and a new pod appears on its own.

**Words you now know:** cluster, pod, Deployment, StatefulSet, Service, Gateway API, ConfigMap, Secret, readiness and liveness probes, `kubectl` (the command line tool for Kubernetes).

## Step 9: Helm

**What it is, in plain words:** Helm is an installer for Kubernetes. Instead of many YAML files with the same values copied everywhere, you write templates once and keep all your settings in one file, `values.yaml`. A package of templates is called a **chart**. Then `helm install` sets everything up, and `helm upgrade` changes it safely.

**Why it comes now:** After Step 8 you have many YAML files, and you have seen how easy it is to change one and forget another. Helm fixes that.

**Learn first (free):**

- The Helm "Quickstart Guide" on helm.sh.
- The "Getting Started" page of the Helm chart template guide on helm.sh.

**What you build:**

1. A chart in `charts/toolgate` that holds your Step 8 YAML as templates.
2. A list of tool servers in `values.yaml`. The chart creates the Deployment and Service for each one and writes it into the gateway's settings. So adding a tool server becomes one new entry plus `helm upgrade`.
3. Your own small templates for Postgres and Redis, using the official images. Many tutorials install these from Bitnami's ready made charts, but in 2025 Bitnami stopped offering free, maintained images for them, and many teams moved away. Writing your own also teaches you more.
4. A `make up` command that creates the kind cluster and runs `helm install`, so anyone can start everything with one command.
5. Back in GitHub Actions, the job promised in Step 7: start a kind cluster inside the runner, install your chart, call a tool through the gateway, and check that a blocked call is refused.

**Done check:** On a fresh cluster, `make up` brings everything up. Adding a fourth tool server in `values.yaml` makes its tools appear after `helm upgrade`. A pull request shows a green check that includes the in cluster test.

**Words you now know:** chart, template, values, release (one installed copy of a chart), `helm install`, `helm upgrade`, `helm rollback`.

## Step 10: Prometheus and Grafana

**What it is, in plain words:** Prometheus is a program that visits each of your services every few seconds and writes down numbers, like how many tool calls came in and how long they took. Each number it tracks is called a **metric**. Grafana turns those numbers into live charts. An **alert** is a rule that warns you when a number looks bad.

**Why it comes now:** Everything runs on Kubernetes and installs with one command. Before you load test anything in Step 11, you need a way to see what is happening inside, or the test results mean nothing.

**Learn first (free):**

- The "Getting started" and "Metric types" pages on prometheus.io.
- The Grafana tutorial on using Grafana with Prometheus, on grafana.com.
- The README of the `kube-prometheus-stack` chart, in the prometheus-community helm-charts repo on GitHub.

**What you build:**

1. Install `kube-prometheus-stack` with Helm, into its own namespace (a separate area of the cluster). This one chart gives you Prometheus, Grafana and Alertmanager (the part that sends alerts).
2. Add a `/metrics` address to the gateway, using the Python `prometheus_client` library. Track four things: tool calls (labeled by agent and tool), how long calls take (as a histogram, which counts calls by how long they took), blocked calls (labeled by reason: not allowed, rate limited, or bad key), and errors coming back from tool servers.
3. Add a ServiceMonitor for the gateway to your Helm chart. A ServiceMonitor tells Prometheus where to collect numbers. By default this chart only picks up ServiceMonitors that carry a `release` label matching your Prometheus install name, so add that label. Do the same for tickets-server and admin-api: add Micrometer's Prometheus registry, and Spring Boot Actuator then serves their numbers at `/actuator/prometheus`.
4. Build one Grafana dashboard with four panels: calls per second by tool, p50 and p99 latency, blocked calls by reason, and upstream errors. Latency means how long a call takes. p50 is the typical call, and p99 is the slowest 1 percent. Export the dashboard as JSON into `dashboards/toolgate.json` in your repo, so anyone can load it.
5. Write two alert rules: one that fires when p99 latency stays above 500 ms for 2 minutes, and one that fires when more than 5 percent of calls fail for 2 minutes.
6. A runbook, docs/runbook.md. For each alert, write what it means, how to check what is wrong, and how to fix it. A runbook is the page an on call engineer opens when an alert fires.

**Done check:** Run your test agent in a loop, open Grafana, and watch all four panels move. Then turn off sql-server with `kubectl scale deployment sql-server --replicas=0`. (Deleting its pod is not enough, because Kubernetes would just start a new one.) Watch the error panel jump and the alert fire in Alertmanager after about 2 minutes. Save a screenshot of each in `docs/`, then turn sql-server back on. Follow your runbook while you do this. Then write a short blameless postmortem in docs/postmortems/: what broke, how you noticed, how you fixed it, and what you would change. Blameless means it looks at the system, not at who made the mistake.

**Words you now know:** metric, counter, histogram, latency, p50 and p99, scrape (Prometheus collecting numbers), ServiceMonitor, PromQL (Prometheus's query language), dashboard, alert rule, runbook, postmortem, on call.

## Step 11: Autoscaling and a load test

**What it is, in plain words:** **Autoscaling** means Kubernetes adds more copies of your gateway when it gets busy, and removes them when things calm down. A **load test** is a script that pretends to be hundreds of agents at once, so you find out how much ToolGate can handle before it slows down.

**Why it comes now:** You can finally see inside the system (Step 10), so you can measure what happens under pressure. This is also where you fix the problem you wrote down in Step 8: two gateway copies that each keep their own rate limit count.

**Learn first (free):**

- The Kubernetes docs pages "Horizontal Pod Autoscaling" and "Resource Management for Pods and Containers".
- The "Get started" guide on redis.io.
- The "Quickstart" on docs.locust.io. Locust is a Python tool for load testing.

**What you build:**

1. Move the rate limit counts out of the gateway's memory and into Redis. Now every gateway copy reads and writes the same counts, so an agent gets the same answer no matter which copy it reaches. Because the newest MCP has no sessions, rate limits are the main thing the copies need to share. Write a test that sends calls to two copies and checks that the limit still holds.
2. Give every container CPU and memory requests and limits in `values.yaml`. Requests tell Kubernetes how much room a container needs. Limits are the most it may use.
3. Install metrics-server. kind does not include it, and the autoscaler needs it to read how busy each pod is. On kind you will usually need to add its `--kubelet-insecure-tls` setting.
4. Add a HorizontalPodAutoscaler (HPA) for the gateway: between 1 and 5 copies, based on CPU use.
5. Write a Locust script that acts like many agents. Each fake agent lists its tools and calls them in a loop, and a few of them try tools they are not allowed to use. Run it inside the cluster as a Kubernetes Job (a pod that runs once and then stops), in headless mode (no web page), so your laptop's network is not the slow part.
6. Slowly raise the number of fake agents and watch Grafana. Write down the most calls per second you reach while p99 latency stays under your target, and watch the autoscaler add copies.
7. While the test runs, upgrade the gateway to a new image with `helm upgrade`. Kubernetes replaces the copies a few at a time, which is called a rolling update. Tune your readiness probe and add a graceful shutdown (letting a copy finish the calls it is already handling before it stops) until the upgrade causes zero failed calls.
8. Run each test three times. Write the middle result, the exact commands and a screenshot into `docs/results.md`.

**Done check:** `docs/results.md` shows your peak calls per second, your p99 latency at that load, how many copies the autoscaler added, and whether the rolling upgrade had zero failed calls. Your Redis test passes in CI.

**Words you now know:** horizontal scaling, HPA, requests and limits, metrics-server, shared state, load test, throughput (how many calls per second you can handle), rolling update, graceful shutdown, zero downtime.

## Step 12: A queue for the audit log, and an audit service in Java

**What it is, in plain words:** Right now the gateway writes each audit row to Postgres before it answers the agent, so every call waits on the database. A queue lets one program drop off a message and move on, while another program picks it up and does the slow work a moment later. The program that drops messages off is the producer, and the one that picks them up is the consumer. Redis Streams is a queue built into Redis, which you already run.

**Why it comes last:** It changes a system that already works, so you want Step 10's charts and Step 11's numbers to show the before and after. It also teaches a pattern postings name: LinkedIn's posting asks for experience with queuing and with sync and async patterns. The program that reads the queue is your third Java service.

**Learn first (free):**

- The [Redis Streams page](https://redis.io/docs/latest/develop/data-types/streams/) on redis.io. Focus on XADD, consumer groups, XREADGROUP, XACK, XPENDING and XCLAIM.
- The [Redis Streams page](https://docs.spring.io/spring-data/redis/reference/redis/redis-streams.html) in the Spring Data Redis docs: StreamMessageListenerContainer, consumer groups and acknowledge.
- The "Accessing Relational Data using JDBC with Spring" guide on spring.io.

**What you build:**

1. After each call, the gateway adds one event to a Redis stream named audit with XADD, instead of writing to Postgres itself. Give every call a unique call ID and put it in the event.
2. A new Spring Boot service, audit-service, in `services/audit-service`, with its own Dockerfile and Helm template. With Spring Data Redis, its StreamMessageListenerContainer joins a consumer group (created with XGROUP CREATE) and reads events. It saves them to Postgres in batches with JdbcTemplate's batchUpdate, and only then acknowledges them, which sends XACK.
3. If audit-service crashes after reading events but before acknowledging them, those events wait in the group's pending list. When it starts again, it finds them with pending() and takes them back with claim(), which send XPENDING and XCLAIM, and saves them. Spring Data Redis has no call for XAUTOCLAIM, so this is the Java way to do the same job.
4. Saving the same event twice must never make two rows. Make the call ID unique in Postgres and insert with ON CONFLICT DO NOTHING. A write that is safe to repeat like this is called idempotent.
5. A small query API in audit-service: `GET /audit`, with filters for agent, tool, allowed or blocked, and a time range, sent back one page at a time. Protect it with a token, like the admin API. This is what the security reviewer uses.
6. Don't trim the stream with MAXLEN, because that could throw away audit events nobody has saved yet. Instead, have audit-service report the backlog (how many events are still waiting) as a Micrometer gauge, add a ServiceMonitor for it, and add an alert when the backlog keeps growing. Turn on Redis's append only file and give Redis a persistent volume, so a Redis restart doesn't lose waiting events.
7. Write the tradeoff in docs/design.md: the agent gets its answer sooner, but an audit row now shows up a moment later, and you depend on Redis to hold events until they are saved.
8. Tests, with Testcontainers running Redis and Postgres: an event gets saved once, a crash before XACK still ends with exactly one row, a repeated event still makes one row, and the query API's filters return the right rows.

**Done check:** Run your Step 11 load test again and write the p99 latency before and after this change in docs/results.md, whatever the result. Then delete the audit-service pod during a test run. When it comes back, the number of audit rows matches the number of calls, with no gaps and no doubles. Last, find one blocked call through the audit API.

**Words you now know:** queue, stream, producer, consumer, consumer group, acknowledge, asynchronous, backlog, idempotent, batch insert, pagination (sending results one page at a time).

## Targets, risks and stretch goals

**Targets to aim for.** These are starting guesses, not facts. Measure first, then adjust them. Your resume should only use the numbers you actually measure.

| What you measure | Target |
| --- | --- |
| Extra time the gateway adds to each tool call | under 20 ms at p99 |
| Calls per second on your laptop cluster | 200 or more |
| Failed calls during a rolling update | zero |
| CI time, from push to green | under 10 minutes |
| Gateway image size | under 200 MB |

**Risks, and what to do about them.**

- **Your laptop runs out of memory.** A kind cluster plus the monitoring tools is heavy. Give Docker at least 8 GB of memory, run one copy of each tool server, and turn Grafana off when you are not using it. The three Java services add to the load, so give each one a memory limit in values.yaml.
- **MCP changes under you.** MCP moves fast. The July 2026 version changed how every request works. Pin the exact SDK versions, in Python and in Java, and only upgrade on purpose, one step at a time.
- **The SQL tool becomes a security hole.** Connect sql-server with a read only database user, refuse anything that is not a SELECT query, and only use fake sample data.
- **Secrets leak into Git.** Never commit keys or passwords. Keep them in Kubernetes Secrets, add `.env` to `.gitignore`, and keep GitHub secret scanning turned on.
- **Your CI gets attacked through an Action.** Pin every GitHub Action to a full commit SHA, as in Step 7.
- **Scope creep** (adding features before the basics work). Finish the steps in order, and keep a `docs/ideas.md` list for later.

**Stretch goals, only after Step 12.**

1. Deploy to a real cloud cluster using student credits, for example on AWS, which the Amazon and DoorDash postings name, and add a public demo link to your README. Delete the cluster when you are done, because a cloud cluster charges for every hour it runs.
2. Replace simple agent keys with OAuth tokens. The MCP spec defines an authorization method based on OAuth for MCP over HTTP.
3. Add OpenTelemetry tracing, so one agent call shows up as a single timeline across the gateway and the tool server. The newest MCP spec describes how to pass trace IDs inside requests.
4. Add a "needs approval" flag on risky tools, so a person must click approve before the call goes through. The MCP spec says there should always be a human who can deny a tool call.
5. Run each tool server in an isolated sandbox, using the Kubernetes Agent Sandbox project.
6. Rewrite the gateway in Go.
7. Add a tool server written in Go. Go shows up in 5 of the 16 postings, and the MCP docs list the Go SDK as Tier 1. Check which MCP version it supports before you start.

## Demo, resume bullets and sources

**The demo recruiters see.** Record a 2 minute screen video and put it at the top of your README, next to a simple diagram of the parts.

1. An agent asks ToolGate for its tools, and gets only the ones it is allowed to use.
2. It calls `notes_search` and gets an answer.
3. It tries `sql_query`, which it is not allowed to use, and gets blocked. The audit log shows the attempt.
4. You start the load test, and Grafana shows calls climbing while the autoscaler adds gateway copies.
5. You delete a gateway pod by hand, and calls keep working.

Under the video, add the one command that starts everything (`make up`) and your results table from `docs/results.md`.

**Resume entry.** These describe the finished project. Add them only after you build it. Keep a phrase only if your repo and `docs/results.md` prove it, and replace \[X\] with your real measured number.

**ToolGate** | Python, Java, Spring Boot, MCP, Docker, Kubernetes, Helm, Redis, PostgreSQL, Prometheus, Grafana, GitHub Actions

- Built a gateway that controls which tools each AI agent can use, limits how often it calls them, and logs every call.
- Built a containerized, autoscaling microservice on Kubernetes with CI/CD, access control, rate limiting, an async audit queue and monitoring, load tested at \[X\] requests per second.

**Sources** (all checked December 6, 2026)

- [Red Hat blog](https://www.redhat.com/en/blog/model-context-protocol-gateway-red-hat-openshift-now-generally-available), October 16, 2026: their MCP gateway for OpenShift is generally available.
- [Snowflake engineering blog](https://www.snowflake.com/en/blog/engineering/enterprise-mcp-gateway-ai-agent-governance/), September 2, 2026: what an MCP gateway must do to govern AI agents.
- [MCP July 28, 2026 announcement](https://blog.modelcontextprotocol.io/posts/2026-07-28/): requests no longer use sessions.
- [MCP tools spec](https://modelcontextprotocol.io/specification/2026-07-28/server/tools): tool names, prefixes for combined servers, tool lists per credentials, rate limits.
- [MCP Python SDK on PyPI](https://pypi.org/project/mcp/): newest stable version and the `MCPServer` class.
- [MCP Java SDK docs](https://java.sdk.modelcontextprotocol.io/latest/): version 2.2.0 supports the 2026-07-28 MCP ("modern") and older versions ("legacy"), and needs Java 17 or later.
- [Spring AI page on MCP 2026-07-28 servers](https://docs.spring.io/spring-ai/reference/api/mcp/mcp-modern-server-boot-starter-docs.html): Spring AI 2.1.0, the webmvc starter, the MODERN setting and `@McpTool`.
- [Spring Boot 4.2 system requirements](https://docs.spring.io/spring-boot/4.2/system-requirements.html): Spring Boot 4.2.0 runs on Java 17 to 27.
- [Oracle Java SE support roadmap](https://oracle.com/java/technologies/java-se-support-roadmap.html): Java 25 is the newest LTS, and Java 27 is not LTS.
- [Kubernetes blog on Ingress NGINX](https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/): retired in March 2026; use Gateway API.
- [kind docs on ingress](https://kind.sigs.k8s.io/docs/user/ingress/): cloud-provider-kind supports Gateway API.
- [Aqua Security on the Trivy attack](https://www.aquasec.com/blog/trivy-supply-chain-attack-what-you-need-to-know/): pin Actions to full commit SHAs.
- [Kubernetes blog on Agent Sandbox](https://kubernetes.io/blog/2026/03/20/running-agents-on-kubernetes-with-agent-sandbox), March 20, 2026.
- [Redis Streams docs](https://redis.io/docs/latest/develop/data-types/streams/): XADD, consumer groups, XACK, XPENDING and XCLAIM.
- [Spring Data Redis streams docs](https://docs.spring.io/spring-data/redis/reference/redis/redis-streams.html): StreamMessageListenerContainer, consumer groups and acknowledge.
- [MCP SDK list](https://modelcontextprotocol.io/docs/sdk): which SDKs are Tier 1 and Tier 2.
- [Big Tech SWE Intern Postings vs Your Resume](https://claude.ai/artifact/7ymBvcPDV3f8MjasSHp5CM): the 16 postings and skill counts behind this doc.
