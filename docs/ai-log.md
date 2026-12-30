# AI log

Notes on how I used an AI coding assistant (Claude Code) on this project: what I asked, what it got wrong, and how we checked its work.

## Step 1: two tool servers (December 2026)

**What I asked:** Read the PRD, plan Step 1, then build notes-server and sql-server with tests, one piece at a time, explaining each new idea.

**What it got wrong, or what we caught:**
- The PRD (also written with AI help) said SQLite's read only mode means "even a bad query cannot change anything." We tested that claim before building on it. It was false: `ATTACH` could still create and write a different file. We fixed the PRD and added a SQLite authorizer that allows only reading.
- It wrote a one-line tuple unpacking loop (`for (table_name,) in rows`) after I'd asked for plain, step by step code. It caught this itself before committing and rewrote it.
- It wrote an `except sqlite3.ProgrammingError` branch that could never run, because `ProgrammingError` is a subclass of `DatabaseError`, which the branch above already caught. Removed.
- In a first draft of design.md it called the Python MCP SDK "the most complete one," which nothing backed up. Replaced with the fact from the MCP docs: Python is Tier 1, Java is Tier 2.
- It used "rollback" as a search test word, but the note says "Roll back," so the search correctly found nothing. The test word was wrong, not the code.

**How we checked:**
- Read the installed `mcp` 2.3.0 package source to confirm class names (`MCPServer`, `ToolError`) and the default HTTP path, instead of trusting tutorials.
- 33 pytest tests, all passing.
- For the ATTACH test, turned the authorizer off for one run and confirmed the attack then succeeded. That proves the test can actually fail.
- Started each server and called it over real HTTP with the SDK's client. Both used MCP version 2026-07-28.
- Done check: MCP Inspector 2.18.0 connected to both servers and called all four tools (`search`, `read`, `list_tables`, `query`). Passed.

**Bug hunt before Step 2:** I asked for a review of everything so far. It found three problems in its own code, and wrote a failing test for each before fixing it:
- sql-server crashed with a generic error on any query that returns raw bytes (for example `randomblob(4)`), because bytes can't be put into JSON. Bytes now come back as hex text.
- `VACUUM INTO` was blocked (good), but SQLite worded the refusal differently, so the agent saw a confusing message. It now says "only SELECT queries are allowed".
- notes `search` gave an empty snippet when the match was only in a note's name. It now shows the note's title.

**Open question for Step 2** (answered in Step 2 below): Inspector connected with the older MCP version, 2025-11-25 (it labels this "legacy"), not 2026-07-28. Our servers accept both, so the check passed. But the gateway has to handle whichever version agents use, so we need to know which one Inspector and Claude Code use by default.

## Step 2: gateway core (December 2026)

**What I asked:** Build the gateway: read the tool servers from a config file, list every server's tools with the server name in front, and forward each call to the right server. Handle slow and down servers, and answer the MCP version question.

**What it got wrong, or what we caught:**
- It wrote one-line tuple unpacking again (splitting a tool name with `partition`) after I'd asked for step by step code. Rewritten.
- Its first version asked every tool server for its tools again on every `tools/list`, and on every call to a tool name it didn't know. The bug hunt caught this: 20 calls to made-up names caused 20 rounds of requests to every server. Now it refreshes at most every 5 seconds.
- A tool server that sends an empty string as its "next page" marker would have made the gateway ask for the same page 20 times before giving up. It now treats an empty marker as the last page.
- A bad `toolgate.yaml` made the gateway crash with a long Python traceback. It now exits with one line, for example `config error: config file not found: /nonexistent.yaml`.

**How we checked:**
- 86 pytest tests, all passing (49 of them new in Step 2: 25 gateway tests and 24 config tests). The tests use fake servers that can be slow, down or broken, plus the real notes and sql servers run in memory.
- Two tests were broken on purpose to prove they can fail: making the tool listing ask servers one at a time failed exactly the concurrency test, and removing the list time limit failed exactly the slow server test.
- Each of the three bug hunt problems got a test that failed first, then passed after the fix.
- Called all four tools through the running gateway over real HTTP with the SDK client. Also checked that a `DROP TABLE` is still refused and a made-up tool gets "unknown tool".
- Done check: MCP Inspector 2.18.0, connected to the gateway at `http://127.0.0.1:8000/mcp`, saw `notes_read`, `notes_search`, `sql_list_tables` and `sql_query`, and called each one. Passed.

**Answer to the Step 1 question:** The gateway now logs the MCP version of every request. Inspector 2.18.0 used 2025-11-25; the SDK client used 2026-07-28. The gateway handled both. We didn't check Claude Code, because its login didn't work in this setup.

## Step 3: keys, permissions, rate limits and an audit log (December 2026)

**What I asked:** Add agent keys, tool permissions, a rate limit for each agent and an audit log, with tests for each rule. After the step, do a deep search for anything that stops the code from running or working, and fix it.

**What it got wrong, or what we caught:**
- One of its new tests failed the first time because the test was wrong, not the gateway. It assumed "the gateway connected to the sql server" meant "a sql call was forwarded", but listing tools connects to every server. The test now records forwarded calls only.
- It committed two unrelated fixes together by mistake, then split them into separate commits.
- The bug hunt found three real bugs, each fixed with a test that failed first:
  - **A Step 2 bug that Step 3 exposed.** When many calls reached a freshly started gateway at once, only the first waited for the tool list. The other 30 of 50 calls got "unknown tool". Found by sending 50 calls at once to the running gateway. They now wait for the first tool list.
  - If the audit log failed while refusing a request with no key, the refusal turned into a crash instead of a 401.
  - An audit log file that couldn't be opened made the gateway crash with a long traceback at startup. It now exits with one line.
- The demo agent script first printed long tracebacks for a wrong key or a stopped gateway, because the MCP client wraps errors in groups. It now prints one clear line for each.

**How we checked:**
- 158 pytest tests, all passing, 72 more than after Step 2. The new ones cover keys, permissions, rate limits, the audit log, the policy file and the bug hunt fixes. The rule tests go through the gateway's real HTTP app, in both MCP versions.
- Five rules were broken on purpose, one at a time: no permission check, no tool list filter, no rate limit, any key accepted, and allowed calls not audited. Each time some tests failed (between 2 and 7).
- Live checks against the running gateway: a burst of 50 calls with reader's limit of 30 gave exactly 30 allowed and 20 rate limited. Reader sending its own key with analyst's session id still got "not permitted" for `sql_query`.
- Done check: with the reader key, `notes_search` worked and `sql_query` got "tool 'sql_query' is not permitted for agent 'reader'". The audit log showed both rows (`allowed` and `blocked / not permitted`). Passed.

## Step 4: a tool server in Java (December 2026)

**What I asked:** Build tickets-server in Java with Spring Boot and Spring AI, with `search` and `get` over about 30 sample tickets, JUnit tests, and put it behind the gateway with `tickets_*` for analyst only. Then do a deep bug hunt before pushing.

**What it got wrong, or what we caught:**
- In the plan it said the newest Maven was 3.9.16. That was wrong: its search only looked for 3.9 and 4.0 versions. Spring Initializr showed 3.10.2, and the real newest stable version is 3.10.3, which is what we pinned.
- The PRD says Spring AI 2.1.0. 2.1.1 was out, a bug fix release in the same line, so we used it, after I agreed.
- Its first version of `search` returned a bare list. Spring AI then made an output schema of type "array", which MCP doesn't allow (it must be an object). Found by reading the real `tools/list` reply. `search` now returns `{"matches": [...]}`.
- tickets-server in MODERN mode refuses clients that use the older handshake (`Missing required header: Mcp-Method`). Spring's docs say this is by design. MCP Inspector uses the older version by default; we found its "Protocol Era" setting and switched it to Modern for the done check. This also answers why Inspector used 2025-11-25 in Step 2.
- The bug hunt found that none of the six tools (Python or Java) said they only read, so clients must treat them as possibly destructive. Inspector showed a "destructive" label on the tickets tools. A Python test and a Java test failed first, then passed after the fix.
- Its first script for the fresh clone test didn't write the new key hashes into `policy.yaml` (a wrong pattern), so every request got "wrong key". `git diff` showed no change, which gave it away. The project was fine; the test script was fixed and rerun.
- Known quirk we left alone: Spring AI repeats an error's text when it has no deeper cause, so "no ticket with id 'T-9999'" appears twice.

**How we checked:**
- 18 JUnit tests, all passing (`./mvnw test`): 11 for the ticket store and 7 that start the real server on a free port and call it over HTTP with the MCP Java SDK's client. Python: 159 tests, all passing.
- Broke one thing on purpose: made search skip the descriptions. Exactly the description test failed.
- Bug hunt on the running servers: tickets-server listens only on 127.0.0.1 and refuses a request from another website (`403`). 50 calls at once through the gateway all worked. With tickets-server stopped, `tickets_get` got "the tickets server is unavailable right now" and notes still worked.
- Fresh clone following the README with new keys: both test suites passed and every README command worked.
- Done check: `./mvnw test` passed. MCP Inspector 2.18.0 connected to tickets-server using 2026-07-28 and called `search` ("certificate" found T-1026) and `get` (T-1026). Through the gateway, analyst's `tickets_search` for "vpn" returned T-1001 and T-1030, and reader got "tool 'tickets_search' is not permitted for agent 'reader'". Passed.

## Step 5: Docker, Docker Compose and Postgres (December 2026)

**What I asked:** Put each service in its own small Docker image running as a non-root user, run everything with Docker Compose plus Postgres and Redis, move the audit log and the sample shop data to Postgres with a read only user for sql-server, pass every setting through environment variables, and add health checks. Then do the deep bug hunt.

**What it got wrong, or what we caught:**
- It assumed the Maven Wrapper would work inside the JDK image. It didn't: the image has no `unzip`, so the wrapper downloads the `.tar.gz` but checks it against the `.zip` checksum, and always fails with "your Maven distribution might be compromised". It found the cause by tracing the wrapper script. Its first fix (pinning the `.tar.gz` in the wrapper settings) was wrong too, because the wrapper only accepts `.zip` addresses. The Dockerfile now downloads Maven itself with Docker's checksum check.
- In Step 4 it wrote that tickets-server checks the `Host` header. Testing in Step 5 showed it doesn't; that `400` came from an incomplete test request. tickets-server's real protection against web pages is its `Origin` check. The design doc is corrected.
- One of its new tests (Host check) failed at first because the hand-written MCP request was incomplete, not because the code was wrong.
- It wrote one messy test with guess-work branches, then rewrote it cleanly before committing.
- It ran an interactive git command by mistake while undoing a test change. It checked that nothing had been reverted before going on.
- Disk space: the Mac had too little free space for Docker. It stopped before installing and asked me to free space, but the build still brought free space down to about 1.4 GB.
- The bug hunt found real problems, each with a test that failed first:
  - **Audit rows lost after a Postgres restart.** The gateway's connection pool kept handing out dead connections. Found by restarting the Postgres container while calling tools: two calls left no audit row. The pool now tests each connection before use.
  - **The SQL time limit could be turned off.** Sending `SET statement_timeout = 0; SELECT pg_sleep(5)` in one call ran for the full 5 seconds. sql-server now allows one statement per call.
  - **A NUL character in a tool name stopped the audit write**, because Postgres text can't hold it, so that call left no row.
  - **The Python MCP SDK turns off its Host check when a server listens on `0.0.0.0`**, as containers must. We now always pass the check's settings, with the Compose service name allowed.

**How we checked:**
- 179 Python tests and 20 Java tests, all passing. The Python tests now run against a real Postgres built from the same SQL files as the containers.
- Tried each write and escape on the `sql_reader` role directly in psql (insert, temp table, create table, reading server files, running programs, other databases): all refused.
- Broke rules on purpose: turning off the one-statement rule failed exactly the two tests for it; turning off the NUL fix failed exactly its test.
- Containers: all run as user 10001 with read only files; the tool servers, Redis and Postgres (except on 127.0.0.1) aren't reachable from outside; no `.env`, tests or passwords in any image. Stopping the sql container gave "the sql server is unavailable right now" while tickets kept working.
- Done check: `docker compose up --build --wait` started all six containers, all healthy. The Step 3 done check passed through the containers: reader's `notes_search` worked, `sql_query` got "not permitted", a request with no key got 401, and the audit rows were in Postgres. `docker images` showed the four images. Passed.
- Not done yet: the fresh clone run, because it needs more free disk space.

## Step 6: An admin API in Java (December 2026)

**What I asked:** Build admin-api in Spring Boot with JPA, Flyway, validation and Testcontainers: add agents, set their tools and rate limits, make keys and turn them off, protected by one admin token, with every change in an `admin_log` table. Make the gateway read the rules from Postgres instead of `policy.yaml`, every 10 seconds (I changed the PRD's 30). Before starting, I also had it do the Step 5 fresh clone run it couldn't do last time for lack of disk space; it passed.

**What it got wrong, or what we caught:**
- Several of its own tests were wrong at first, not the code: plain SQL in a test looked in the wrong schema; one test put two refused inserts in one transaction, where Postgres refuses everything after the first; and one rate limit test expected the wrong number, which the code had right.
- Its first done check sent incomplete MCP requests with curl (MCP 2026-07-28 also needs `Mcp-Method` and `Mcp-Name` headers), so the tool calls never reached the tools. It said so and found the header names in the SDK before trying again.
- Its first timing of "how long until a turned off key stops working" was too rough to trust (whole seconds, with sleeps in between). It measured again to the hundredth of a second.
- The bug hunt found real problems, each with a test that failed first:
  - **admin-api stored something other than what was sent.** By default Jackson stored `1.5` as `1` and `"5"` as `5`, kept the second of two `name` fields, and silently ignored unknown fields such as `tools` sent to `POST /agents`. Now all are refused with `400`, and bodies over 64 KB too.
  - **admin-api with Postgres down** answered `500` after up to 30 seconds, and its health check went `DOWN`, which in Kubernetes would restart it again and again. Now it answers `503` within about 3 seconds and health stays `UP`. Putting each old setting back made the test fail (30.05 seconds; `503` from health).
  - **The refresh drifted.** Waiting 10 seconds after each read finished, instead of starting reads 10 seconds apart, pushed each read later by the time the last one took.
  - **`admin_log` filled with changes that changed nothing**, like "calls_per_minute: 30 -> 30", every time the setup script ran. Found in the fresh clone run. Setting a value to what it already is now changes and logs nothing.

**How we checked:**
- 41 admin-api tests (MockMvc tests for every address and error, repository tests and a database-down test, all on a real Postgres through Testcontainers), 20 tickets-server tests, and 217 Python tests, including new tests for reading the rules from Postgres, the refresh, rate limit changes and the setup script.
- Over real HTTP: path tricks around the health check (`--path-as-is`, encoded dots, `;`), wrong or missing tokens, odd bodies, and 20 creates of the same name at once (one `201`, nineteen `409`, one row).
- Checked that each database user reaches only its own data: the gateway can't change the rules, admin-api's user can't read the audit log or the shop data.
- Restarted Postgres under the running system: the gateway kept its rules and kept serving, and both services recovered by themselves.
- Turned keys off at random moments: refused after 1.8 to 6.5 seconds, never more than 10.
- Done check with curl and the admin token only: created an agent allowed `notes_*`, got its key, `notes_search` worked through the gateway, `sql_query` was "not permitted", the key was refused 4.68 seconds after turning it off and on every call after that, and `admin_log` showed all four changes. Passed.
- Fresh clone of the branch, following the README word for word: all seven containers healthy, the setup script made two keys (and none on a second run), the demos and every admin-api `curl` in the README worked, and all tests passed.

## Step 7: GitHub Actions for CI/CD (December 2026)

**What I asked:** A workflow that lints with ruff and runs all tests on every pull request, fails under 80% coverage for Python (pytest-cov) and Java (JaCoCo), builds an image per service after the tests pass, tags it with the commit, scans it with Trivy, publishes it to ghcr.io, with every action pinned to a full commit SHA. I agreed to its suggestion that Trivy fail only on critical holes that have a fix.

**What it got wrong, or what we caught:**
- It ran an interactive git command (`git add -p`) by mistake again while splitting one file between two commits. With no input it added nothing, which it checked before going on, and it staged the file a different way.
- Its first coverage number (96%) counted the test files themselves and left out files no test imports. It changed the settings so only real code counts, every file of it; the honest number is 85%.
- Ruff's defaults asked for shorter one-line forms in places. It turned those three rules off instead of rewriting the code, because this project writes each step out on purpose.

**How we checked:**
- Looked up every action's latest release and its commit SHA on GitHub, and read each action's inputs at that exact SHA before using them. Checked that every `uses:` line is a 40-character SHA.
- Ran the Python and Java jobs' commands exactly as written, in a clean clone with no `.env`: ruff clean, 217 Python tests at 84.61% coverage, 20 + 41 Java tests at 92% and 94%.
- Showed both coverage bars really fail a build, by raising each to 99% for one run.
- Built all five images and scanned them with the same Trivy version: no critical holes. Then scanned a years-old Alpine image to show the scan really fails a build on a fixable critical hole (exit 1).
- Not checkable on my computer: the parts that only exist on GitHub (the runner's Java download, logging in to ghcr.io, publishing). The pull request run and the merge test those; the done check result is added after the merge.
- **Done check (after the merge): passed.** The pull request run and the run on the merge commit `f486a9f` passed all 8 jobs. All five images are on ghcr.io tagged with that commit, and each can be pulled without logging in (HTTP 200 for the manifest), so they're public. Branch protection was turned on afterwards (it can only require checks GitHub has already seen): `main` needs a pull request with all 8 checks passing, for admins too, and force pushes are blocked.

## Step 8: Kubernetes on your laptop (December 2026)

**What I asked:** Run every part on a local kind cluster: plain YAML, Postgres as a StatefulSet, the gateway config in a ConfigMap, passwords in a Secret, health probes, two gateway copies, `kubectl port-forward` first and then a Gateway API front door with cloud-provider-kind. Also, from Step 7: turn on branch protection.

**What it got wrong, or what we caught:**
- In Step 6 it had written a test that required admin-api's `/actuator/health/liveness` to need the admin token. On Kubernetes that made the liveness probe get 401, so Kubernetes kept killing a healthy admin-api. It changed the test to expect the probes to be open (it failed with 401), then fixed the filter.
- It planned to download the cloud-provider-kind program, then found in its README that on macOS it needs `sudo`, and switched to its official container image.
- It didn't expect cloud-provider-kind to publish Envoy's admin page on every address. It found it while checking which ports were open on my Mac, reached the admin page through my Wi-Fi address, and deleted the Gateway at once to close it.
- To fix that, it asked me to change a Colima setting (Docker's default `ip` to 127.0.0.1). I agreed, it changed `~/.colima/default/colima.yaml` and restarted Colima, and then found the setting doesn't cover kind's Docker network at all: in Docker 29 it only applies to the default network. The real fix was a Docker network of the cluster's own, created with an option that binds ports to 127.0.0.1. The Colima change stayed in place but does nothing for ToolGate.
- Its first `up.sh` guessed the Docker label cloud-provider-kind puts on Envoy; it read the real label from the running container before relying on it.

**How we checked:**
- Done check: all 8 pods Running; tools called through the Gateway API front door with both agents (the reader can't use `sql_query`; the analyst reached all three tool servers, including the Java one); a wrong key was refused. While a loop made a call every 1.2 seconds for 45 seconds, one gateway pod was deleted: 36 calls, 0 failed, and a new pod was Running and ready within 4 seconds.
- Two copies, two rate limits: the reader (30 calls a minute) got 60 of 60 calls through the front door, and 30 of 60 when all went to one copy.
- Deleted the Postgres pod: the agents were still there on its disk, and calls kept working.
- From my Mac's Wi-Fi address, no cluster port answers (Envoy admin, front door, Kubernetes API); `up.sh`'s guard caught a real exposure and deleted the Gateway, before the network fix.
- No password or the admin token appears in any pod log, in the stored Kubernetes objects or in git.
- The tool installer refuses a download whose SHA-256 doesn't match (tested with one changed digit). shellcheck finds nothing in the shell scripts. 217 Python tests and 42 admin-api tests pass.

## Step 9: Helm (December 2026)

**What I asked:** Turn the Step 8 YAML into a Helm chart, with the tool servers as a list in `values.yaml`, our own Postgres and Redis templates, a `make up` that starts everything with one command, and the CI job promised in Step 7 that runs the chart on a kind cluster and checks an allowed and a blocked call. I approved deleting `k8s/apps/`, using a second notes-server as the fourth tool server, and adding the new job to the required checks.

**What it got wrong, or what we caught:**
- Its first gateway template put a checksum of its own file on the gateway pods, which would have made the file depend on itself. It saw this before running it and moved the gateway settings into their own template.
- `make down` didn't delete the cluster: make runs simple commands without a shell, so the `PATH` it exported didn't help find `kind`. With the cluster still there, cloud-provider-kind was stopped first and left its Envoy container behind, which kept the Docker network from being deleted. Fixed both: the commands set `PATH` themselves, and `make down` removes Envoy containers by their label.
- Its first chart tests used `--set 'toolServers[0].port=0'`, which replaces the whole list with one half-filled entry, so most cases failed for the wrong reason. It rewrote them to pass a whole list each time, and noted the `--set` trap in `values.yaml`.
- The bug hunt found that the chart accepted an empty tool server list. `helm upgrade` would report success while the gateway refused to start. It wrote the check first (it failed), then made the chart refuse it.
- The README said to run `up.sh` again after rebuilding an image, but the pods kept the old image, because it keeps its `:dev` tag (shown by rebuilding notes-server: the node got the new image, the pod didn't change). This was true in Step 8 too. Fixed by giving each image's ID to the chart; a rebuild now replaces only the pods using that image (tested).
- Its first `k8s/check.sh` threw away the agent keys it created, so I would have had agents with keys nobody had. It now keeps them in `.tools/cluster-keys.env`, readable only by me and ignored by git, and `make down` deletes them.
- Two git slips, both before pushing: the `k8s/apps/` deletion, already staged, went into the chart commit (it redid the commits), and a stray `git checkout` in a command threw away its own unsaved workflow changes (it applied them again from the same edit script and committed at once).

**How we checked:**
- On a fresh cluster, `make up` finished in 75 to 93 seconds with all 8 pods Running, and `k8s/check.sh` passed: the reader sees only the notes tools, `notes_search` works, `sql_query` is refused, a wrong key is refused.
- Added `wiki` to `values.yaml` and ran `helm upgrade`: its Deployment and Service appeared, the gateway's settings listed it, the analyst (given `wiki_*`) saw `wiki_read` and `wiki_search` and `wiki_search` worked, and the reader was refused. `helm rollback` to revision 1 removed it.
- 52 calls during an upgrade that replaced both gateway pods: 0 failed. A second `make up` with no changes replaced no pods.
- `helm uninstall` and `make up` again: the Postgres disk was kept and the old keys still worked.
- None of the five passwords or the token appear in any of Helm's release records. No cluster port answers on my Wi-Fi address.
- `k8s/check-chart.sh`: lint and 16 refused mistakes. The installer works on macOS and in a Linux x86-64 container, with each checksum matched against two sources. shellcheck and actionlint find nothing (actionlint caught a planted mistake, so it was really checking). 217 Python tests at 84.61% coverage, 20 + 42 Java tests.
- Done check result (after merging): the pull request's checks all passed, the new Kubernetes job included (2 min 45 s). The first run on `main` failed in two jobs because Maven Central answered the Maven download in the Java Dockerfiles with HTTP 429 (too many requests); in one job the error page was checked against the pinned SHA-256 and refused. The pin itself was right (the file matched it three times, and Apache's own SHA-512). Rerunning the two jobs passed, the images were published, and the Kubernetes job was added to `main`'s required checks. **Step 9 passed.**

## Step 10: Prometheus and Grafana (December 2026)

**What I asked:** Install kube-prometheus-stack with Helm, add metrics to the gateway and the two Java services, collect them with ServiceMonitors, build a four-panel Grafana dashboard, write the two alert rules and a runbook, then break sql-server on purpose, watch the alert fire, and write a postmortem. I agreed to three changes it proposed before building: metrics on a separate port, tool names the gateway doesn't know counted as `unknown`, and "failing calls" meaning forwarded calls that failed (not blocked calls).

**What it got wrong, or what we caught:**
- Its first gateway change took the tool label before forwarding the call. On a fresh gateway the tool lists haven't been fetched yet then, so the first calls after every restart would have been counted as `unknown`. A test that builds a fresh gateway caught it; the label is now taken after forwarding.
- The bug hunt found that a `METRICS_PORT` equal to `PORT`, or already in use, crashed the gateway with a traceback. A failing test came first; it now stops with one line.
- It first pinned the monitoring chart by OCI digest. Helm 4 refused its own pin (it compares the OCI manifest's digest with the chart file's). It switched to checking the chart file's SHA-256 in `up.sh`, matched against the file on the chart's GitHub release.
- Moving Spring Boot's numbers to a management port also moved its health checks. Two admin-api tests, a `DatabaseDownTest` check, the Compose health checks, the Kubernetes probes and `k8s/check.sh` all used the old address; the tests failed first and were moved, and admin-api's token filter lost its health exception.
- Its `promtool` run failed at first because the container's files were read-only and promtool needs a scratch folder; it added a small in-memory `/tmp`.
- It wrote "about 2.5 GB of memory" in the README before measuring; measured, the cluster with monitoring used about 3 GB, and the README says that now.
- It didn't watch disk space closely enough: the monitoring images filled the Mac to 466 MB free before it stopped and asked. With my OK it removed unused Docker images and build cache and ran `fstrim` in the Colima VM, which shrank Colima's disk file from 17 GB to 7.7 GB (9.8 GB free after).
- The pull request's Kubernetes job failed after 29 seconds: promtool, running as another user, couldn't read the folder `mktemp -d` makes, which only its owner can open. On my Mac, Colima's file sharing hides permissions, so every local run passed. It reproduced the error in Colima's Linux VM, made the folder readable (it holds only the rules and their tests), and checked the fix there before pushing again.
- The fresh clone showed that `k8s/check.sh` and `k8s/check-chart.sh` fail with "No such file" when the README's `.venv` isn't made yet. They now say what to run.

**How we checked:**
- Done check, on the cluster with the traffic loop running (about 1 call a second): all four panels moved (screenshot `docs/screenshots/step10-dashboard-normal.png`). sql-server scaled to 0 at 17:36:47; the error panel jumped to "sql unavailable" and `ToolGateFailingCalls` went pending at 17:37:18 and fired at 17:39:18, and showed in Alertmanager (screenshots `step10-dashboard-sql-down.png`, `step10-alertmanager-firing.png`). Following the runbook, sql-server was back at 17:40:32 and the alert cleared at 17:41:35. 56 calls failed, peak 27% of forwarded calls; p99 stayed at or under 74 ms. Postmortem in `docs/postmortems/`. **Step 10 passed**, apart from the green CI run on the pull request, which is still to come.
- `promtool test rules`: seven cases for when each alert fires and stays quiet. Breaking each rule on purpose (a 0.8 s line, blocked calls counted in the ratio) made the right test fail.
- `k8s/check.sh` asks Prometheus whether the targets are up, both alerts are loaded and its own calls were counted; removing the gateway ServiceMonitor's `release` label made it fail with "no healthy gateway target".
- Every monitoring image digest was read with two methods (imagetools and the registry's header), and the chart file matched its GitHub release copy.
- tickets-server run as a plain jar listens on 127.0.0.1 only, on both ports, and `/actuator` isn't on the main port. In Compose the metrics port isn't published (port 9000 from the Mac: no answer).
- Fresh clone, following the README: a `.env` without `GRAFANA_ADMIN_PASSWORD` stopped `make up` with a clear message; after adding it, `make up` finished in 111 seconds, and `k8s/check.sh` and `k8s/check-chart.sh` passed.
- 257 Python tests at 81.95% coverage (down from 84.61%: the traffic loop's network part has no test), 22 tickets-server and 44 admin-api tests. shellcheck and actionlint find nothing.

## Step 11: Redis rate limits, autoscaling and a load test (December 2026)

**What I asked:** Move the rate limit counts into Redis so every gateway copy shares them, give every container CPU and memory requests and limits, install metrics-server, add an autoscaler for the gateway, write a Locust load test that runs as a Kubernetes Job, find the peak calls per second with p99 under 500 ms, and make a `helm upgrade` under load lose no calls. I chose two things before it started: when Redis can't be reached the gateway refuses calls instead of letting them through, and the target is p99 under 500 ms, the same line as the slow-calls alert. I agreed to its suggestion that the load test use its own agents with very high limits.

**What it got wrong, or what we caught:**
- For a first test on the cluster it guessed at the MCP client library's API instead of reading `gateway/demo_agent.py`, which already showed how. The guess failed and it read the file.
- A raw curl test of the MCP protocol gave a misleading error because one header was dropped by how the shell split an unquoted variable. Redone properly, it showed the 2026-07-28 protocol needs `Mcp-Method` and `Mcp-Name` headers and `_meta` in every request, which the load test now sends.
- Two of its load test SQL queries used columns that don't exist (`total`, `price`). It found them by running each query through the gateway before the load test, and fixed them from `db/shop.sql`.
- The first load test run counted 26 calls as failures that were really the gateway not knowing the brand new keys yet (it reads keys every 10 seconds). `k8s/loadtest.sh` now waits until the gateway accepts the new keys before it starts. The same run printed "agents: 0" because it read the number of running agents after they had stopped.
- It set the gateway's CPU request from idle use (100m). Under load the autoscaler then ran 5 copies at only 25 calls a second, because a call costs about 8 ms of CPU. The request is now 250m.
- Its first list of "unused" Docker images marked our own images as unused, because it compared names the wrong way. It noticed and didn't delete anything from that list.
- Its upgrade test script said "not replaced" for a copy that was still shutting down. It now waits for the old copies to be gone before checking.
- One chart check printed a stray "use --debug flag to render out invalid YAML" line once, while committing. It couldn't make it happen again, and the commit passes the check on its own; the cause is unknown.
- It tried to explain the Redis timeouts under load twice without evidence: first DNS, then dropped TCP connection requests. It measured both (3,000 lookups and 3,000 connections, none slow) and dropped each guess. What the evidence does support: the gateway's event loop falls more than a second behind when the VM is short of CPU.

- **It deleted my local Compose database without asking.** For the fresh-clone check it cloned the repo and ran `docker compose down -v` there to clean up. `docker-compose.yml` sets `name: toolgate`, so the clone was not a separate Compose project: it used my stack's containers, and `down -v` deleted their Postgres volume (my local agents, keys and audit rows). I had told it to ask before deleting anything; it didn't check what the command would reach. The cluster was not affected. Fresh-clone checks now use their own project name (`docker compose -p`).
- The same first fresh-clone run also failed for two reasons of its own making: it put the clone in `/private/tmp`, which Colima doesn't share with Docker (the README says to keep the repo in your home folder), and it left one `.env`'s admin token in the shell, which `k8s/check.sh` then used.

**How we checked:**
- Done check, all in `docs/results.md`: the peak was 145 calls a second at 150 agents with p99 420 ms (middle of three runs: 330, 420 and 990 ms; one of three was over the 500 ms line). The autoscaler went from 1 copy to 5, its maximum. Three rolling upgrades under 50 agents each lost 0 of about 11,600 calls (24 failed before the shutdown changes). The gateway adds 14.8 ms to a call at p99, under the PRD's 20 ms. The test that several gateway copies share one rate limit runs in CI. **Step 11 passed**, apart from the green CI run on the pull request, which is still to come.
- Every load test answer was checked, not just its HTTP status: wrong tool lists, tool errors and refusals for the wrong reason count as failures.
- The shared limit on the cluster: the reader agent (30 calls a minute) got 32 of 60 calls through the front door, against 60 of 60 in Step 8. A version of the rate limiter that read and wrote Redis in two steps let 50 of 50 concurrent calls through in the race test, so the test catches that mistake.
- With Redis stopped in Compose, calls were refused at once with the clear message; after Redis came back they worked again without restarting the gateway.
- The bug hunt found three bugs, each shown by a failing test first: the failing-calls alert stayed quiet when Redis was down (a promtool case), a Redis password with `/`, `#` or `?` crashed the gateway and printed part of the password (a startup test), and the chart accepted autoscaler settings Kubernetes would reject (three chart checks).
- Fresh clone, following the README, in its own Compose project: 279 Python tests at 80.16% coverage, all seven services healthy, the demo worked as reader and analyst, both agents' rate limit counts were in Redis, and all chart checks passed. From a clone, `make up` finished in 32 seconds, a 50-agent load test and an upgrade under load had 0 failed calls, and the gateway added 13.9 ms at p99.
- 278 Python tests in the repo (80.26% coverage, down from 81.61%: the latency script's network part has no test), 22 tickets-server and 44 admin-api tests. shellcheck finds nothing in the new scripts.

## Step 12: the audit queue

**What I asked:** Take the audit write off the call path. The gateway puts one event per call on a Redis stream, and a new Java service, audit-service, saves the events to Postgres in batches, acknowledges them only after they are saved, takes back what a crashed copy left, and lets a reviewer search the log. Done check: the Step 11 load test before and after, deleting the audit-service pod under load with no gaps and no doubles, and finding a blocked call through the API. I agreed to four changes it proposed to the PRD: the gateway writes to Postgres itself if Redis can't take an event; audit-service owns the table with its own role and Flyway; a plain read loop instead of Spring's listener container (it checked the jar: the listener takes one record at a time); Redis flushes its append-only file once a second. When it asked, I chose to delete events after saving them, so the stream holds only the backlog.

**What it got wrong, or what we caught:**
- Its first baseline load test ran while Maven and the Python tests were running on the same laptop. The numbers were too slow for the wrong reason; it threw them away and ran the two versions taking turns instead.
- It ran `ruff format`, which this project doesn't use, and it changed 9 files it hadn't touched. It put them back exactly with git.
- A real bug found by its own tests: if the stream or the group disappeared, audit-service would have failed on every round forever, because it remembered having made the group. It now makes it again after `NOGROUP`.
- A second real bug, found while attacking the code: a pending event deleted from the stream by hand was sent to the dead stream as if the gateway had sent a broken event. A test showed it failing first, then passing with the fix.
- A third real bug, found by sending bad input to the running API: a search with a NUL character answered 503, "the database is unavailable", because Postgres refused the query and the error handler took that for an outage. A monitor would have seen audit-service as down. Searches now write NUL as `\0`, the way events are saved, and a test showed the 503 first.
- Several of its own test mistakes: a setup step deleted the consumer group the next test needed, and a helper used up the event it was meant to leave pending.
- While splitting changes into commits, it staged the wrong parts of `values.yaml` once and had to redo the commit.
- Its crash test script read audit-service's numbers from port 9090; the cluster uses 9000. It found that by running it.
- **The new gateway failed more calls under load.** At first it wrote it off as noise. When the failures kept rising (0, 14, 51 against the old gateway's 5, 0, 1) it measured instead of guessing, and ruled out Redis CPU use, the gateway's CPU per call, and Redis's disk writes. Redis's slow log and its tiny CPU request (50m) pointed to Redis waiting its turn for CPU; at 250m the failures went to 0, 0 and 3. The old gateway was not rerun at 250m.
- On this day the laptop was slower than in Step 11, so both versions missed the 500 ms p99 line and the 20 ms added-time target. It wrote that down instead of comparing with the Step 11 numbers.

**How we checked:**
- Done check, all in `docs/results.md`: p99 at 150 agents went from 1,100 ms to 830 ms as the agents saw it (middle of three runs each, taking turns on the same cluster). Deleting the audit-service pod under load: 8,004 calls answered, 8,004 rows, no doubles, nothing left in the stream. Killing its process: 8,117 and 8,117. A blocked `sql_query` call by the reader agent was found through `GET /audit`. **Step 12 passed**, apart from the green CI run on the pull request, which is still to come.
- In both crash runs nothing happened to be pending at the moment audit-service stopped, so the claim path was covered by the Java tests, not by the cluster run.
- In Compose: a call with a wrong key went through Redis and audit-service into Postgres in about 0.14 seconds and was found through the API.
- Bug check before the push: 287 Python tests at 80.72% coverage and ruff clean; audit-service 25 tests, admin-api 44, tickets-server 22, all with the coverage check met; all chart checks; shellcheck on the five cluster scripts; `k8s/check.sh` on the cluster passed. The audit-service image on the cluster during the crash tests did not yet have the two last fixes, which only touch events deleted by hand and searches with NUL.

## After Step 12: the demo

**What I asked:** A script for the demo video, a simple diagram and the top of the README, then rehearse it on the cluster before I record.

**What it got wrong, or what we caught:**
- Its first summary filter in `scripts/demo.sh` didn't match the load test's "tool calls answered" line; it fixed that before the first run.
- The rehearsal showed a dip in calls when it deleted a gateway copy. Instead of calling it a measuring artifact, it broke the calls down per copy and found the real cause: the 4 copies the autoscaler added got no calls at all, because every agent kept its first connection. I chose to fix it in the gateway rather than record around it.
- The new middleware broke two existing tests that reached inside the app; it changed how they unwrap it, not what they check.

**How we checked:** 6 new tests, one through a real uvicorn server and socket showing the client reconnects; all 293 Python tests at 81.41% coverage. On the cluster, per-copy call rates from Prometheus before and after (in `docs/results.md`): new copies went from 0 calls to about the same share as the first, and the demo's load test had 0 failed calls with a copy deleted, at p99 220 ms against 1,600 ms before (one run each).

