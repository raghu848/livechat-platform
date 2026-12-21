# WebSocket events

REST endpoints are documented by FastAPI at `/docs`, which shows the OpenAPI page. This file lists the
live events.

Both sockets authenticate the same way. After the connection opens, the **first frame** must be
`{"token": "<token>"}`. Putting the token there rather than in the URL keeps it out of access logs. If
the token isn't sent within 10 s, or isn't valid, the server closes the socket.

| Close code | Meaning |
|---|---|
| 4401 | Staff token invalid, expired, or the account was deactivated or its password changed |
| 4403 | Visitor token invalid, or the page's `Origin` is not allowed by the inbox |
| 1008 | Too many frames: more than 50 in 10 s |
| 1011 | The client was too slow to receive; reconnect and catch up |

Clients reconnect with exponential backoff, which is what the widget and dashboard do. After `ready`
or `resync` they fetch what they missed over REST: visitors use `GET /api/widget/messages?after=<last seq>`,
and staff refetch the open chat and the list.

## `/ws/visitor` (the widget)

The token is the visitor token from `POST /api/widget/sessions`. The page's `Origin` must be in the
inbox's allowed origins.

**Client → server**

| Frame | Notes |
|---|---|
| `{"type": "typing"}` | Throttled to one every 2 s per socket. Staff see "Visitor is typing…". |

**Server → client**

| Event | Payload |
|---|---|
| `ready` | `{"type": "ready"}`: authenticated; now catch up over REST |
| `message` | `{"type": "message", "conversation_id": "<uuid>", "message": Message}`: a new message in this chat, from staff or the visitor's own (as an echo) |
| `typing` | `{"type": "typing"}`: a staff member is typing |
| `resync` | `{"type": "resync"}`: the server's event feed was interrupted; fetch `?after=<last seq>` |

Staff timeline events (assigned, transferred, resolved…) are **never** sent to visitors.

## `/ws/staff` (the dashboard)

The token is the staff JWT from `POST /api/login`. An agent only receives events for inboxes they can
access. Access is checked on every event.

**Client → server**

| Frame | Notes |
|---|---|
| `{"type": "typing", "conversation_id": "<uuid>"}` | Sent to that chat's visitor only if this user may use its inbox. Throttled to one every 2 s. |

**Server → client**

| Event | Payload |
|---|---|
| `ready` | `{"type": "ready"}` |
| `message` | `{"type": "message", "conversation_id": "<uuid>", "message": Message}` |
| `conversation` | `{"type": "conversation", "conversation_id": "<uuid>"}`: the chat changed (new chat, assigned, transferred, status change, new timeline event); refetch it and the list |
| `typing` | `{"type": "typing", "conversation_id": "<uuid>"}`: the visitor is typing |
| `resync` | `{"type": "resync"}`: refetch the list and the open chat |

## Message object

```json
{
  "id": "6f0f6a8e-0b7e-4c63-9a3e-2f3c1f0a9b11",
  "seq": 7,
  "conversation_id": "b0d3…",
  "client_msg_id": "c1e5…",
  "sender": "visitor",
  "sender_name": "Visitor",
  "body": "Hello",
  "created_at": 1766300000.123
}
```

- `seq` runs 1, 2, 3… within one chat with no gaps, so a client that sees a jump knows it missed
  something.
- `client_msg_id` is chosen by the sender. Sending the same one again returns the stored message
  instead of creating a duplicate.
