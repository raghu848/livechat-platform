# Live Chat Support Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A self-hosted live chat platform (widget, admin dashboard, agent dashboard, one FastAPI backend) that starts with `docker compose up` and meets the Dignisys load and security tests.

**Architecture:** Two stateless FastAPI instances behind Nginx. Postgres is the source of truth; every message is committed (with a per-conversation `seq`) before it is acked and then published on Redis pub/sub, which carries it to sockets on the other instance. Reconnect replays from Postgres by `seq`. Round-robin assignment is one atomic Redis Lua script; Redis state is rebuilt from Postgres at startup. Transcript email runs on an Arq worker.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2 (async, asyncpg), Alembic, PostgreSQL 16, Redis 7, Arq, argon2-cffi, PyJWT, pytest + pytest-asyncio + httpx, Locust, React + Vite (dashboard), vanilla TypeScript + esbuild (widget), Nginx, Mailpit, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-18-live-chat-platform-design.md` (brief: `docs/brief.pdf`)

## Global Constraints

- Python 3.11+, FastAPI, Pydantic, async throughout; native WebSockets (no Socket.IO).
- PostgreSQL + Alembic migrations; SQLAlchemy 2.x; no raw SQL built from user input.
- Redis for cross-instance fan-out, presence, assignment state, rate limits.
- Background job: Arq. Passwords: argon2. Auth: JWT for staff; signed session token for visitors.
- Widget: single `widget.js`, no React on host site. Dashboard: React, one app, views by role.
- `docker compose up` starts: 2 backend instances, Nginx, Postgres, Redis, worker, dashboard, widget host, Mailpit, demo site. No manual steps.
- All secrets from env; commit `.env.example`, never `.env`. UUIDs for anything visitor-exposed.
- Targets: 1,000 visitor WS (10 min), 50 staff WS, 200 msg/s, 20 new chats/s all assigned, REST p95 < 300 ms, delivery p95 < 500 ms, errors < 0.5%, zero lost/duplicated messages, round robin 1,000 chats / 10 agents = 100 +/- 2.
- Seeded admin credentials documented in README. Commit after every task.
- Environment: Docker and Python 3.11+ must be installed before Task 1 (verify `docker compose version`, `python --version`). Tests run against compose Postgres/Redis (`docker compose up -d postgres redis`).

## Review Focus

1. Visitor reconnects after the server restarted mid-send and resends the same `client_msg_id`: one stored message, same `seq` returned.
2. Two conversations assigned at the same instant on two instances, plus an agent going offline during assignment: distinct agents, offline agent never picked.
3. Agent demoted/deactivated or inbox access revoked while a WebSocket is open: further events stop and joins are refused.
4. Message body of max length + 1, empty/whitespace body, and `<script>`/HTML in message and form answers: rejected or stored verbatim and rendered as text.
5. Resolve fired twice (double click / retry): exactly one transcript email, one `resolved` event.

---

## File Structure

```
backend/
  pyproject.toml, Dockerfile, alembic.ini
  alembic/versions/0001_initial.py
  app/main.py                 app factory, lifespan (rebuild Redis state), routers
  app/config.py               Settings (env)
  app/db.py                   async engine, session dependency
  app/redis.py                redis client, lua loader
  app/models.py               all ORM models
  app/schemas.py              Pydantic request/response models
  app/security.py             hash/verify, JWT, visitor token
  app/ratelimit.py            Redis fixed-window limiter + login lockout
  app/deps.py                 current_staff, require_admin, inbox access checks
  app/seed.py                 seed admin
  app/routers/{auth,agents,inboxes,widget,conversations}.py
  app/services/{assignment,messaging,conversations,forms}.py
  app/services/assign.lua
  app/realtime/{hub,staff_ws,visitor_ws}.py
  app/worker.py               Arq settings + send_transcript
  tests/                      conftest + one file per area
dashboard/                    React + Vite
widget/                       TypeScript -> dist/widget.js
demo/index.html
nginx/nginx.conf
loadtest/locustfile.py, loadtest/RESULTS.md
docker-compose.yml, .env.example, README.md
docs/ARCHITECTURE.md, docs/SCHEMA.md, docs/WS_EVENTS.md, docs/KNOWN_GAPS.md
```

---

### Task 1: Backend scaffold, config, test harness

**Files:**
- Create: `backend/pyproject.toml`, `backend/app/{main,config,db,redis}.py`, `backend/tests/conftest.py`, `backend/tests/test_health.py`, `docker-compose.yml` (postgres, redis only for now), `.env.example`, `.gitignore`

**Interfaces:**
- Produces: `Settings` (fields: `database_url`, `redis_url`, `jwt_secret`, `visitor_token_secret`, `admin_email`, `admin_password`, `max_open_chats_default: int = 5`, `max_message_len: int = 2000`); `get_session() -> AsyncIterator[AsyncSession]`; `get_redis() -> Redis`; `create_app() -> FastAPI`; pytest fixtures `client` (httpx AsyncClient on the app), `db` (session), `redis` (flushed per test).

- [ ] **Step 1: Write failing test** `test_health_returns_ok`: `GET /health` -> 200, `{"status":"ok"}`; and `test_health_reports_dependencies` asserts `postgres` and `redis` are `"up"`.
- [ ] **Step 2: Run** `docker compose up -d postgres redis; cd backend; pytest tests/test_health.py -v`. Expected: FAIL (no app).
- [ ] **Step 3: Implement** settings via `pydantic-settings`, async engine, redis client, `create_app()` with `/health`. conftest creates schema once and truncates tables per test.
- [ ] **Step 4: Run** same pytest. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "scaffold backend, config and test harness"`.

### Task 2: Data model, Alembic migration, admin seed

**Files:**
- Create: `backend/app/models.py`, `backend/alembic/versions/0001_initial.py`, `backend/app/seed.py`, `backend/tests/test_models.py`

**Interfaces:**
- Produces ORM models (all PKs UUID): `User(id,email unique,password_hash,name,role['admin'|'agent'],is_active,all_inboxes,status['online'|'busy'|'offline'],max_open_chats)`, `Inbox(id,name,website_url,allowed_origins ARRAY text,greeting,theme_color,auto_assign,is_enabled,widget_key unique,prechat_enabled)`, `InboxAgent(inbox_id,user_id)`, `FormField(id,inbox_id,position,label,type['text'|'email'|'phone'|'dropdown'|'textarea'],required,options JSONB)`, `Visitor(id,inbox_id,created_at)`, `Conversation(id,inbox_id,visitor_id,status['open'|'pending'|'resolved'],assignee_id nullable,form_answers JSONB,visitor_email nullable,last_seq int,resolve_count int,created_at)`, `Message(id,conversation_id,seq,client_msg_id,sender_type['visitor'|'staff'],sender_id,body,created_at)` with `UNIQUE(conversation_id,seq)` and `UNIQUE(conversation_id,client_msg_id)`, `ConversationEvent(id,conversation_id,type,actor_id,data JSONB,created_at)`, `StaffRead(conversation_id,user_id,last_read_seq)`. Indexes: `(inbox_id,status,assignee_id)`, `(conversation_id,seq)`. `seed_admin(session, settings)` is idempotent.

- [ ] **Step 1: Write failing tests**: `test_seed_admin_creates_one_admin_and_is_idempotent` (call twice, exactly one user, role admin, hash != plaintext); `test_duplicate_client_msg_id_rejected` (IntegrityError on second insert with same conversation+client_msg_id); `test_migration_matches_models` (run `alembic upgrade head` on empty DB then assert all table names exist).
- [ ] **Step 2: Run** `pytest tests/test_models.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** models, hand-reviewed Alembic migration, `seed_admin` (argon2 via Task 3's `hash_password`; stub import ordering: implement `security.hash_password` here first).
- [ ] **Step 4: Run** same. Expected: PASS.
- [ ] **Step 5: Commit** `"add schema, migration and admin seed"`.

### Task 3: Staff auth with rate limit and lockout

**Files:**
- Create: `backend/app/security.py`, `backend/app/ratelimit.py`, `backend/app/routers/auth.py`, `backend/app/deps.py` (staff parts), `backend/tests/test_auth.py`

**Interfaces:**
- Produces: `hash_password(str)->str`, `verify_password(str,str)->bool`, `create_access_token(user_id: UUID, role: str)->str`, `decode_access_token(str)->dict`; `ratelimit.hit(redis, key: str, limit: int, window_s: int)->bool` (True if allowed); `POST /auth/login {email,password}->{access_token,user}`; `GET /auth/me`; deps `current_staff(...) -> User` (re-reads user from DB: inactive users get 401), `require_admin -> User` (403 otherwise).

- [ ] **Step 1: Write failing tests**: `test_login_success_returns_jwt`; `test_wrong_password_401_generic_message`; `test_lockout_after_5_failures_returns_429` (6th attempt even with the right password -> 429); `test_deactivated_user_token_rejected_401`; `test_agent_calling_admin_endpoint_403` (uses `GET /agents`); `test_tampered_role_claim_rejected` (token re-signed with wrong secret -> 401; token role claim "admin" for an agent user is ignored because role is read from DB).
- [ ] **Step 2: Run** `pytest tests/test_auth.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** argon2, PyJWT (HS256, 8 h expiry), Redis keys `login:fail:{email}` and `login:ip:{ip}` (5 failures -> 15 min lock; 20 req/min per IP).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"staff auth, rate limiting, lockout"`.

### Task 4: Agents CRUD and inbox access

**Files:**
- Create: `backend/app/routers/agents.py`, `backend/tests/test_agents.py`, `backend/tests/test_inbox_access.py`; Modify: `backend/app/deps.py`, `backend/app/schemas.py`

**Interfaces:**
- Produces: admin-only `POST/GET/PATCH/DELETE /agents`, body `{email,name,password,role?, inbox_ids: [UUID], all_inboxes: bool, max_open_chats}`; `PATCH /agents/me/status {status}` (any staff); `async def accessible_inbox_ids(session, user) -> set[UUID] | ALL` and `async def can_access_inbox(session, user, inbox_id) -> bool` (admins: always True; agents: `all_inboxes` or row in `InboxAgent`); dep `require_inbox_access(inbox_id)`.

- [ ] **Step 1: Write failing tests**: `test_admin_creates_edits_deactivates_deletes_agent`; `test_agent_cannot_create_agent_403`; `test_agent_sets_own_status_online_busy_offline`; `test_invalid_status_422`; `test_can_access_inbox_specific_vs_all` (agent A on inbox 1 only: True for 1, False for 2; all_inboxes agent: True for both; admin: True).
- [ ] **Step 2: Run** `pytest tests/test_agents.py tests/test_inbox_access.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Status change writes to Redis presence (`presence:{user_id}`) and triggers `assignment.drain_queue` once Task 8 exists (leave a call-site hook `on_agent_available(user_id)` as a no-op imported from `services.assignment`).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"agents CRUD, status, inbox access checks"`.

### Task 5: Inboxes and pre-chat form builder

**Files:**
- Create: `backend/app/routers/inboxes.py`, `backend/app/services/forms.py`, `backend/tests/test_inboxes.py`, `backend/tests/test_forms.py`

**Interfaces:**
- Produces: admin-only `POST/GET/PATCH /inboxes`, `POST /inboxes/{id}/enable|disable`, `PUT /inboxes/{id}/form {prechat_enabled, fields:[{label,type,required,options}]}` (full ordered replacement, positions assigned by list order), `GET /inboxes/{id}/snippet -> {snippet}`; agents may `GET /inboxes` filtered to their accessible inboxes. `widget_key` generated with `secrets.token_urlsafe(16)`, never editable. `validate_form_answers(fields: list[FormField], answers: dict) -> dict` raises `FormValidationError(errors: dict[field_id, str])` (required missing, email format, phone format, dropdown value not in options, text > 500 chars, unknown keys rejected).

- [ ] **Step 1: Write failing tests**: `test_create_inbox_generates_unique_widget_key`; `test_snippet_contains_key_and_api_url`; `test_agent_lists_only_accessible_inboxes`; `test_agent_cannot_edit_inbox_403`; `test_form_reorder_persists_order`; `test_validate_missing_required_field_names_the_field`; `test_validate_dropdown_rejects_unlisted_option`; `test_validate_email_and_phone_formats`; `test_validate_rejects_unknown_field_ids`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Allowed origins normalised to `scheme://host[:port]`, rejecting wildcards and paths.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"inboxes and pre-chat form builder"`.

### Task 6: Widget API: config, origin check, visitor session

**Files:**
- Create: `backend/app/routers/widget.py`, `backend/tests/test_widget_security.py`; Modify: `backend/app/security.py`, `backend/app/deps.py`

**Interfaces:**
- Consumes: `validate_form_answers`, `ratelimit.hit`.
- Produces: `GET /widget/config?key=` -> `{name,greeting,theme_color,prechat_enabled,fields[]}`; `POST /widget/sessions {key, answers}` -> `{token, conversation_id, visitor_id}` (creates Visitor + Conversation, then calls `assignment.assign_new(conversation)` once Task 8 exists); `create_visitor_token(visitor_id, conversation_id, inbox_id)->str` (HS256 with separate secret, 24 h) and dep `current_visitor(...) -> VisitorClaims`; `enforce_origin(request_or_ws, inbox) -> None` raising 403 when `Origin` header is missing or not in `allowed_origins` (checked on config, session creation and WS connect, independent of CORS). Rate limits: session creation 10/min per IP.

- [ ] **Step 1: Write failing tests**: `test_config_from_allowed_origin_ok`; `test_config_from_other_origin_403`; `test_missing_origin_header_403`; `test_disabled_inbox_cannot_open_session_403`; `test_unknown_key_404_same_shape_as_disabled`; `test_session_missing_required_field_422_names_field`; `test_widget_key_cannot_call_staff_endpoint_401`; `test_visitor_token_for_conv_A_cannot_read_conv_B` (via `GET /widget/conversations/{id}/messages`, 403/404); `test_forged_visitor_token_401`; `test_session_creation_rate_limited_429`.
- [ ] **Step 2: Run** `pytest tests/test_widget_security.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The visitor endpoints never take a conversation ID from the client without comparing it to the token claim.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"widget session, origin allowlist, visitor tokens"`.

### Task 7: Message persistence service

**Files:**
- Create: `backend/app/services/messaging.py`, `backend/tests/test_messaging.py`; Modify: `backend/app/schemas.py`

**Interfaces:**
- Produces: `async def send_message(session, conversation_id: UUID, sender_type: str, sender_id: UUID|None, client_msg_id: UUID, body: str) -> tuple[Message, bool]` (bool = newly created). Allocates `seq` with `UPDATE conversations SET last_seq = last_seq + 1 ... RETURNING last_seq` in the same transaction; on unique violation on `(conversation_id, client_msg_id)` returns the existing message with `created=False`. Body is stripped, 1..`max_message_len` chars else `ValidationError`. `async def messages_after(session, conversation_id, after_seq: int, limit=200) -> list[Message]` ordered by seq. Per-visitor message rate limit 20 per 10 s (`ratelimit.hit`) applied by callers.

- [ ] **Step 1: Write failing tests**: `test_seq_is_gapless_and_ordered_under_50_concurrent_sends` (asyncio.gather, seqs == 1..50); `test_resend_same_client_msg_id_returns_same_message_not_duplicate`; `test_body_over_max_rejected`; `test_whitespace_only_rejected`; `test_html_body_stored_verbatim`; `test_messages_after_returns_only_newer_in_order`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"message persistence with seq and idempotency"`.

### Task 8: Round-robin assignment

**Files:**
- Create: `backend/app/services/assignment.py`, `backend/app/services/assign.lua`, `backend/tests/test_assignment.py`; Modify: `backend/app/main.py` (lifespan rebuild), `backend/app/routers/{widget,agents}.py` (call sites)

**Interfaces:**
- Produces: `async def rebuild_state(session, redis)` (Redis keys: `inbox:{id}:rr` pointer, `inbox:{id}:agents` sorted list, `agent:{id}:open` count, `presence:{id}`); `async def assign_new(session, redis, conversation) -> UUID | None`; `async def drain_queue(session, redis, inbox_id) -> int` (assigns oldest unassigned conversations while an eligible agent exists); `async def release(session, redis, conversation)` (decrement open count on resolve/transfer-away, then drain). Lua script `assign.lua(inbox_key..., max_open)` atomically: walk from the pointer, skip agents that are not online, have no inbox access, or are at `max_open_chats`; pick first eligible, advance pointer past it, `INCR` its open count, return id or nil. Postgres `assignee_id` is written after the script returns; `rebuild_state` repairs Redis from Postgres on lifespan start and whenever the script finds its keys missing (Redis restart recovery).

- [ ] **Step 1: Write failing tests**: `test_30_chats_3_online_agents_get_10_each`; `test_1000_chats_10_agents_each_100_plus_minus_2`; `test_offline_and_busy_agents_skipped`; `test_agent_without_inbox_access_never_assigned`; `test_agent_at_max_open_chats_skipped`; `test_no_eligible_agent_leaves_conversation_unassigned_then_assigned_when_agent_comes_online`; `test_concurrent_assignment_from_two_processes_no_duplicates_no_skips` (two separate Redis connections / `asyncio.gather` of 100 calls each; assigned counts differ by <= 1); `test_assignment_state_recovers_after_redis_flush`; `test_auto_assign_off_leaves_unassigned`.
- [ ] **Step 2: Run** `pytest tests/test_assignment.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the Lua script and service; load with `SCRIPT LOAD`/`redis.register_script`, reloading on `NOSCRIPT`.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"atomic round-robin assignment with queue"`.

### Task 9: Real-time hub and WebSockets

**Files:**
- Create: `backend/app/realtime/{hub,staff_ws,visitor_ws}.py`, `backend/tests/test_realtime.py`; Modify: `backend/app/main.py`

**Interfaces:**
- Consumes: `send_message`, `messages_after`, `enforce_origin`, `can_access_inbox`, `current_visitor` token decoding.
- Produces: `Hub` with `publish(channel: str, event: dict)` and per-process subscription manager (one Redis pubsub connection per instance; resubscribes automatically after Redis reconnect). Channels: `conv:{id}`, `staff:{user_id}`, `inbox:{id}:staff`. Endpoints `WS /ws/visitor?token=` (origin enforced; joins only the token's conversation) and `WS /ws/staff?token=` (JWT; auto-subscribed to `staff:{user_id}`; may `join` a conversation only after `can_access_inbox`; admins any; subscribes to `inbox:{id}:staff` for accessible inboxes only). Events as documented in `docs/WS_EVENTS.md`: client->server `message.send {client_msg_id, body}`, `typing {on}`, `join {conversation_id, last_seq}`, `read {seq}`; server->client `message.new`, `message.ack {client_msg_id, seq}`, `typing`, `conversation.updated`, `conversation.assigned`, `event.new` (staff only), `error {code}`. On connect/`join` the server replays `messages_after(last_seq)` before live events. Staff event delivery rechecks inbox access on each publish to a user whose access may have changed (cache invalidated by `access:changed` pubsub message).

- [ ] **Step 1: Write failing tests** (using Starlette `TestClient` websockets, two app instances sharing one Redis to simulate cross-instance): `test_visitor_message_reaches_agent_on_other_instance`; `test_agent_reply_reaches_visitor_on_other_instance`; `test_message_acked_only_after_commit` (ack seq present in DB); `test_agent_cannot_join_conversation_in_inaccessible_inbox` (error event, no later events delivered); `test_visitor_cannot_join_other_conversation_by_id`; `test_ws_wrong_origin_rejected`; `test_ws_without_token_rejected`; `test_reconnect_replays_missed_messages_no_dupes` (disconnect, send 3 from agent, reconnect with last_seq -> exactly 3, ordered); `test_resent_client_msg_id_acked_with_same_seq_and_not_rebroadcast`; `test_typing_event_not_persisted`; `test_revoked_access_stops_live_events`; `test_message_rate_limit_emits_error`.
- [ ] **Step 2: Run** `pytest tests/test_realtime.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Fan-out is publish-after-commit; never publish inside the DB transaction.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"websocket hub with redis pubsub, replay and authz"`.

### Task 10: Conversation REST, status, transfer, events

**Files:**
- Create: `backend/app/routers/conversations.py`, `backend/app/services/conversations.py`, `backend/tests/test_conversations.py`, `backend/tests/test_transfer.py`

**Interfaces:**
- Produces: `GET /conversations?scope=mine|unassigned|all&inbox_id=&status=&cursor=` (always filtered to accessible inboxes), `GET /conversations/{id}` (detail with form answers, visitor info, events), `GET /conversations/{id}/messages?after_seq=`, `POST /conversations/{id}/messages` (staff reply; emits `replier_changed` event only when the replying staff differs from the previous staff sender), `POST /conversations/{id}/assign {user_id}`, `POST /conversations/{id}/transfer {to_user_id, note?}`, `POST /conversations/{id}/resolve`, `POST /conversations/{id}/reopen`. `record_event(session, conversation_id, type, actor_id, data)` -> one row per change; events never exposed by visitor endpoints. Transfer: target must be active and pass `can_access_inbox` else 400/403; releases the old assignee's open count, charges the new one (admin targets allowed), publishes `conversation.updated` to both staff channels.

- [ ] **Step 1: Write failing tests**: `test_agent_lists_only_conversations_in_accessible_inboxes`; `test_agent_opening_conversation_in_inbox_B_403`; `test_scope_mine_unassigned_all`; `test_admin_replies_in_agent_assigned_chat_saved_and_published`; `test_transfer_to_agent_with_access_records_event_and_notifies_both`; `test_transfer_to_admin_allowed`; `test_transfer_to_agent_without_inbox_access_rejected`; `test_transfer_to_inactive_agent_rejected`; `test_resolve_then_reopen_records_one_event_each`; `test_resolve_twice_records_single_event`; `test_replier_changed_event_once_not_per_message`; `test_events_absent_from_visitor_history`; `test_form_answers_with_script_tag_returned_as_plain_json_string`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement**, all status transitions in one service function guarded by `SELECT ... FOR UPDATE` on the conversation row.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"conversation API, transfer, staff events"`.

### Task 11: Transcript email worker

**Files:**
- Create: `backend/app/worker.py`, `backend/tests/test_transcript.py`; Modify: `backend/app/services/conversations.py`, `backend/app/config.py` (SMTP settings)

**Interfaces:**
- Produces: `async def send_transcript(ctx, conversation_id: str, resolve_count: int)`; Arq `WorkerSettings` with `max_tries=5`, exponential `defer` on failure. Resolve enqueues with `_job_id=f"transcript:{conversation_id}:{resolve_count}"` (Arq refuses duplicates); the job also sets Redis key `transcript:sent:{conversation_id}:{resolve_count}` with `SET NX` after a successful send so a retry after a successful send does nothing. Emails only if `visitor_email` is set (taken from the first `email`-type form field). Transcript contains messages only, never staff events or internal notes.

- [ ] **Step 1: Write failing tests** (SMTP function injected/mocked): `test_resolve_with_email_enqueues_one_job`; `test_resolve_twice_sends_one_email`; `test_no_email_field_no_job`; `test_job_retries_on_smtp_failure_then_succeeds_once`; `test_transcript_excludes_internal_notes_and_events`; `test_transcript_html_escapes_message_content`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** with `aiosmtplib` to Mailpit.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `"transcript email background job"`.

### Task 12: Widget bundle and demo site

**Files:**
- Create: `widget/package.json`, `widget/src/{index,api,ui,socket}.ts`, `widget/build.mjs`, `widget/test/render.test.ts`, `demo/index.html`

**Interfaces:**
- Produces `dist/widget.js` (esbuild IIFE, no dependencies). Reads `data-widget-key` and `data-api-url` from its own `<script>`; fetches `/widget/config`, renders launcher + Shadow DOM panel + pre-chat form built from the server fields; stores `{token, conversation_id, last_seq}` in `localStorage` keyed by widget key; opens `WS /ws/visitor`, resends unacked messages with the same `client_msg_id` after reconnect (exponential backoff + jitter), de-duplicates by `seq`. All server text inserted with `textContent` only. Shows "chat unavailable" if config/session returns 403/404.

- [ ] **Step 1: Write failing tests** (vitest + jsdom): `renders_fields_from_config_in_order`; `skips_form_when_prechat_disabled`; `message_with_script_tag_rendered_as_text` (no `<script>` element in the shadow root); `dedupes_messages_by_seq`; `resends_unacked_message_with_same_client_msg_id_after_reconnect`.
- [ ] **Step 2: Run** `cd widget && npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** and build; demo page contains only the snippet in `<head>` pointing at the Compose hostnames.
- [ ] **Step 4: Run** `npm test && npm run build`. Expected: PASS; `dist/widget.js` exists.
- [ ] **Step 5: Commit** `"embeddable widget and demo page"`.

### Task 13: Dashboard (admin and agent views)

**Files:**
- Create: `dashboard/` Vite React app: `src/{api.ts,ws.ts,App.tsx}`, `src/pages/{Login,Inboxes,InboxEdit,Agents,Conversations,ConversationView}.tsx`, `src/test/*.test.tsx`

**Interfaces:**
- Consumes the REST/WS contracts from Tasks 3-10. Role decides visible routes, but every action relies on backend 403s. Provides: login; admin: inbox CRUD + enable/disable, form builder (add/remove/reorder/edit), snippet copy, agent CRUD with inbox picker/all-inboxes; agent and admin: status selector, conversation list with filters (mine/unassigned/all, inbox, status) and unread counts, conversation view (timeline with events styled apart, form answers, visitor info, reply box with typing indicator, assign/transfer with note, resolve/reopen). Staff WS reconnects with `last_seq` per open conversation. All content rendered through React text nodes (no `dangerouslySetInnerHTML`).

- [ ] **Step 1: Write failing tests** (vitest + testing-library): `renders_script_tag_message_as_text`; `agent_does_not_see_admin_nav`; `transfer_dialog_lists_only_eligible_staff`; `unread_badge_increments_on_message_new_and_clears_on_open`.
- [ ] **Step 2: Run** `cd dashboard && npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** pages.
- [ ] **Step 4: Run** `npm test && npm run build`. Expected: PASS.
- [ ] **Step 5: Commit** `"dashboard for admins and agents"`.

### Task 14: Docker Compose, Nginx, one-command startup

**Files:**
- Create: `backend/Dockerfile`, `dashboard/Dockerfile`, `widget/Dockerfile`, `nginx/nginx.conf`; Modify: `docker-compose.yml`, `.env.example`; Test: `scripts/smoke.py`

**Interfaces:**
- Services: `postgres`, `redis` (appendonly yes, restart: always), `migrate` (one-shot `alembic upgrade head` + seed, backends depend on completion), `backend1`, `backend2`, `worker`, `nginx` (round-robin upstream, WebSocket upgrade, long `proxy_read_timeout`, `worker_connections 4096`), `dashboard`, `widget` (serves `widget.js`), `mailpit`, `demo`. Backends retry Redis/Postgres connections and resubscribe pubsub so a Redis restart needs no manual steps. Postgres pool size and uvicorn workers tuned for 1,000 sockets per instance (documented).

- [ ] **Step 1: Write the smoke script** `scripts/smoke.py`: logs in as seeded admin, creates inbox with allowed origin = demo origin, fetches widget config with that Origin (200) and with another Origin (403), opens a visitor session, connects a staff WS and a visitor WS, and asserts a message round-trips in both directions.
- [ ] **Step 2: Run** `docker compose up -d --build; python scripts/smoke.py`. Expected: initially FAIL.
- [ ] **Step 3: Implement** Dockerfiles, Nginx and Compose; fix until the smoke test passes from a fresh `docker compose down -v && docker compose up -d --build` with no other commands.
- [ ] **Step 4: Run** the smoke script plus the whole pytest suite. Expected: PASS.
- [ ] **Step 5: Commit** `"docker compose stack with nginx and two backends"`.

### Task 15: Load test and resilience

**Files:**
- Create: `loadtest/locustfile.py`, `loadtest/RESULTS.md`, `loadtest/chaos.ps1`

**Interfaces:**
- Locust users: `Visitor` (WebSocket via `websocket-client` or `locust-plugins`; creates session, sends messages, records delivery latency by echo of `client_msg_id` on an agent socket), `StaffAgent` (50 connections, replies, resolves), `NewChatRate` shape of 20 conv/s. A verifier step after each run compares sent client_msg_ids to rows in Postgres (zero lost, zero duplicates) and round-robin counts per agent. `chaos.ps1` stops `backend1` mid-run, then restarts Redis, and logs recovery.

- [ ] **Step 1: Write** the locustfile and the verifier (`loadtest/verify.py` querying Postgres).
- [ ] **Step 2: Run** `locust -f loadtest/locustfile.py --headless -u 1000 -r 50 -t 10m --host http://localhost` and verifier. Expected: record numbers; likely first failures at connection limits or pool exhaustion.
- [ ] **Step 3: Fix** bottlenecks found (pool size, pubsub fan-out batching, indexes, Nginx limits), re-run, repeat until targets are met or the gap is documented.
- [ ] **Step 4: Run** `chaos.ps1` during a run. Expected: no lost messages, clients reconnect, Redis recovers.
- [ ] **Step 5: Commit** results with a short "what broke first, what changed" note: `"load test, results and tuning"`.

### Task 16: Documentation and final checklist

**Files:**
- Create: `README.md`, `docs/ARCHITECTURE.md`, `docs/SCHEMA.md`, `docs/WS_EVENTS.md`, `docs/KNOWN_GAPS.md`

**Interfaces:**
- README: prerequisites, `docker compose up`, URLs and ports, seeded admin credentials, env var table, run tests, run load test, assumptions made. ARCHITECTURE (1-3 pages): component diagram, data flow, how a visitor message reaches an agent on the other backend, assignment and reconnect design. SCHEMA: ER diagram/listing. WS_EVENTS: every event with payload. KNOWN_GAPS: honest list, including anything unmet from the load targets and that the demo video must be recorded by the candidate.

- [ ] **Step 1: Walk the brief's "What we will test" table** against a fresh `docker compose down -v && up`, and tick each row manually (origin, disabled inbox, form reflecting live, inbox access, round robin 30 chats, no agent online, transfer, bad transfer, cross-instance, reconnect, XSS, rate limit, transcript email in Mailpit).
- [ ] **Step 2: Write** the five docs from what is actually built.
- [ ] **Step 3: Run** `git status` (no `.env`), `pytest` full suite. Expected: clean, PASS.
- [ ] **Step 4: Commit** `"documentation and known gaps"`.
- [ ] **Step 5: Push** to GitHub and email the link to `hr@dignisys.com` (done by the candidate), after recording the demo video.
