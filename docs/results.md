# Load test results

Step 11 measured how much ToolGate handles; Step 12 measured what the audit queue changed and tested a crash of audit-service. Step 12 is at the end.

# Step 11

Measured on 2026-12-29 on a laptop: a kind cluster with one node, inside a Colima VM with 4 CPUs and 6 GB of memory, on a Mac. The load test itself (Locust) runs on the same 4 CPUs as everything it tests, along with Prometheus and Grafana. These numbers describe that laptop, not what ToolGate would do on real servers, and they move with whatever else the Mac is doing at the time.

## Summary

| Question | Answer |
|---|---|
| Peak calls per second with p99 under 500 ms | **145 calls a second** (150 agents), p99 420 ms. Middle of three runs. |
| p99 at that load | **420 ms** as the agents saw it, 363 ms inside the gateway. The three runs gave 330, 420 and 990 ms. |
| Gateway copies the autoscaler ran | **5**, the most it is allowed, in all three runs. It starts at 1 when idle. |
| Failed calls during a rolling upgrade under load | **0** in each of three runs (about 11,600 calls each). 24 failed before the shutdown changes. |
| Time the gateway adds to a call (PRD target: under 20 ms at p99) | **14.8 ms at p99**, 8.5 ms at p50 |
| Several gateway copies share one rate limit | **Yes.** Tested in CI (`gateway/tests/test_rate_limit.py`), and on the cluster: 32 of 60 calls got through for an agent allowed 30 a minute, against 60 of 60 in Step 8. |

The load counts as passing only if every answer is right, not just HTTP 200: allowed calls must return a result, the tool list must be exactly the agent's tools, and a forbidden call must be refused as "not permitted".

## The load

`loadtest/locustfile.py`, Locust 2.49.0, run inside the cluster as a Kubernetes Job against the gateway's Service (`http://gateway:8000`). Each fake agent waits 0.5 to 1.5 seconds between calls.

- 9 in 10 agents are analysts: list tools, `notes_search`, `notes_read`, `sql_list_tables`, `sql_query`, `tickets_search`, `tickets_get`.
- 1 in 10 are readers: `notes_search`, and now and then `sql_query`, which must be refused.
- Both use load test agents allowed 100,000 calls a minute (`k8s/loadtest-agents.yaml`), so the test measures the gateway, not its rate limit.
- Each run starts 10 agents a second and then runs for 3 minutes. Numbers count only after every agent is running (`--reset-stats`).
- "p99, Locust" is what the agents saw. "p99, gateway" is the gateway's own number from Prometheus (`toolgate_tool_call_duration_seconds`, forwarded calls only, over the run).

## Finding the peak

One run per level first, to find where p99 crosses 500 ms:

| Agents | Calls a second | Failed | p99, Locust | p99, gateway | Most copies |
|---|---|---|---|---|---|
| 10 | 10.1 | 0 | 81 ms | 67 ms | 3 |
| 25 | 24.7 | 0 | 42 ms | 45 ms | 4 |
| 50 | 48.3 | 3 | 790 ms | 396 ms | 5 |
| 100 | 98.4 | 0 | 77 ms | 61 ms | 5 |
| 150 | 146.5 | 0 | 240 ms | 213 ms | 5 |
| 175 | 151.6 | 26 | 2,200 ms | 1,910 ms | 5 |
| 200 | 188.9 | 0 | 750 ms | 691 ms | 5 |

These single runs used the first resource settings, except 175, which came after the tuning below. 175 agents doing worse than 200 is the clearest sign of how much a single run varies on this laptop.

Then 150 agents three times, with the final settings:

| Run | Calls a second | Failed | p50 | p99, Locust | p99, gateway | Copies at start → most |
|---|---|---|---|---|---|---|
| 1 | 145.4 | 0 | 17 ms | 330 ms | 250 ms | 3 → 5 |
| 2 (middle) | 145.1 | 0 | 16 ms | **420 ms** | 363 ms | 5 → 5 |
| 3 | 143.6 | 0 | 17 ms | 990 ms | 777 ms | 5 → 5 |

The middle run is under 500 ms; one of the three was not. CPU pressure in the VM (the share of time programs waited for a CPU, from `/proc/pressure/cpu`, 10-second average) was about 3% at rest and rose to 20–34% during the runs, highest during run 3.

![Grafana during the three 150-agent runs](screenshots/step11-dashboard-150-agents.png)

The three tall humps from 17:48 are the 150-agent runs; the three smaller ones before them are the 50-agent upgrade runs below. The dashboard's p99 is worked out over 1-minute windows, so it shows short spikes above 500 ms that the p99 over a whole run smooths out.

### What limits it

The CPU. At 150 agents the cluster used about 2 of its 4 CPUs on ToolGate's parts (sampled with `kubectl top` every 30 seconds):

| Part | CPU |
|---|---|
| gateway, all copies | 1,191m |
| Postgres (mostly audit rows) | 168m |
| sql-server | 118m |
| notes-server | 96m |
| Locust | 87m |
| tickets-server | 30m |
| Redis | 11m |
| admin-api | 5m |

The rest goes to Kubernetes itself, Prometheus and Grafana. The gateway costs about 8 ms of CPU per call. Most of that is likely the fresh connection it opens to the tool server for each call (two HTTP requests per call; see `docs/design.md`), but that has not been measured separately.

When the VM runs short of CPU, the gateway's event loop falls behind. Above about 150 agents it fell more than a second behind at moments, so its 1-second limit for asking Redis ran out even though Redis had answered: the 26 failures at 175 agents (and 3 at 50, while a new copy was starting) were all "the gateway can't check rate limits right now". The gateway refuses a call when it can't check the limit, as designed. Two other explanations were tested and ruled out: slow DNS lookups (3,000 lookups from a gateway pod, slowest 12 ms) and lost TCP connection requests (3,000 new connections to Redis, slowest 17 ms).

## Tuning from the first runs

- **Gateway CPU request: 100m → 250m.** With 100m the autoscaler ran 5 copies at 25 calls a second.
- **Redis time limit: 0.5 s → 1 s.** At 0.5 s, a busy gateway gave up on answers Redis had already sent.
- **Health check time limits: 1 s → 2 s (readiness) and 5 s (liveness).** Under load many healthy pods missed the 1-second limit at the same moment, and one gateway copy was restarted after its liveness checks timed out during the ladder.

## Rolling upgrade under load

`k8s/upgrade-under-load.sh` runs 50 agents for 4 minutes. After 1 minute it rebuilds the gateway image (same code, new image ID) and runs `k8s/up.sh`, whose `helm upgrade` makes Kubernetes replace every gateway copy, a few at a time. It then checks that no old copy is left.

| Version | Calls | Failed | What failed |
|---|---|---|---|
| No shutdown handling | 10,393 | 24 | 22 calls lost when a copy stopped (one hung for 135 s), 2 Redis time-outs |
| 5 s `preStop` wait, 20 s to finish calls | 11,438 | 1 | a connection the old copy closed just as a call was sent on it |
| uvicorn lame duck mode, 20 s to finish calls | 11,448 | 1 | a Redis time-out 2 minutes after the upgrade (not the upgrade) |

Final version, three runs:

| Run | Calls | Failed | p99, Locust | Copies replaced |
|---|---|---|---|---|
| 1 | 11,500 | 0 | 300 ms | 5 of 5 |
| 2 | 11,636 | 0 | 94 ms | 4 of 4 |
| 3 | 11,626 | 0 | 92 ms | 3 of 3 |

What fixed it is in `docs/design.md` ("Rolling upgrades without failed calls"). In short: on shutdown, the gateway keeps serving for 5 seconds while telling every client to close its connection, so each one reconnects to a copy that is staying, then waits up to 20 seconds for calls in progress.

## Time the gateway adds

`k8s/added-latency.sh` makes the same `notes_search` call 500 times straight to notes-server and 500 times through the gateway, taking turns, one call at a time, from inside the cluster, with no other load.

| | p50 | p99 |
|---|---|---|
| Straight to notes-server | 0.8 ms | 1.8 ms |
| Through the gateway | 9.3 ms | 16.6 ms |
| **Added by the gateway** | **8.5 ms** | **14.8 ms** |

Under the PRD's 20 ms target, measured on an idle cluster. Under heavy load the added time grows, because the gateway is the part that runs out of CPU first.

## Exact commands

From the repo folder, with the cluster up (`make up`) and the Compose stack stopped (`docker compose stop`) to leave memory for the cluster:

```bash
docker compose build loadtest
k8s/loadtest.sh 10 1
k8s/loadtest.sh 25 3 10
k8s/loadtest.sh 50 3 10
k8s/loadtest.sh 100 3 10
k8s/loadtest.sh 150 3 10
k8s/loadtest.sh 175 3 10
k8s/loadtest.sh 200 3 10
```

The three peak runs (run one after another, 90 seconds apart):

```bash
k8s/loadtest.sh 150 3 10
```

The three upgrade runs:

```bash
k8s/upgrade-under-load.sh 50 4
```

The added time:

```bash
k8s/added-latency.sh 500
```

Arguments: number of agents, minutes, agents started per second. Every run's full Locust report is saved in `.tools/loadtest/` (not committed).

# Step 12: the audit queue

Measured on 2026-12-30 on the same laptop and cluster as Step 11. The laptop was slower than on 2026-12-29: the Step 11 gateway itself measured a p99 of 880 to 1,200 ms at 150 agents, against 330 to 990 ms the day before. So only numbers from the same day are compared below, and the PRD's 500 ms line is missed by both versions on this day.

## Summary

| Question | Answer |
|---|---|
| p99 at 150 agents, before and after (PRD: write it down, whatever it is) | **Before: 1,100 ms. After: 830 ms.** Middle of three runs each, as the agents saw it. |
| Failed calls at 150 agents | Before: 5, 0 and 1. After, as first built: 0, 14 and 51. After the fix below: **0, 0 and 3**, in about 23,500 calls a run. |
| audit-service pod deleted during a load test | **Pass.** 8,004 calls answered, 8,004 audit rows, no doubles, nothing left in the stream. |
| audit-service's process killed during a load test | **Pass.** 8,117 calls answered, 8,117 audit rows, no doubles, nothing left in the stream. |
| Find one blocked call through the audit API | **Pass.** See below. |
| Time the gateway adds to a call, idle (PRD target: under 20 ms at p99) | Before: 15.7, 24.2 and 23.7 ms. After: 20.5, 21.6 and 30.5 ms. Not a clear difference; see below. |

## Before and after

`toolgate/gateway:before` is the gateway from `main` before Step 12 (commit ecb2f9a), which writes each audit row to Postgres before it answers. `toolgate/gateway:dev` is the Step 12 gateway, which adds an event to the Redis stream instead. Everything else in the cluster was the Step 12 version for both. The two took turns on the same cluster, three times each, so that the laptop slowly getting faster or slower would affect both sides alike. The first baseline, run while Maven and the Python tests were running on the same laptop, was thrown away.

Each round: switch the gateway image with `helm upgrade`, wait a minute, `k8s/loadtest.sh 150 3 10`, wait 30 seconds, `k8s/added-latency.sh`, wait 30 seconds.

| 150 agents, 3 minutes | Calls a second | Failed | p50 | p99, agents | p99, gateway |
|---|---|---|---|---|---|
| Before, round 1 | 141.5 | 5 | 19 ms | 880 ms | 606 ms |
| Before, round 2 | 140.8 | 0 | 22 ms | 1,100 ms | 829 ms |
| Before, round 3 | 142.8 | 1 | 19 ms | 1,200 ms | 614 ms |
| After, round 1 | 141.8 | 0 | 27 ms | 550 ms | 488 ms |
| After, round 2 | 140.4 | 14 | 18 ms | 1,000 ms | 600 ms |
| After, round 3 | 137.3 | 51 | 19 ms | 820 ms | 563 ms |
| After, Redis at 250m, run 1 | 141.1 | 0 | 25 ms | 830 ms | 713 ms |
| After, Redis at 250m, run 2 | 141.7 | 0 | 19 ms | 920 ms | 687 ms |
| After, Redis at 250m, run 3 | 141.3 | 3 | 22 ms | 750 ms | 611 ms |

"p99, gateway" is measured before the audit write in both versions (`gateway/gateway_server.py` records the duration, then writes the audit entry), so it doesn't show the change. "p99, agents" does: it includes waiting for Postgres before, and for Redis after.

**What it shows.** As the agents saw it, p99 was lower after the change in every run (550 to 1,000 ms, against 880 to 1,200 ms). Three runs a side on a busy laptop is not much, so this says "lower", not by how much.

**The failures, and the fix.** As first built, the Step 12 gateway failed more calls under load, more each round: 0, 14, 51. All but one were "the gateway can't check rate limits right now", a Redis timeout. Redis itself used about 20m of CPU (2% of a core, from `kubectl top` every 15 seconds), and the gateway used the same CPU per call in both versions, but Redis's slow log showed single commands taking 10 to 13 ms. Redis asked Kubernetes for only 50m of CPU, and when the node is busy, CPU is shared in proportion to what each pod asked for, so Redis waited for its turn. Since Step 12 every tool call waits on Redis twice (the rate limit, then the audit event) instead of once, so the gateway felt it more. With Redis's request raised to 250m (commit 41d0364), three runs failed 0, 0 and 3 calls, about as many as the old gateway. The 3 left are the cause Step 11 found: with all 4 CPUs busy, a gateway copy falls more than a second behind. The old gateway was not rerun with Redis at 250m.

**Time added on an idle cluster.** The p99 of the time added by the gateway moved between 15.7 and 30.5 ms over the six rounds, and climbed during the session on both sides (p50 stayed between 8.4 and 9.3 ms). The middle of three was 23.7 ms before and 21.6 ms after. That's no clear difference between the versions, and it is over the PRD's 20 ms on this day for both, against 14.8 ms in Step 11 on a quieter laptop.

## Stopping audit-service during a load test

`k8s/audit-kill-test.sh` checks the stream is empty, counts the audit rows of the load test's agents, starts a 50-agent load test for 3 minutes, stops audit-service after one minute, waits until the stream is empty again, and then compares the rows added with the tool calls the load test got an answer to. Every answered call, even a refused one, should have exactly one row.

`delete` deletes the pod with no grace period, as a lost node would:

```
calls: 8475, failed: 0
tool calls answered: 8004
audit rows added:    8004
doubles (same call_id twice): 0
left in the stream:  0
left pending:        0
events claimed by pod/audit-service-69759d655-gqhlf since it started: 0.0 (container restarts: 0)
PASS  one audit row for every call, nothing left behind
```

`kill` sends SIGKILL to the Java process, so Kubernetes restarts the container in the same pod, under the same consumer name:

```
calls: 8610, failed: 0
tool calls answered: 8117
audit rows added:    8117
doubles (same call_id twice): 0
left in the stream:  0
left pending:        0
events claimed by pod/audit-service-69759d655-gqhlf since it started: 0.0 (container restarts: 1)
PASS  one audit row for every call, nothing left behind
```

Events waited in Redis while audit-service was gone (the backlog went up to 11) and were saved when it came back. In both runs nothing was pending at the moment it stopped: its batches take milliseconds, so stopping it in the middle of one is luck. The two crash cases that matter there are tested in `AuditStreamTest`: a copy that read events and died before saving them (another copy claims them after 30 seconds), and one that saved them and died before acknowledging them (they are saved again and still make one row).

## Finding a blocked call

Through the audit API on the cluster, as the done check asks:

```bash
kubectl -n toolgate port-forward svc/audit-service 18091:8091 &
curl "http://127.0.0.1:18091/audit?outcome=blocked&agent=reader&limit=1" -H "Authorization: Bearer $AUDIT_TOKEN"
```

```json
{"items":[{"id":2,"call_id":"75e8fd67-7aef-4f64-a5ae-c02f38fa621a","time":"2026-12-30T14:44:19.767426Z","agent":"reader","method":"tools/call","tool":"sql_query","outcome":"blocked","reason":"not permitted","duration_ms":0.36,"input_bytes":47,"saved_at":"2026-12-30T14:44:20.000862Z"}],"next_cursor":null}
```

The reader agent tried `sql_query`, which it isn't allowed, and the row was saved about 0.23 seconds after the call.

## Exact commands

```bash
k8s/loadtest.sh 150 3 10
k8s/added-latency.sh 500
k8s/audit-kill-test.sh delete 50 3
k8s/audit-kill-test.sh kill 50 3
```

For "before", the Step 11 gateway was built from `main` in a separate worktree, loaded into kind, and switched to with `helm upgrade toolgate charts/toolgate -n toolgate --reuse-values --set gateway.image=toolgate/gateway:before`. A database made before Step 12 still has the old `public.audit_log` table, which the old gateway writes to.

# After Step 12: new gateway copies get calls

Found while rehearsing the demo (`scripts/demo.sh`, 100 agents for 3 minutes, starting from 1 gateway copy). The autoscaler went from 1 copy to 5, but the copies it added got no calls: every agent had connected to the first copy and kept that connection. Calls a second per copy, from Prometheus (`sum by (pod) (rate(toolgate_tool_calls_total[30s]))`):

| | The first copy | Each copy the autoscaler added |
|---|---|---|
| Before the fix | 80 to 84, all of the traffic | 0, until the demo deleted the first copy and its agents reconnected |
| After the fix | 70 to 88, then 15 to 27 once the others were ready | 7 to 9 in its first 20 seconds, then 16 to 24 |

The fix closes each agent connection after 30 seconds (`docs/design.md`, "New copies get calls too"). The same demo run, one run each:

| 100 agents, 3 minutes | Before | After |
|---|---|---|
| Failed calls (a copy deleted during the run) | 0 of 15,583 | 0 of 16,675 |
| Calls a second | 91.2 | 97.6 |
| p99, as the agents saw it | 1,600 ms | 220 ms |

Step 11's numbers above stand: each of those runs started with the copies already running, so the load was already spread.

