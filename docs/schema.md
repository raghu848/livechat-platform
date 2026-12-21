# Database schema

PostgreSQL 16. Migrations are in `migrations/versions/` (Alembic) and run automatically by the `migrate`
service. The models are in `app/models.py`.

```mermaid
erDiagram
    users ||--o{ inbox_agents : "may use"
    inboxes ||--o{ inbox_agents : ""
    inboxes ||--o{ conversations : has
    users |o--o{ conversations : "assigned to"
    conversations ||--o{ messages : has
    conversations ||--o{ events : "staff timeline"
    conversations ||--o{ reads : ""
    users ||--o{ reads : "read up to"
    events ||--o| transcript_jobs : "resolve makes"
    conversations ||--o{ transcript_jobs : ""
```

| Table | Columns | Keys and indexes |
|---|---|---|
| `users` | id int, email, name, role (`admin`/`agent`), password_hash (argon2), active, all_inboxes, status (`online`/`busy`/`offline`), max_open, token_version | PK id; UNIQUE email |
| `inboxes` | id int, widget_key, name, website_url, allowed_origins jsonb, greeting, theme_color, auto_assign, enabled, prechat_enabled, form jsonb (ordered fields), last_assigned (round-robin pointer) | PK id; UNIQUE widget_key |
| `inbox_agents` | inbox_id, user_id | PK (inbox_id, user_id); index user_id; cascades |
| `conversations` | **id uuid**, inbox_id, status (`open`/`pending`/`resolved`), assignee_id, last_replier, answers jsonb, visitor_page, visitor_browser, visitor_ip, last_seq, created_at | PK id; `chats_by_inbox (inbox_id, created_at)`; `chats_by_assignee (assignee_id, status)`; partial `chats_waiting (created_at) WHERE assignee_id IS NULL AND status <> 'resolved'` |
| `messages` | **id uuid**, conversation_id, seq, client_msg_id uuid, sender (`visitor`/`staff`), sender_name, body, created_at | PK id; UNIQUE (conversation_id, seq), which also serves history and unread queries; UNIQUE (conversation_id, client_msg_id), which de-duplicates retries |
| `events` | id bigint, conversation_id, text, created_at | `events_by_chat (conversation_id, id)` |
| `reads` | user_id, conversation_id, last_read_seq | PK (user_id, conversation_id) |
| `transcript_jobs` | id bigint, conversation_id, event_id, to_email, status (`pending`/`sending`/`sent`/`failed`), attempts, next_try, claimed_at, last_error | UNIQUE event_id (one job per resolve); `jobs_due (status, next_try)` |

Anything a visitor can see or send is identified by a UUID: conversation ids, message ids, and the
`client_msg_id`. The per-chat `seq` only counts messages inside the visitor's own chat, so it reveals
nothing about other chats. Staff and inbox ids are integers and are never shown to visitors.
