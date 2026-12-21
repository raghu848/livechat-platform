"""Visitor widget API, staff conversation API and the two WebSockets."""
import asyncio
import re
import time
import uuid
from datetime import datetime

import jwt
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import assign, auth, limits
from app.access import accessible_inboxes, can_use_inbox
from app.db import get_session
from app.models import Conversation, Inbox, Message, Read, User

router = APIRouter()

VISITOR_TOKEN_DAYS = 7
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^\+?[0-9 ()-]{6,20}$")
MAX_SEQ = 2_147_483_647


class KeyIn(BaseModel):
    key: str = Field(max_length=64)


class SessionIn(KeyIn):
    answers: dict[str, str] = Field(default_factory=dict, max_length=20)
    page: str = Field("", max_length=500)  # the page the visitor started on, shown to staff


class MessageIn(BaseModel):
    client_msg_id: uuid.UUID
    body: str = Field(max_length=2000)

    @field_validator("body")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Message is empty")
        return value.strip()


def stamp(value: datetime):
    return value.timestamp()


# ---------- helpers ----------

def read_visitor_token(app, token):
    """Return the conversation id inside a valid visitor token, else None."""
    try:
        return str(uuid.UUID(jwt.decode(token, auth.visitor_secret(app), algorithms=[auth.ALGORITHM])["conv"]))
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError, AttributeError):
        return None


def origin_allowed(origin, inbox_origins):
    return origin is not None and origin in inbox_origins


async def current_conversation(request: Request, session: AsyncSession = Depends(get_session)):
    """Visitors never send a conversation id: it only comes from their signed token.

    The calling page's Origin must also still be allowed by the chat's inbox, on every request.
    """
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    conv = read_visitor_token(request.app, token)
    row = conv and (await session.execute(
        select(Conversation, Inbox.allowed_origins).join(Inbox, Inbox.id == Conversation.inbox_id)
        .where(Conversation.id == conv))).first()
    if not row:
        raise HTTPException(401, "Chat session expired")
    if not origin_allowed(request.headers.get("origin"), row.allowed_origins):
        raise HTTPException(403, "This website is not allowed to use this chat")
    return row.Conversation


async def inbox_for(request: Request, session, key):
    """The inbox for a widget key, only if the calling website is allowed to use it."""
    box = await session.scalar(select(Inbox).where(Inbox.widget_key == key))
    if box is None or not box.enabled:
        raise HTTPException(403, "Chat is not available")
    if not origin_allowed(request.headers.get("origin"), box.allowed_origins):
        raise HTTPException(403, "This website is not allowed to use this chat")
    return box


def check_answers(fields, answers):
    """Validate pre-chat answers against the form; return them as label/type/value."""
    known = {f["id"] for f in fields}
    errors = [{"loc": ["answers", key[:32]], "msg": "Unknown field"} for key in answers if key not in known]
    result = []
    for f in fields:
        value = answers.get(f["id"], "").strip()
        problem = None
        if not value:
            problem = "is required" if f["required"] else None
        elif len(value) > (2000 if f["type"] == "textarea" else 200):
            problem = "is too long"
        elif f["type"] == "email" and not EMAIL.match(value):
            problem = "is not a valid email"
        elif f["type"] == "phone" and not PHONE.match(value):
            problem = "is not a valid phone number"
        elif f["type"] == "dropdown" and value not in f["options"]:
            problem = "is not one of the choices"
        if problem:
            errors.append({"loc": ["answers", f["label"]], "msg": f"{f['label']} {problem}"})
        elif value:
            result.append({"label": f["label"], "type": f["type"], "value": value})
    if errors:
        raise HTTPException(422, errors)
    return result


def message_json(m: Message):
    return {"id": str(m.id), "seq": m.seq, "conversation_id": str(m.conversation_id),
            "client_msg_id": str(m.client_msg_id), "sender": m.sender, "sender_name": m.sender_name,
            "body": m.body, "created_at": stamp(m.created_at)}


async def mark_read(session, user_id, conversation_id):
    """Everything in the chat so far counts as read by this staff member."""
    last = select(Conversation.last_seq).where(Conversation.id == conversation_id).scalar_subquery()
    query = pg_insert(Read).values(user_id=user_id, conversation_id=conversation_id, last_read_seq=last)
    await session.execute(query.on_conflict_do_update(
        index_elements=[Read.user_id, Read.conversation_id],
        set_={"last_read_seq": func.greatest(Read.last_read_seq, query.excluded.last_read_seq)}))
    await session.commit()


async def history(session, conversation_id, after):
    rows = await session.scalars(select(Message).where(Message.conversation_id == conversation_id, Message.seq > after)
                                 .order_by(Message.seq).limit(1000))
    return [message_json(m) for m in rows]


async def save_message(session, conversation_id, sender, sender_name, body: MessageIn):
    """Save in one transaction. Returns (message, is_new). Same client_msg_id -> the saved message."""
    existing = await session.scalar(select(Message).where(
        Message.conversation_id == conversation_id, Message.client_msg_id == body.client_msg_id))
    if existing:
        return existing, False
    # Locks the chat's row, so messages in one chat get numbers 1, 2, 3... in commit order.
    seq = await session.scalar(update(Conversation).where(Conversation.id == conversation_id)
                               .values(last_seq=Conversation.last_seq + 1).returning(Conversation.last_seq))
    new = await session.scalar(pg_insert(Message).values(
        id=uuid.uuid4(), conversation_id=conversation_id, seq=seq, client_msg_id=body.client_msg_id,
        sender=sender, sender_name=sender_name, body=body.body,
    ).on_conflict_do_nothing(constraint="messages_client_id").returning(Message))
    if new is None:  # the same message raced in from a retry: use the first one
        await session.rollback()
        return await session.scalar(select(Message).where(
            Message.conversation_id == conversation_id, Message.client_msg_id == body.client_msg_id)), False
    return new, True


async def deliver_message(app, conversation_id, inbox_id, message):
    event = {"type": "message", "conversation_id": str(conversation_id), "message": message}
    await app.state.hub.to_visitor(conversation_id, event)
    await app.state.hub.to_staff(inbox_id, event)


# ---------- visitor API ----------

@router.post("/api/widget/config", tags=["widget"])
async def widget_config(body: KeyIn, request: Request, session: AsyncSession = Depends(get_session)):
    box = await inbox_for(request, session, body.key)
    return {"name": box.name, "greeting": box.greeting, "theme_color": box.theme_color,
            "form": box.form if box.prechat_enabled else []}


@router.post("/api/widget/sessions", status_code=201, tags=["widget"])
async def start_session(body: SessionIn, request: Request, session: AsyncSession = Depends(get_session)):
    settings = request.app.state.settings
    await limits.check(request.app.state.redis, f"session:{auth.client_ip(request)}", settings.rate_sessions_per_min, 60)
    box = await inbox_for(request, session, body.key)
    answers = check_answers(box.form if box.prechat_enabled else [], body.answers)
    conv_id = uuid.uuid4()
    session.add(Conversation(id=conv_id, inbox_id=box.id, answers=answers, visitor_page=body.page.strip(),
                             visitor_browser=request.headers.get("user-agent", "")[:300],
                             visitor_ip=auth.client_ip(request)[:64]))
    await session.commit()
    token = jwt.encode({"conv": str(conv_id), "exp": int(time.time()) + VISITOR_TOKEN_DAYS * 86400},
                       auth.visitor_secret(request.app), algorithm=auth.ALGORITHM)
    await assign.announce(request.app.state.hub, [(box.id, conv_id)])
    await assign.refresh(request.app, release=False)
    return {"conversation_id": str(conv_id), "token": token}


@router.get("/api/widget/messages", tags=["widget"])
async def visitor_messages(after: int = Query(0, ge=0, le=MAX_SEQ), conversation=Depends(current_conversation),
                           session: AsyncSession = Depends(get_session)):
    return await history(session, conversation.id, after)


@router.post("/api/widget/messages", status_code=201, tags=["widget"])
async def visitor_send(body: MessageIn, request: Request, conversation=Depends(current_conversation),
                       session: AsyncSession = Depends(get_session)):
    app = request.app
    await limits.check(app.state.redis, f"msg:{conversation.id}", app.state.settings.rate_messages_per_10s, 10)
    message, is_new = await save_message(session, conversation.id, "visitor", "Visitor", body)
    reopened = False
    if is_new and conversation.status == "resolved":
        await session.execute(update(Conversation).where(Conversation.id == conversation.id).values(status="open"))
        await assign.add_event(session, conversation.id, "Reopened by a new message from the visitor")
        reopened = True
    await session.commit()  # saved before it is acknowledged or delivered
    data = message_json(message)
    if is_new:
        await deliver_message(app, conversation.id, conversation.inbox_id, data)
    if reopened:
        await assign.announce(app.state.hub, [(conversation.inbox_id, conversation.id)])
        await assign.refresh(app, release=False)
    return data


# ---------- staff API ----------

async def staff_conversation(request: Request, conversation_id: uuid.UUID = Path(), user=Depends(auth.current_user),
                             session: AsyncSession = Depends(get_session)):
    chat = await session.scalar(select(Conversation).where(Conversation.id == conversation_id))
    if chat is None:
        raise HTTPException(404, "No such conversation")
    if not await can_use_inbox(session, user["id"], chat.inbox_id):
        raise HTTPException(403, "You do not have access to this inbox")
    return chat


@router.get("/api/conversations", tags=["conversations"])
async def list_conversations(scope: str = Query("all", pattern="^(all|mine|unassigned)$"),
                             inbox_id: int | None = Query(None, ge=1, le=MAX_SEQ),
                             status: str | None = Query(None, pattern="^(open|pending|resolved)$"),
                             limit: int = Query(200, ge=1, le=500), offset: int = Query(0, ge=0, le=100_000),
                             user=Depends(auth.current_user), session: AsyncSession = Depends(get_session)):
    names = {b.id: b.name for b in await accessible_inboxes(session, user)}
    if not names:
        return []
    # Visitor messages after this user's read marker (the reads row is joined once per chat).
    unread = (select(func.count()).select_from(Message)
              .where(Message.conversation_id == Conversation.id, Message.sender == "visitor",
                     Message.seq > func.coalesce(Read.last_read_seq, 0))
              .correlate(Conversation, Read).scalar_subquery())
    query = (select(Conversation, User.name.label("assignee"), unread.label("unread"))
             .outerjoin(User, User.id == Conversation.assignee_id)
             .outerjoin(Read, and_(Read.conversation_id == Conversation.id, Read.user_id == user["id"]))
             .where(Conversation.inbox_id.in_(names)))
    if scope == "mine":
        query = query.where(Conversation.assignee_id == user["id"])
    elif scope == "unassigned":
        query = query.where(Conversation.assignee_id.is_(None))
    if inbox_id is not None:
        query = query.where(Conversation.inbox_id == inbox_id)
    if status:
        query = query.where(Conversation.status == status)
    rows = await session.execute(query.order_by(Conversation.created_at.desc()).limit(limit).offset(offset))
    return [
        {"id": str(c.id), "inbox_id": c.inbox_id, "inbox": names[c.inbox_id], "status": c.status,
         "assignee_id": c.assignee_id, "assignee": assignee, "unread": unread_count, "answers": c.answers,
         "created_at": stamp(c.created_at)}
        for c, assignee, unread_count in rows
    ]


@router.get("/api/conversations/{conversation_id}/messages", tags=["conversations"])
async def staff_messages(after: int = Query(0, ge=0, le=MAX_SEQ), conversation=Depends(staff_conversation),
                         user=Depends(auth.current_user), session: AsyncSession = Depends(get_session)):
    await mark_read(session, user["id"], conversation.id)
    return await history(session, conversation.id, after)


@router.post("/api/conversations/{conversation_id}/read", status_code=204, tags=["conversations"])
async def staff_read(conversation=Depends(staff_conversation), user=Depends(auth.current_user),
                     session: AsyncSession = Depends(get_session)):
    """The dashboard calls this when a message arrives in the chat that is open on screen."""
    await mark_read(session, user["id"], conversation.id)


@router.post("/api/conversations/{conversation_id}/messages", status_code=201, tags=["conversations"])
async def staff_send(body: MessageIn, request: Request, conversation=Depends(staff_conversation),
                     user=Depends(auth.current_user), session: AsyncSession = Depends(get_session)):
    app = request.app
    message, is_new = await save_message(session, conversation.id, "staff", user["name"], body)
    new_replier = False
    if is_new:
        # One event when a different person takes over replying, not one per message.
        changed = await session.scalar(
            update(Conversation).where(Conversation.id == conversation.id,
                                       func.coalesce(Conversation.last_replier, 0) != user["id"])
            .values(last_replier=user["id"]).returning(Conversation.id))
        if changed:
            await assign.add_event(session, conversation.id, f"{user['name']} started replying")
            new_replier = True
    await session.commit()
    data = message_json(message)
    if is_new:
        await deliver_message(app, conversation.id, conversation.inbox_id, data)
    if new_replier:
        await assign.announce(app.state.hub, [(conversation.inbox_id, conversation.id)])
    await mark_read(session, user["id"], conversation.id)
    return data


# ---------- WebSockets ----------

MAX_FRAMES_PER_10S = 50
TYPING_EVERY = 2.0  # seconds: at most one typing event per socket in this time


async def first_token(socket: WebSocket):
    """The token is the first message, not part of the URL, so it stays out of server logs."""
    await socket.accept()
    try:
        data = await asyncio.wait_for(socket.receive_json(), 10)
        return str(data["token"])
    except (asyncio.TimeoutError, KeyError, TypeError, ValueError):
        return ""


class FrameGuard:
    """Closes a socket that sends too many frames, and lets typing through at most every 2 s."""

    def __init__(self):
        self.window, self.count, self.typed = time.monotonic(), 0, 0.0

    def too_many(self):
        now = time.monotonic()
        if now - self.window > 10:
            self.window, self.count = now, 0
        self.count += 1
        return self.count > MAX_FRAMES_PER_10S

    def typing_ok(self):
        now = time.monotonic()
        if now - self.typed < TYPING_EVERY:
            return False
        self.typed = now
        return True


@router.websocket("/ws/visitor")
async def visitor_socket(socket: WebSocket):
    app, hub = socket.app, socket.app.state.hub
    conv_id = None
    try:
        conv_id = read_visitor_token(app, await first_token(socket))
        async with app.state.sessionmaker() as session:
            row = conv_id and (await session.execute(
                select(Conversation.inbox_id, Inbox.allowed_origins).join(Inbox, Inbox.id == Conversation.inbox_id)
                .where(Conversation.id == conv_id))).first()
        if not row or not origin_allowed(socket.headers.get("origin"), row.allowed_origins):
            conv_id = None
            return await socket.close(code=4403)
        hub.add_visitor(conv_id, socket)
        await socket.send_json({"type": "ready"})
        guard = FrameGuard()
        while True:
            data = await socket.receive_json()
            if guard.too_many():
                return await socket.close(code=1008)
            if isinstance(data, dict) and data.get("type") == "typing" and guard.typing_ok():
                await hub.to_staff(row.inbox_id, {"type": "typing", "conversation_id": conv_id})
    except (WebSocketDisconnect, ValueError, KeyError, RuntimeError):
        pass
    finally:
        if conv_id:
            hub.remove_visitor(conv_id, socket)


@router.websocket("/ws/staff")
async def staff_socket(socket: WebSocket):
    app, hub = socket.app, socket.app.state.hub
    user = None
    try:
        token = await first_token(socket)
        async with app.state.sessionmaker() as session:
            user = await auth.user_from_token(app, session, token)
        if user is None:
            return await socket.close(code=4401)
        await hub.add_staff(user["id"], socket)
        await socket.send_json({"type": "ready"})
        guard = FrameGuard()
        while True:
            data = await socket.receive_json()
            if guard.too_many():
                return await socket.close(code=1008)
            if not isinstance(data, dict) or data.get("type") != "typing" or not guard.typing_ok():
                continue
            conv = read_uuid(data.get("conversation_id"))
            async with app.state.sessionmaker() as session:
                inbox_id = conv and await session.scalar(select(Conversation.inbox_id).where(Conversation.id == conv))
                allowed = inbox_id is not None and await can_use_inbox(session, user["id"], inbox_id)
            if allowed:
                await hub.to_visitor(conv, {"type": "typing"})
    except (WebSocketDisconnect, ValueError, KeyError, RuntimeError):
        pass
    finally:
        if user:
            hub.remove_staff(user["id"], socket)


def read_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None
