# Architecture

## Components

```mermaid
flowchart LR
    subgraph Browsers
        V[Visitor on customer site<br/>widget.js]
        S[Staff dashboard<br/>admin / agent]
    end
    V -- HTTPS + WSS --> LB
    S -- HTTPS + WSS --> LB
    LB[Nginx load balancer<br/>one public address] --> A1[api-1<br/>FastAPI, async]
    LB -- "/" --> DB[dashboard<br/>React build on Nginx]
    LB -- "/widget.js" --> WH[widget host<br/>Nginx]
    LB --> A2[api-2<br/>FastAPI, async]
    A1 <--> PG[(PostgreSQL<br/>source of truth)]
    A2 <--> PG
    A1 <--> R[(Redis<br/>pub/sub, rate limits,<br/>lockout, presence, job queue)]
    A2 <--> R
    W[Arq worker<br/>transcript email, sweeps] <--> R
    W <--> PG
    W --> M[Mailpit SMTP]
    D[Demo website<br/>own origin] -. snippet in head .-> V
```

| Service | Role |
|---|---|
| `lb` (Nginx) | The one public address. Spreads `/api` and `/ws` over the backends (round robin), retries a dead backend, sends `/widget.js` to the widget host and every other path to the dashboard, and overwrites `X-Forwarded-For` so clients can't fake their address. |
| `dashboard` | The React (Vite) staff app. Its image runs the Vitest suite, builds, and serves the files from Nginx with a strict CSP. |
| `widget` | Nginx serving `widget.js` with cross-origin headers, so customers' websites can load it. |
| `api-1`, `api-2` | Identical, stateless FastAPI instances. Each keeps only its *own* sockets in memory. |
| `postgres` | Every conversation, message, event and job. Messages are saved here before they are acknowledged. |
| `redis` | Cross-instance fan-out (pub/sub), rate limits, login lockout, agent presence and the Arq job queue. Runs with AOF so queued jobs survive a restart. |
| `worker` | Arq: sends transcript emails with retries; every 30 s re-queues due jobs and sets agents offline whose dashboards have all been closed. |
| `migrate` | One-shot on start: creates the JWT secret if none was given, runs `alembic upgrade head`, seeds the admin, a demo agent and the demo inbox. |
| `demo` | A pretend customer site on a different origin, with the snippet pasted in its `<head>`. |
| `mailpit` | Catches the transcript emails. |

## How a visitor's message reaches an agent on another instance

```mermaid
sequenceDiagram
    participant V as Visitor (WS on api-1)
    participant A1 as api-1
    participant PG as PostgreSQL
    participant R as Redis pub/sub
    participant A2 as api-2
    participant S as Agent (WS on api-2)
    V->>A1: POST /api/widget/messages {client_msg_id, body}
    A1->>PG: BEGIN; UPDATE conversations SET last_seq = last_seq + 1 (row lock); INSERT message; COMMIT
    A1-->>V: 201 {id, seq, ...}  (only after the commit)
    A1->>R: PUBLISH livechat:events {to: staff, inbox, event}
    A1->>R: PUBLISH livechat:events {to: visitor, conv, event}
    R-->>A1: event
    R-->>A2: event
    A2->>A2: which of my staff sockets may see this inbox? (cached access, 5 s)
    A2-->>S: {"type": "message", ...}
    A1-->>V: {"type": "message", ...} (echo, confirms delivery)
```

Every instance subscribes to the same channel and delivers each event to the sockets it holds. Access is
checked at delivery time, so an agent never receives events from an inbox they cannot use.

## Correctness decisions

**No lost or duplicated messages.**
- The client creates `client_msg_id`, and `(conversation_id, client_msg_id)` is unique, so a retried send
  returns the saved message instead of a second copy.
- Each message gets a per-chat number, `seq`, assigned under the chat's row lock. The numbers are 1, 2,
  3… with no gaps, in commit order.
- A client that reconnects, or that sees a gap (it gets seq 7 but last showed 5), fetches
  `?after=<last seq>` from Postgres. Postgres is the source of truth, and pub/sub is only the fast path.
- The widget keeps unsent messages in `localStorage` with their id, so a reload or a network drop resends
  them safely.

**Instance or Redis failure.**
- If a backend dies, Nginx sends traffic to the other one. Clients reconnect with backoff and catch up
  by `seq`.
- If Redis goes away, publishing falls back to this instance's own sockets, and rate limits fail open, so
  chat keeps working. The subscriber reconnects with backoff, and when it does it tells every local
  socket to `resync`.
- The transcript queue survives a Redis restart through AOF. Even without it, the worker's sweep
  re-queues due jobs from Postgres.

**Round robin across instances.** Each assignment runs in a transaction that first takes one Postgres
advisory lock (`pg_advisory_xact_lock`). Inside the lock it:
- reads the inbox's pointer (`inboxes.last_assigned`) and the eligible agents (online, active, has
  access, below `max_open`);
- picks the next agent by id after the pointer, wrapping round;
- writes the assignment, the pointer and a timeline event.

Two chats arriving at the same moment on different instances are therefore serialised, so nobody is
assigned twice or skipped. Waiting chats sit in the queue in arrival order. Whenever capacity changes
(an agent comes online, a chat is resolved or transferred, access changes) the queue is drained oldest
first.

I used a Postgres advisory lock rather than a Redis lock because the state it protects lives in
Postgres. The lock is released by the same COMMIT, so a crashed instance can't leave it held.

**Transcript email, sent once.**
1. Resolving inserts a job row in the same transaction as the "resolved" event. `event_id` is unique,
   so one resolve makes one job.
2. Arq carries only the job id.
3. The worker *claims* the row with a conditional `UPDATE … WHERE status='pending'` before sending, so
   a job delivered twice is a no-op.
4. On failure the job is retried after 10 s, 1 min, 5 min and 30 min, then marked `failed`, and the
   outcome is shown on the staff timeline.
5. If a worker dies mid-send, the row's claim goes stale and the sweep picks it up after 5 minutes. The
   message has the same `Message-ID` on every attempt.

## Security model (summary)

- Staff use a JWT (HS256) that carries only the user id and a `token_version`. Role and inbox access are
  read from the database on every request and every socket, so editing the token can't escalate
  anything. Changing the password or deactivating the account increments `token_version`, which logs
  the user out everywhere and closes their sockets.
- Visitors get a separate signed token (different key) that names one conversation. Visitors never send
  a conversation id. Every visitor call and socket also checks that the `Origin` is in the inbox's
  allowlist.
- The widget key only identifies an inbox. Agents are not even shown it.
- Rate limits are kept in Redis, so all instances share them:
  - login: per IP;
  - lockout: per email+IP, plus a wider per-email cap;
  - new chats: per IP;
  - messages: per visitor;
  - WebSocket frames: per socket, with typing events limited to one every 2 s.
- All SQL goes through SQLAlchemy with bound parameters. The UI only ever shows text, never HTML. The
  dashboard is served with a strict Content-Security-Policy.

## Trade-offs

- The dashboard keeps one staff WebSocket for the whole app, and screens subscribe to its events.
  On every (re)connect the server sends `ready`, and the open screens re-fetch, so events missed while
  offline are recovered. The chat list reloads at most once every 2 s under load.
- Access answers for live events are cached for up to 5 s per instance. A change made through the API
  clears every instance's cache at once via pub/sub, so the 5 s is only a safety net.
