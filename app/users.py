"""Staff accounts and which inboxes each one can use. Admin only."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import assign, auth
from app.db import get_session
from app.models import Inbox, InboxAgent, User

router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(auth.require_admin)])

EMAIL = r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$"
UserId = Path(ge=1, le=2_147_483_647)


class UserIn(BaseModel):
    email: str = Field(max_length=200, pattern=EMAIL)
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\r\n]*$")
    password: str = Field(min_length=8, max_length=200)
    role: Literal["admin", "agent"] = "agent"
    all_inboxes: bool = False
    inbox_ids: list[int] = Field(default_factory=list, max_length=200)
    max_open: int = Field(5, ge=1, le=100)


class UserPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100, pattern=r"^[^\r\n]*$")
    password: str | None = Field(None, min_length=8, max_length=200)
    role: Literal["admin", "agent"] | None = None
    active: bool | None = None
    all_inboxes: bool | None = None
    inbox_ids: list[int] | None = Field(None, max_length=200)
    max_open: int | None = Field(None, ge=1, le=100)


async def set_inboxes(session, user_id, inbox_ids):
    await session.execute(delete(InboxAgent).where(InboxAgent.user_id == user_id))
    wanted = {i for i in inbox_ids if 0 < i <= 2_147_483_647}
    if wanted:
        existing = (await session.scalars(select(Inbox.id).where(Inbox.id.in_(wanted)))).all()
        if existing:
            await session.execute(insert(InboxAgent), [{"inbox_id": i, "user_id": user_id} for i in existing])


async def to_json(session, user_id):
    user = await session.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(404, "No such user")
    links = (await session.scalars(select(InboxAgent.inbox_id).where(InboxAgent.user_id == user_id))).all()
    return {"id": user.id, "email": user.email, "name": user.name, "role": user.role, "active": user.active,
            "all_inboxes": user.all_inboxes, "status": user.status, "max_open": user.max_open,
            "inbox_ids": sorted(links)}


@router.get("")
async def list_users(session: AsyncSession = Depends(get_session)):
    ids = (await session.scalars(select(User.id).order_by(User.id))).all()
    return [await to_json(session, i) for i in ids]


@router.post("", status_code=201)
async def create_user(body: UserIn, request: Request, session: AsyncSession = Depends(get_session)):
    try:
        user_id = await session.scalar(insert(User).values(
            email=body.email.strip().lower(), name=body.name, role=body.role,
            password_hash=await auth.hash_password(body.password), all_inboxes=body.all_inboxes,
            max_open=body.max_open).returning(User.id))
        await set_inboxes(session, user_id, body.inbox_ids)
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, "That email is already used")
    return await to_json(session, user_id)


@router.patch("/{user_id}")
async def edit_user(body: UserPatch, request: Request, user_id: int = UserId, admin=Depends(auth.require_admin),
                    session: AsyncSession = Depends(get_session)):
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if user_id == admin["id"] and (data.get("active") is False or data.get("role") == "agent"):
        raise HTTPException(400, "You cannot remove your own admin access")
    await to_json(session, user_id)  # 404 if missing
    inbox_ids = data.pop("inbox_ids", None)
    logout = "password" in data or data.get("active") is False
    if "password" in data:
        data["password_hash"] = await auth.hash_password(data.pop("password"))
    if logout:
        data["token_version"] = User.token_version + 1
    if data:
        await session.execute(update(User).where(User.id == user_id).values(**data))
    if inbox_ids is not None:
        await set_inboxes(session, user_id, inbox_ids)
    await session.commit()
    await request.app.state.hub.access_changed(user_id, disconnect=logout)
    await assign.refresh(request.app)
    return await to_json(session, user_id)


@router.delete("/{user_id}", status_code=204)
async def delete_user(request: Request, user_id: int = UserId, admin=Depends(auth.require_admin),
                      session: AsyncSession = Depends(get_session)):
    if user_id == admin["id"]:
        raise HTTPException(400, "You cannot delete yourself")
    await session.execute(delete(User).where(User.id == user_id))
    await session.commit()
    await request.app.state.hub.access_changed(user_id, disconnect=True)
    await assign.refresh(request.app)
