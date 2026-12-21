"""Inboxes (one per website), their widget snippet and pre-chat form."""
import html
import secrets
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import assign, auth
from app.access import accessible_inboxes
from app.db import get_session
from app.models import Inbox

router = APIRouter(prefix="/api/inboxes", tags=["inboxes"])

MAX_ID = 2_147_483_647


def normalise_origin(value):
    """'https://Example.com/' -> 'https://example.com'. Anything with a path or '*' is refused."""
    parts = urlsplit(value.strip())
    if (parts.scheme not in ("http", "https") or not parts.netloc or "*" in parts.netloc
            or parts.path not in ("", "/") or parts.query or parts.fragment or "@" in parts.netloc):
        raise ValueError(f"'{value}' is not an origin like https://example.com")
    return f"{parts.scheme}://{parts.netloc.lower()}"


class FormField(BaseModel):
    id: str | None = Field(None, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    label: str = Field(min_length=1, max_length=100)
    type: Literal["text", "email", "phone", "dropdown", "textarea"]
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def check_options(self):
        self.options = [o.strip()[:100] for o in self.options if o.strip()]
        if self.type == "dropdown" and not self.options:
            raise ValueError("A dropdown needs at least one option")
        return self


class InboxPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100, pattern=r"^[^\r\n]*$")
    website_url: str | None = Field(None, min_length=1, max_length=300)
    allowed_origins: list[str] | None = Field(None, min_length=1, max_length=20)
    greeting: str | None = Field(None, max_length=500)
    theme_color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    auto_assign: bool | None = None
    enabled: bool | None = None
    prechat_enabled: bool | None = None
    form: list[FormField] | None = Field(None, max_length=20)

    @field_validator("allowed_origins")
    @classmethod
    def check_origins(cls, value):
        return None if value is None else sorted({normalise_origin(v) for v in value})


class InboxIn(InboxPatch):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\r\n]*$")
    website_url: str = Field(min_length=1, max_length=300)
    allowed_origins: list[str] = Field(min_length=1, max_length=20)
    greeting: str = Field("Hello! How can we help?", max_length=500)
    theme_color: str = Field("#2563eb", pattern=r"^#[0-9a-fA-F]{6}$")
    auto_assign: bool = True
    enabled: bool = True
    prechat_enabled: bool = False
    form: list[FormField] = Field(default_factory=list, max_length=20)


def with_field_ids(form):
    fields = [f.model_dump() for f in form]
    for f in fields:
        f["id"] = f["id"] or secrets.token_hex(6)
    return fields


def snippet(base, key):
    return (f'<script src="{html.escape(base)}/widget.js" data-widget-key="{html.escape(key)}" '
            f'data-api-url="{html.escape(base)}" async></script>')


def to_json(box: Inbox, request: Request, admin: bool):
    data = {
        "id": box.id, "name": box.name, "website_url": box.website_url, "greeting": box.greeting,
        "theme_color": box.theme_color, "auto_assign": box.auto_assign, "enabled": box.enabled,
        "prechat_enabled": box.prechat_enabled, "form": box.form,
    }
    if admin:  # agents do not need the widget key, origins or snippet
        base = request.app.state.settings.public_api_url
        data.update(widget_key=box.widget_key, allowed_origins=box.allowed_origins,
                    snippet=snippet(base, box.widget_key))
    return data


@router.get("")
async def list_inboxes(request: Request, user=Depends(auth.current_user), session: AsyncSession = Depends(get_session)):
    return [to_json(b, request, user["role"] == "admin") for b in await accessible_inboxes(session, user)]


@router.post("", status_code=201)
async def create_inbox(body: InboxIn, request: Request, admin=Depends(auth.require_admin),
                       session: AsyncSession = Depends(get_session)):
    data = body.model_dump(exclude={"form"})
    box = await session.scalar(insert(Inbox).values(
        **data, form=with_field_ids(body.form), widget_key=secrets.token_urlsafe(24)).returning(Inbox))
    await session.commit()
    return to_json(box, request, True)


@router.patch("/{inbox_id}")
async def edit_inbox(body: InboxPatch, request: Request, inbox_id: int = Path(ge=1, le=MAX_ID),
                     admin=Depends(auth.require_admin), session: AsyncSession = Depends(get_session)):
    data = body.model_dump(exclude_unset=True, exclude_none=True, exclude={"form"})
    if body.form is not None:
        data["form"] = with_field_ids(body.form)
    if data:
        await session.execute(update(Inbox).where(Inbox.id == inbox_id).values(**data))
        await session.commit()
    box = await session.scalar(select(Inbox).where(Inbox.id == inbox_id))
    if box is None:
        raise HTTPException(404, "No such inbox")
    if "auto_assign" in data:
        await assign.refresh(request.app)
    return to_json(box, request, True)
