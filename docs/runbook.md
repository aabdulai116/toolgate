# ToolGate runbook

The page to open when a ToolGate alert fires. Each alert says what it means,
how to find out what is wrong, and how to fix it. The alerts are defined in
`charts/toolgate/templates/monitoring.yaml` and tested in
`k8s/alert-rules-test.yaml`.

All commands run from the repo folder on the computer with the kind cluster
(`make up`). They need the tools in `.tools/bin`:

```bash
export PATH="$PWD/.tools/bin:$PATH"
```

## Opening the monitoring pages

None of them has a route from outside the cluster. Each is reached with a
port-forward that only this computer can use. Run each in its own terminal
and stop it with Ctrl+C.

| Page | Command | Address |
| --- | --- | --- |
| Grafana (dashboard "ToolGate") | `kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80` | http://localhost:3000 (user `admin`, password `GRAFANA_ADMIN_PASSWORD` in `.env`) |
| Alertmanager (firing alerts) | `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093` | http://localhost:9093 |
| Prometheus (targets, queries) | `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090` | http://localhost:9090 |

First check for every alert: in Prometheus, open **Status > Targets** and
make sure the `gateway` targets are `UP`. If Prometheus can't reach the
gateway, the panels show nothing and the alerts can't be trusted either way.

## ToolGateFailingCalls

**What it means.** More than 5% of the tool calls that the gateway sent to a
tool server failed, for 2 minutes in a row. Failed means the tool server
couldn't be reached (`unavailable`), didn't answer within 10 seconds
(`timeout`), or refused the request (`rejected`). Since Step 11 it also
counts calls the gateway refused because it couldn't reach Redis to check the
rate limit. Agents are getting errors instead of answers.

Not counted: blocked calls (the gateway refusing an agent is the gateway
working) and `tool_error` (the tool said the agent's input was wrong). Those
show on the dashboard but don't fire this alert.

Severity: critical.

**How to check.**

1. Grafana, ToolGate dashboard, **Upstream errors** panel. The legend says
   which server and which kind. Usually it is one server. If the panel is
   empty but the alert fires, it is Redis: go to step 6.
2. Is that server running?

   ```bash
   kubectl -n toolgate get deployments
   kubectl -n toolgate get pods -l app=<server>
   ```

   `READY 0/0` means it was scaled to zero. `0/1` with `CrashLoopBackOff` or
   restarts going up means it is crashing.
3. Why is it crashing or not ready?

   ```bash
   kubectl -n toolgate describe pod -l app=<server>
   kubectl -n toolgate logs deployment/<server> --tail 50
   ```

   For sql-server, check Postgres too: `kubectl -n toolgate get pods -l app=postgres`.
4. If the kind is `timeout`, the server is up but slow. Check the
   **Latency** panel and the ToolGateSlowCalls section below.
5. The gateway's own log names the server for every failed call:

   ```bash
   kubectl -n toolgate logs deployment/gateway --tail 50 | grep -E "could not reach|timed out|rejected"
   ```
6. Redis. The gateway logs "rate limit check failed ... cannot reach Redis"
   for every call it refuses, and Prometheus counts them in
   `toolgate_rate_limit_errors_total`:

   ```bash
   kubectl -n toolgate logs deployment/gateway --tail 50 | grep "rate limit check failed"
   kubectl -n toolgate get pods -l app=redis
   ```

   "Timeout" (not "Connection refused") with Redis running usually means the
   gateway itself is short of CPU: see the load test notes in `docs/results.md`.

**How to fix.**

- Scaled to zero: `kubectl -n toolgate scale deployment <server> --replicas=1`,
  then `kubectl -n toolgate rollout status deployment/<server>`.
- Crashing after a change: roll back the release with
  `helm -n toolgate history toolgate` and `helm -n toolgate rollback toolgate <revision>`.
- Postgres down (sql-server only): fix Postgres first; sql-server recovers by
  itself on the next call.
- Redis down: `kubectl -n toolgate rollout restart deployment/redis`. The
  gateway needs no restart; calls work again as soon as Redis answers. Rate
  limit counts start fresh, so agents get a full bucket.
- No change needed in the gateway: it keeps the server's tool list while the
  server is down and forwards to it again as soon as it answers.

**Done when** the Upstream errors panel drops back to zero and the alert
leaves Alertmanager (it resolves on its own within about a minute of the
errors stopping).

## ToolGateSlowCalls

**What it means.** The slowest 1 in 100 tool calls (p99) has taken more than
500 ms for 2 minutes in a row. Only calls the gateway sent to a tool server
are timed. Agents still get answers, just slowly.

Severity: warning.

**How to check.**

1. Grafana, **Latency: p50 and p99**. If p50 is high too, everything is slow;
   if only p99 is, a few calls are slow.
2. Which tool is slow? In Prometheus, run:

   ```promql
   histogram_quantile(0.99, sum by (le, tool) (rate(toolgate_tool_call_duration_seconds_bucket[5m])))
   ```

3. Is the gateway itself short of CPU or memory?

   ```bash
   kubectl -n toolgate get pods -l app=gateway
   kubectl -n toolgate describe pods -l app=gateway | grep -E "Restart Count|OOMKilled"
   ```

4. If it is sql_query: sql-server stops each query after 2 seconds, so p99
   near 2 s means queries are hitting that limit. Look at sql-server's log.
5. Is the gateway's call rate unusually high (**Calls per second by tool**)?
   More traffic than usual points to a busy agent; check **Blocked calls** for
   `rate_limited` to see whether the rate limits are holding it back.

**How to fix.**

- One slow tool server: restart it with
  `kubectl -n toolgate rollout restart deployment/<server>` and watch the
  panel. If it stays slow, look at what it depends on (Postgres for sql).
- Slow after a release: roll back with `helm -n toolgate rollback toolgate <revision>`.
- A busy agent: lower its limit through admin-api
  (`PUT /agents/<name>/rate-limit`, see the README).
- Everything slow and the laptop busy: the kind cluster shares this
  computer's CPU. Stop other heavy programs, or the Compose stack if it is
  running at the same time.

**Done when** p99 is back under 500 ms and the alert has resolved.

## After an incident

Write a short blameless postmortem in `docs/postmortems/`: what broke, how it
was noticed, how it was fixed, and what to change. Look at the system, not at
who made the mistake.
