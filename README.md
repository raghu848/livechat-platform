# Live Chat Support Platform

A self-hosted live chat platform with three parts on one backend:
- a JavaScript widget for any website;
- an admin dashboard;
- an agent dashboard.

The stack is Python 3.12, FastAPI (async throughout), PostgreSQL with SQLAlchemy 2 and Alembic, Redis
(pub/sub, rate limits, presence and the job queue), and an Arq worker. The dashboard is React
(Vite). Two backend instances run behind Nginx, all under Docker Compose.

`docker compose up` starts 10 services:
- `api-1` and `api-2` (backends);
- `lb` (Nginx load balancer, the one public address);
- `postgres`, `redis` and `worker` (Arq);
- `dashboard` (React, built in its image);
- `widget` (serves `widget.js`);
- `mailpit` (mail catcher);
- `demo` (a pretend customer site).

A one-shot `migrate` service also runs migrations and the seed.

## Start

```bash
docker compose up
```

Nothing else is needed: no `.env`, no manual steps. On first start the `migrate` service:
1. creates a random JWT secret;
2. runs the Alembic migrations;
3. seeds the accounts below and the demo inbox.

| What | URL |
|---|---|
| Dashboard (admin and agent) | http://localhost:8000 |
| Demo customer website (widget in its `<head>`) | http://localhost:8001 |
| API docs (OpenAPI) | http://localhost:8000/docs |
| Mail catcher (transcript emails) | http://localhost:8025 |

If a port is taken: `APP_PORT=9000 DEMO_PORT=9001 MAILPIT_PORT=9025 docker compose up`.

### Seeded accounts

| Role | Email | Password |
|------|-------|----------|
| Admin | admin@example.com | admin12345 |
| Agent | agent@example.com | agent12345 (has access to all inboxes) |

These are demo passwords. Set `ADMIN_PASSWORD` and `AGENT_PASSWORD` before the **first** run to
change them.

## Try it

1. Open the demo site at http://localhost:8001 and click **Chat with us**. Fill in the pre-chat form
   and say hello.
2. Log in to http://localhost:8000 as the agent in another browser or a private window. Set yourself
   **Online**: the waiting chat is assigned to you, and you can reply live.
3. As the admin you can:
   - create inboxes and copy their snippet;
   - edit the pre-chat form (add, remove and reorder fields, toggle it off), which the widget picks up
     on its next load without a rebuild;
   - add agents and choose their inboxes;
   - transfer and resolve chats.

   If the chat has an email, resolving it sends the transcript, which appears in Mailpit.
4. To put the widget on another site, paste an inbox's snippet into that site's `<head>` and add the
   site's origin (for example `https://shop.example.com`) to the inbox's **allowed origins**. The
   "Open demo page" button opens the demo site with that inbox's key, as long as you allow
   `http://localhost:8001` first.

## Tests

```bash
docker compose run --rm tests              # backend: pytest
cd dashboard && npm ci && npm test         # dashboard: Vitest + Testing Library
```

The dashboard tests also run inside its Docker build, so a failing test stops the image being built.
They check:
- a visitor's HTML-like name renders as text;
- filters reach the API;
- the list refresh is throttled;
- the timeline de-duplicates messages that arrive both live and in a re-sync;
- the form builder sends questions in the order shown.


This runs 76 pytest tests against the real PostgreSQL and Redis containers. The schema is built with
the Alembic migrations. The tests cover:
- auth, lockout and token revocation;
- inbox access over REST and live events;
- visitor isolation and origin checks;
- the pre-chat form;
- round robin, including 60 chats arriving at once on **two app instances** (exactly 20 each, none
  assigned twice);
- transfer, including two transfers racing;
- status changes and timeline events;
- unread counts and reconnect catch-up;
- cross-instance delivery both ways;
- typing-flood throttling;
- transcript emails: sent once, retried, a crashed send recovered, never sent twice when the job is
  queued twice.

## Load test

```bash
RATE_LOGIN_PER_MIN=100000 RATE_SESSIONS_PER_MIN=100000 docker compose up -d
docker compose --profile load run --rm k6
```

The script is `loadtest/k6.js` and its notes are in `loadtest/README.md`. The measured results, and
what broke first, are in [loadtest/RESULTS.md](loadtest/RESULTS.md). Summary of the final run, with
1,000 visitors and 50 agents for 10 minutes on one machine:
- about 200 messages/s;
- REST p95 27.8 ms; visitor-to-agent delivery p95 30 ms;
- 0% errors; 0 lost and 0 duplicated messages.

Round robin gave exactly 100 chats each across 10 agents. Killing a backend and restarting Redis
under load lost nothing (`loadtest/drills.sh`).

## Documentation

- [docs/architecture.md](docs/architecture.md): components, diagrams, how a message reaches an agent
  on another instance, and the correctness and security decisions.
- [docs/schema.md](docs/schema.md): ER diagram and table listing. Migrations are in
  `migrations/versions/`.
- [docs/websocket-events.md](docs/websocket-events.md): every WebSocket event and its payload. REST is
  documented at `/docs`.

## Environment variables

See `.env.example`. Everything has a default.

| Name | Default | Used for |
|------|---------|----------|
| `APP_PORT` / `DEMO_PORT` / `MAILPIT_PORT` | 8000 / 8001 / 8025 | Host ports |
| `JWT_SECRET` | random, generated on first run | Signs staff and visitor tokens (≥ 32 characters if set) |
| `POSTGRES_PASSWORD` | `chat` | Database password |
| `ADMIN_PASSWORD`, `AGENT_PASSWORD` | `admin12345`, `agent12345` | Seeded accounts (first run) |
| `PUBLIC_API_URL` | `http://localhost:${APP_PORT}` | Address put in widget snippets |
| `DEMO_ORIGIN`, `DEMO_WIDGET_KEY` | `http://localhost:${DEMO_PORT}`, `demo-site-widget-key` | The demo site's inbox |
| `RATE_LOGIN_PER_MIN` | 20 | Logins per IP per minute |
| `RATE_SESSIONS_PER_MIN` | 10 | New chats per IP per minute |
| `RATE_MESSAGES_PER_10S` | 20 | Messages per visitor per 10 s |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | Mailpit | Transcript email |

Secrets come only from the environment, or from the generated secret file in a Docker volume. `.env`
is git-ignored, and only `.env.example` is committed.

## Security, in short

- Passwords are hashed with argon2.
- Logins are rate-limited per IP. After 5 wrong passwords, that email is locked from that address for
  15 minutes; after 50 from anywhere, it is locked for everyone. Because the lock is per address, an
  attacker who only knows the admin's email can't lock the admin out from elsewhere.
- Every REST call and every live event checks the role and inbox access in the database. Agents can't
  reach admin endpoints and don't see widget keys.
- Each visitor has a signed token for one chat, and visitors never send a chat id. Every widget request
  and socket also checks the page's `Origin` against the inbox's allowlist on the server.
- Rate limits are kept in Redis and shared by all instances. They cover:
  - logins;
  - new chats;
  - messages per visitor;
  - WebSocket frames, with typing events at most one every 2 s.
- Messages and form answers are only ever rendered as text. The dashboard has a strict CSP.
- SQLAlchemy uses bound parameters everywhere. Pydantic validates every input, with a 2,000-character
  message limit and a 64 KB body limit.
- Everything exposed to visitors uses UUIDs.

## Deviations from the brief

- None in the stack. The original version of this project had a plain-JavaScript dashboard, served by
  the load balancer. It is now a React app in its own container, and `widget.js` has its own host
  container too. Both are reached through the load balancer, so everything uses one address.

## Dashboard development

```bash
docker compose up -d          # backend stack on :8000
cd dashboard && npm ci && npm run dev   # http://localhost:5173, proxies /api and /ws to :8000
```

## Known gaps

- **No HTTPS.** Terminate TLS at the load balancer for real use. The tokens are bearer tokens and must
  not travel over plain HTTP outside a test setup.
- **The `Origin` check stops other websites' pages, not scripts.** A script running outside a browser
  can fake the header. That is inherent to a public widget; rate limits bound the abuse.
- **A distributed password attack can still lock out an email.** It takes 50 failures from many
  addresses, and then the account is locked for 15 minutes.
- **No high availability for PostgreSQL or Redis.** Each is a single container. The apps tolerate a
  Redis restart, but not losing Postgres.
- **Transcript email is at-least-once in one narrow window.** If the worker dies after the SMTP server
  accepted a mail but before the "sent" commit, the retry sends it again with the same `Message-ID`.
- **Presence is partial.** Agents who close every dashboard tab are set offline after about 45–75 s.
  An agent set online only through the API, with no dashboard open, stays online until they change it.
- **Access caching on live events.** If an access change notice is lost (Redis down at that moment),
  an instance may use cached inbox access for up to 5 s. REST calls always check the database.
- **No automated browser end-to-end tests.** The dashboard has component tests (Vitest), and the
  backend has pytest and the load test. The full flow, from widget to dashboard to transcript email,
  was checked by hand in a real browser (`TESTING.md`). The widget itself has no unit tests.
- **The load test ran on one machine, which also ran the app.** The k6 container competes with the app
  for the same CPUs.
- **The demo video is not in the repository.**
