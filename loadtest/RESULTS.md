# Load test results

## Setup

Measured on 2026-12-21 with `docker compose` on one Linux machine: 14 vCPU, 15 GB RAM. The same machine
also ran other unrelated containers and the k6 load generator itself, so these numbers are
conservative.

- Two backend instances (`api-1`, `api-2`), each running 2 uvicorn worker processes, behind Nginx.
- PostgreSQL 16, Redis 7, and the Arq worker.
- Script: `loadtest/k6.js` with its defaults:
  - 50 agents over 10 inboxes, each with a staff WebSocket;
  - 1,000 visitors arriving at 20/s, each with a visitor WebSocket;
  - 1 message per visitor every 5 s;
  - full load held for 10 minutes.

## Final run (`results/full-run-k6.txt`, `results/full-run-summary.json`)

| Target (brief) | Result | |
|---|---|---|
| 1,000 concurrent visitor WebSockets for 10 min | 1,000 connected and held for 10 min | ✅ |
| 50 concurrent staff connections | 50 | ✅ |
| 200 messages per second | 124,637 messages; about 200/s during the 10-minute hold (1,000 visitors × 1 per 5 s) | ✅ |
| p95 REST latency < 300 ms | **27.8 ms** (median 11.6 ms, max 1.28 s) | ✅ |
| p95 delivery visitor → agent < 500 ms | **30 ms** (median 12 ms, max 376 ms) | ✅ |
| 20 new conversations/s, all assigned, no duplicates | 1,000 chats in 50 s; all 1,000 assigned; 0 assigned twice (checked in the database) | ✅ |
| Error rate < 0.5% | **0.00%** (0 of 126,798 requests) | ✅ |
| Lost or duplicated messages | **0 lost, 0 duplicated** (every visitor compared what it sent with the stored history); every message also came back live; every history numbered 1…n with no gaps | ✅ |

## Round-robin fairness (`loadtest/fairness.py`, `results/fairness.txt`)

1,000 new chats were sent through the load balancer to both instances, 40 at a time, across 10
online agents. Result: **exactly 100 each**, with one "Assigned" event per chat (110 new chats/s).

## Failure drills (`loadtest/drills.sh`, `results/drills.txt`)

300 visitors were under load the whole time, while:
- `api-1` was killed,
- 30 s later it was started again,
- 35 s after that, Redis was restarted.

Result:
- **0 lost and 0 duplicated** messages;
- **0 failed HTTP requests** (Nginx retried on the surviving instance);
- 158 visitor reconnects, all of which caught up;
- delivery p95 of 16 ms over the whole run.

The system recovered without any manual step. After Redis came back, a transcript email was queued and
sent normally.

## What broke first, and what I changed

These are three earlier runs of the same full test, in order:

| Run | Messages/s | REST p95 | Delivery p95 | Errors | Lost/dup |
|---|---|---|---|---|---|
| 1 | 121 | 5.45 s | 13.4 s | 13.3% | 0 / 0 |
| 2 | 137 | 1.21 s | 1.71 s | 9.1% | 0 / 0 |
| 3 (final) | ~200 | 27.8 ms | 30 ms | 0% | 0 / 0 |

**Run 1: the load balancer starved one instance.**
- What happened: Nginx used `least_conn`. That method counts the long-lived WebSockets, so it sent
  almost every short REST request to whichever instance held fewer sockets. One instance sat at 100%
  CPU while the other was at 10%. Separately, Uvicorn closes idle keep-alive connections after 5 s
  while Nginx kept reusing them, which caused "connection reset by peer". With `max_fails=1`, each
  reset took an instance out of rotation, and the result was "no live upstreams" 502s.
- What I changed:
  - plain round robin;
  - Uvicorn `--timeout-keep-alive 75`, longer than Nginx's upstream `keepalive_timeout 30s`;
  - `max_fails=3`;
  - 2 worker processes per instance.

**Run 2: one bug became site-wide 502s.**
- What happened: the chat list's unread-count subquery wasn't correlated to the outer chat. Once a
  staff member had read more than one chat, `GET /api/conversations` failed with a 500. A dashboard left
  open during the test reloaded that list on every live event. Each unhandled exception made Uvicorn
  close its keep-alive connection, so the *next* request Nginx sent on that connection was reset. Those
  were mostly visitors' message POSTs, which turned into 502s.
- What I changed:
  - fixed the query, with a regression test;
  - the app now turns any unexpected error into a clean JSON 500 without dropping the connection
    (a plain ASGI middleware, which also replaced the slower `BaseHTTPMiddleware`; there's a test);
  - message POSTs may be retried on the other instance (`non_idempotent`), which is safe because
    `client_msg_id` de-duplicates them;
  - the dashboard reloads its list at most once every 2 s however many events arrive.

**Before both runs (found while reading the code).**
- What happened: every new chat also ran the "release chats from agents who lost access" scan over all
  open chats.
- What I changed: that scan now runs only when users, access or status change. New chats only drain
  the queue.

Across every run, including the bad ones, no acknowledged message was ever lost or duplicated.
Messages are committed before they're acknowledged, de-duplicated by `client_msg_id`, and numbered
with a gap-free `seq` that clients catch up from.
