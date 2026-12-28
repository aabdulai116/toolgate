# Postmortem: sql-server down for about 4 minutes

**Date:** 2026-12-28
**Where:** the local kind cluster (`make up`)
**Kind of incident:** a planned drill, the Step 10 done check. sql-server
was turned off on purpose to test the dashboard, the alert and the runbook.
Nothing real depended on it, but it was handled as if something did.
**Blameless:** this looks at how the system behaved, not at who did what.

## Summary

sql-server was scaled to zero replicas at 17:36:47. For the next 3 minutes
and 45 seconds every `sql_query` call failed with "the sql server is
unavailable right now". The `ToolGateFailingCalls` alert fired 2 minutes and
31 seconds after the break. Following `docs/runbook.md`, sql-server was
scaled back to one replica at 17:40:28 and was serving again 4 seconds later.
The alert cleared on its own at 17:41:35.

## Impact

- 56 `sql_query` calls failed, all from the `analyst` agent (the only agent
  allowed to use it). Each got an error answer within milliseconds; none hung.
- At the worst minute, 27% of the calls the gateway forwarded failed.
- The notes and tickets tools kept working the whole time. The traffic loop
  (`scripts/traffic.py`) saw 0 failed requests to the gateway itself.
- Latency did not change: p99 stayed at or below 74 ms, because a refused
  connection fails at once.

## Timeline (local time)

| Time | What happened |
| --- | --- |
| 17:33 | Traffic loop running: about 1 call per second, mixed allowed, blocked and bad-key calls |
| 17:36:47 | `kubectl -n toolgate scale deployment sql --replicas=0` |
| 17:37:18 | The error ratio passed 5%; the alert went to *pending* |
| 17:39:18 | 2 minutes over 5%: the alert went to *firing* and reached Alertmanager |
| 17:40 | Runbook, "How to check": the Upstream errors panel showed `sql unavailable`; `kubectl get deployments` showed `sql 0/0`; the gateway log said `could not reach sql for query` |
| 17:40:28 | Runbook, "How to fix": `kubectl -n toolgate scale deployment sql --replicas=1` |
| 17:40:32 | `rollout status` reported sql-server ready; calls succeeded again |
| 17:41:35 | The alert resolved in Prometheus |
| 17:42:05 | Alertmanager showed no active alerts |

## How it was noticed

By the alert, as designed, plus the Upstream errors panel. Screenshots:
`docs/screenshots/step10-dashboard-sql-down.png` and
`docs/screenshots/step10-alertmanager-firing.png`.

## What went well

- The gateway kept sql-server's tools in its list while the server was down,
  so agents got a clear "unavailable" error, not "unknown tool". That is the
  behavior chosen in Step 3, and it is what made the failure countable.
- One broken tool server didn't affect the others.
- The runbook's first three checks pointed straight at the cause.
- The fix was one command, and the alert cleared without anyone touching it.

## What went badly or could be better

1. **Nobody would have been told.** Alertmanager's receiver is `null`, the
   chart's default: the alert showed on the Alertmanager page and went no
   further. In a real setup an alert that nobody sees is the same as no
   alert.
2. **2.5 minutes from break to alert.** For a tool server that is simply
   off, that is slow: 30 seconds for the 1-minute rate to pass 5%, then the
   2-minute `for`. The `for` avoids alerts on a single bad minute, so
   shortening it is a trade-off, not a free fix.
3. **Nothing said "sql-server has zero pods".** The alert talks about failing
   calls. A rule on the number of ready replicas would name the cause
   directly, but needs kube-state-metrics, which is turned off to save memory.
4. **Kubernetes didn't help.** It keeps the number of copies it is told to
   keep. Scaled to zero is a valid, intended state to it, which is why the
   PRD asks for `scale` instead of deleting the pod.
5. **The latency alert can't catch this kind of outage**, since failures are
   fast. That is fine as long as the error alert exists; it is worth knowing
   that the two alerts cover different failures.

## Action items

| What | Why | When |
| --- | --- | --- |
| Send alerts somewhere (an email or a chat channel) through an Alertmanager receiver | Item 1 | When ToolGate runs anywhere other than a laptop |
| Keep the 2-minute `for`; revisit after the Step 11 load test with real numbers | Item 2 | Step 11 |
| Consider kube-state-metrics and a "deployment has no ready pods" alert | Item 3 | If memory allows, after Step 11 |
| Run this drill again after big changes to the gateway | Keeps the runbook honest | Each release |
