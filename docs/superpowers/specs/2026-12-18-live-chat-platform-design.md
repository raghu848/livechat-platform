# Live Chat Support Platform: Design

Take-home assignment for Dignisys (Full Stack Developer, Python). Due 21 Dec 2026.
Source brief: `Take-Home Assignment Live Chat Support Platform.pdf`.

## Intent

Build a self-hosted live chat platform (widget, admin dashboard, agent dashboard, one backend)
that survives load, performance and security tests. The submission is a hiring screen: the code
must be explainable and changeable line by line on a 60-minute review call. Correctness under
load and security outrank visual polish. A submission that does not start with
`docker compose up` is not scored.

## Goals

- Every functional requirement in the brief works end to end.
- 2 backend instances behind Nginx; cross-instance delivery; survives killing one instance and
  restarting Redis without manual steps.
- Round robin is exact (1,000 chats / 10 agents = 100 +/- 2) and never double-assigns under
  concurrency across instances.
- No lost or duplicated messages, including across reconnects.
- All listed security requirements enforced on the server.
- Deliverables: README, architecture doc, schema + Alembic migrations, WS events list, pytest
  suite, Locust script + results, known-gaps list. (Demo video is recorded by the candidate.)

## Non-goals

- Visual polish. A plain working UI is the target.
- Optional extras (AI bot, canned replies, attachments, reports). Only if time remains.
- Multi-tenant SaaS concerns, billing, i18n.

## Anti-goals

- Hiding gaps. The Known Gaps list must be honest.
- Copying Chatwoot or other open-source chat code.
- Any permission enforced only in the UI.
- Unverified performance claims: load-test numbers in the README must be measured.

## Constraints

- Stack is fixed by the brief: Python 3.11+, FastAPI, Pydantic, async SQLAlchemy 2.x, Alembic,
  PostgreSQL, Redis, Arq worker, React dashboard, widget bundled to one `widget.js` with no
  React dependency, Docker Compose, pytest. No deviations, so none to justify.
- Target hardware for their test: 8 vCPU / 16 GB, one machine.
- Time: about 3 days.
- Dev machine currently lacks Docker and Python; candidate is installing them. Nothing runs until then.

## Approaches considered

1. **Redis pub/sub fan-out + Postgres as source of truth + Lua-script assignment (chosen).**
   Each backend instance subscribes to Redis channels for the rooms its sockets joined. Messages
   are committed to Postgres first, then published. Assignment is one atomic Redis Lua script.
   Trade-off: Redis pub/sub is fire-and-forget, so reconnect catch-up must come from Postgres by
   sequence number. That is simple and testable.
2. **Redis Streams for delivery.** Gives replay for free but adds consumer-group complexity and
   is harder to explain in a review. Rejected as unnecessary given Postgres replay.
3. **Socket.IO with its Redis adapter.** Less code for rooms, but hides the cross-instance
   mechanism the reviewers want explained, and adds a protocol layer for the widget bundle.
   Rejected in favour of native WebSockets.

For assignment, alternatives were a Postgres row lock (`SELECT ... FOR UPDATE` on an inbox
pointer) or a Lua script. Lua chosen: one round trip, atomic eligibility check + pointer
advance, no lock contention at 20 new chats/s. Postgres remains the durable record of assignment.

## Design

### Components
Nginx (LB, WS upgrade, ip_hash not required) -> 2x FastAPI backend -> PostgreSQL + Redis.
Arq worker (transcript email) -> Mailpit. Dashboard (React + Vite, served statically).
Widget host (serves `widget.js`). Demo website (static page with the snippet).

### Messages
- Client sends message with a client-generated UUID. Server inserts into Postgres in a
  transaction, assigning a per-conversation `seq` (counter row incremented in the same
  transaction), then acks, then publishes to Redis channel `conv:{id}`.
- Unique constraint on (conversation_id, client_msg_id) makes retries idempotent: no duplicates.
- Reconnect: client sends `last_seq`; server replays `seq > last_seq` from Postgres, then
  resumes live. Pub/sub gaps are therefore recoverable.
- Typing indicators and presence are ephemeral (Redis only, not persisted). Unread counts are
  derived from per-staff `last_read_seq`.

### Assignment
- Per inbox Redis structures: ordered list of eligible-capable agents and a round-robin pointer.
  The Lua script walks from the pointer, skips agents who are offline, lack inbox access, or
  are at max open chats, picks the first eligible, advances the pointer, increments the agent's
  open count, returns the agent id (or none -> conversation stays queued).
- Queued conversations are assigned when an agent goes online or a chat closes (same script).
- Redis state is rebuildable from Postgres on startup, so a Redis restart recovers without manual steps.

### Security
- Staff: bcrypt/argon2 password hashes, JWT; Redis-based login rate limit and lockout.
- Widget: public key identifies inbox only. Server checks `Origin` against the inbox allowlist
  on session creation and WS connect (not just CORS). Visitor gets a signed session token bound
  to one conversation; all visitor endpoints derive the conversation from the token, never from
  a client-supplied ID. UUIDs for all visitor-exposed IDs.
- Every REST route uses role + inbox-access dependencies. Every WS room join is authorised
  server-side. Pydantic models on all inputs including max message length. All output rendered as text
  (no `innerHTML`). SQLAlchemy only, no raw SQL from input. Secrets from env; `.env.example` committed.
- Redis rate limits: login, widget session creation, messages per visitor.

### Transcript job
On resolve, enqueue an Arq job keyed by conversation id + resolve event id (idempotent, so it
never sends twice); retries with backoff; sends to Mailpit if the form collected an email.

### Staff timeline
Separate `conversation_events` rows (assigned, transferred, resolved, reopened, replier-changed),
one per change, staff-only; never returned to visitor endpoints.

### Data model (outline)
users, inboxes, inbox_agents (+ all_inboxes flag on user), form_fields (per inbox, ordered),
conversations (status, assignee, visitor_id, form_answers JSONB, seq counter), messages,
conversation_events, visitors. Indexes on (inbox_id, status, assignee), (conversation_id, seq).

### Testing and load
pytest: auth, inbox access, visitor isolation, round robin (incl. concurrency), transfer,
origin check, validation, rate limit. Locust: 1,000 visitor WS, 50 staff, 200 msg/s,
20 new chats/s, with a note on what broke first and what changed.

## Build order
Backend core and schema, then auth/inboxes/widget session, then assignment and transfer,
real-time messaging and reconnect, then dashboards and widget, then Compose/Nginx, then tests,
load test, docs.

## Left to the builder
Exact module layout, widget bundler (esbuild/Vite), Alembic migration granularity, Nginx tuning,
Redis pointer data structure details, and Locust scenario shape.
