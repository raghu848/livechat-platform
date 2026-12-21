"""What staff do with a chat: open it, transfer it, resolve it, and set their own status."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import assign, auth, transcripts
from app.access import can_use_clause, can_use_inbox
from app.chat import stamp, staff_conversation
from app.db import get_session
from app.models import Conversation, Event, User

router = APIRouter(prefix="/api", tags=["staff"])


class MyStatus(BaseModel):
    status: Literal["online", "busy", "offline"]


class AssignIn(BaseModel):
    user_id: int = Field(ge=1, le=2_147_483_647)
    note: str = Field("", max_length=500)


class ChatStatus(BaseModel):
    status: Literal["open", "pending", "resolved"]


@router.patch("/me/status")
async def set_my_status(body: MyStatus, request: Request, user=Depends(auth.current_user),
                        session: AsyncSession = Depends(get_session)):
    await session.execute(update(User).where(User.id == user["id"]).values(status=body.status))
    await session.commit()
    await assign.refresh(request.app)
    return {"status": body.status}


@router.get("/conversations/{conversation_id}")
async def detail(chat=Depends(staff_conversation), session: AsyncSession = Depends(get_session)):
    # Only people who are allowed into this inbox can receive the chat.
    can_take = (await session.execute(
        select(User.id, User.name, User.role, User.status)
        .where(can_use_clause(User.id, chat.inbox_id)).order_by(User.name))).all()
    events = (await session.scalars(select(Event).where(Event.conversation_id == chat.id).order_by(Event.id))).all()
    assignee = await session.scalar(select(User.name).where(User.id == chat.assignee_id)) if chat.assignee_id else None
    return {
        "id": str(chat.id),
        "inbox_id": chat.inbox_id,
        "status": chat.status,
        "answers": chat.answers,
        "visitor": {"started": stamp(chat.created_at), "page": chat.visitor_page,
                    "browser": chat.visitor_browser, "ip": chat.visitor_ip},
        "assignee_id": chat.assignee_id,
        "assignee": assignee,
        "events": [{"id": e.id, "text": e.text, "created_at": stamp(e.created_at)} for e in events],
        "can_take": [dict(u._mapping) for u in can_take],
    }


@router.post("/conversations/{conversation_id}/assign")
async def assign_chat(body: AssignIn, request: Request, chat=Depends(staff_conversation),
                      user=Depends(auth.current_user), session: AsyncSession = Depends(get_session)):
    target = await session.scalar(select(User).where(User.id == body.user_id, User.active.is_(True)))
    if target is None or not await can_use_inbox(session, target.id, chat.inbox_id):
        raise HTTPException(400, "That person cannot take chats in this inbox")
    previous = chat.assignee_id  # read now: the UPDATE below also refreshes `chat` in this session
    # Only changes the chat if it is still with the person this request saw, so two transfers at once
    # cannot both win and both be recorded.
    changed = await session.scalar(
        update(Conversation)
        .where(Conversation.id == chat.id, Conversation.assignee_id.is_not_distinct_from(previous),
               Conversation.assignee_id.is_distinct_from(target.id))
        .values(assignee_id=target.id).returning(Conversation.id)
        .execution_options(synchronize_session=False))
    if changed:
        verb = "transferred" if previous else "assigned"
        note = f". Note: {body.note.strip()}" if body.note.strip() else ""
        await assign.add_event(session, chat.id, f"{user['name']} {verb} the chat to {target.name}{note}")
        await session.commit()
        await assign.announce(request.app.state.hub, [(chat.inbox_id, chat.id)])
        await assign.refresh(request.app)  # the previous agent now has a free slot
    elif previous != target.id:
        raise HTTPException(409, "Someone else changed this chat. Refresh and try again.")
    return {"assignee_id": target.id}


@router.post("/conversations/{conversation_id}/status")
async def set_status(body: ChatStatus, request: Request, chat=Depends(staff_conversation),
                     user=Depends(auth.current_user), session: AsyncSession = Depends(get_session)):
    # Only the request that actually changes the status goes on, so a double click is one change.
    changed = await session.scalar(
        update(Conversation).where(Conversation.id == chat.id, Conversation.status != body.status)
        .values(status=body.status).returning(Conversation.id))
    if changed:
        text = {"resolved": "resolved the chat", "pending": "marked the chat pending"}.get(body.status,
                                                                                         "reopened the chat")
        event_id = await assign.add_event(session, chat.id, f"{user['name']} {text}")
        job_id = await transcripts.create_job(session, chat, event_id) if body.status == "resolved" else None
        await session.commit()
        if job_id:
            await transcripts.enqueue(request.app.state.arq, job_id)
        await assign.announce(request.app.state.hub, [(chat.inbox_id, chat.id)])
        await assign.refresh(request.app)
    return {"status": body.status}
