# Load test results (Step 11)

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
