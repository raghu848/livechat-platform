"""Database tables (SQLAlchemy 2.x). Alembic migrations in migrations/ create the same schema."""
import uuid
from datetime import datetime

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String,
                        Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    """Staff account. Ids are internal: visitors never see them."""
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'agent')", name="users_role"),
        CheckConstraint("status IN ('online', 'busy', 'offline')", name="users_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(10))
    password_hash: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    all_inboxes: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(10), server_default="offline")
    max_open: Mapped[int] = mapped_column(Integer, server_default="5")
    # Goes up when the password changes or the account is deactivated: older logins stop working.
    token_version: Mapped[int] = mapped_column(Integer, server_default="0")


class Inbox(Base):
    """One website."""
    __tablename__ = "inboxes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    widget_key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    website_url: Mapped[str] = mapped_column(String(300))
    allowed_origins: Mapped[list] = mapped_column(JSONB)
    greeting: Mapped[str] = mapped_column(String(500))
    theme_color: Mapped[str] = mapped_column(String(7))
    auto_assign: Mapped[bool] = mapped_column(Boolean)
    enabled: Mapped[bool] = mapped_column(Boolean)
    prechat_enabled: Mapped[bool] = mapped_column(Boolean)
    form: Mapped[list] = mapped_column(JSONB)  # fields in display order
    # Round robin pointer: the agent who got this inbox's previous chat.
    last_assigned: Mapped[int | None] = mapped_column(Integer)


class InboxAgent(Base):
    __tablename__ = "inbox_agents"

    inbox_id: Mapped[int] = mapped_column(ForeignKey("inboxes.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'pending', 'resolved')", name="conversations_status"),
        Index("chats_by_inbox", "inbox_id", "created_at"),
        Index("chats_by_assignee", "assignee_id", "status"),
        # The waiting queue: small, because it only holds unassigned chats that are not resolved.
        Index("chats_waiting", "created_at", postgresql_where=text("assignee_id IS NULL AND status <> 'resolved'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    inbox_id: Mapped[int] = mapped_column(ForeignKey("inboxes.id"))
    status: Mapped[str] = mapped_column(String(10), server_default="open")
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_replier: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    answers: Mapped[list] = mapped_column(JSONB)  # [{label, type, value}]
    visitor_page: Mapped[str] = mapped_column(String(500), server_default="")
    visitor_browser: Mapped[str] = mapped_column(String(300), server_default="")
    visitor_ip: Mapped[str] = mapped_column(String(64), server_default="")
    # Number of the last message. Taking the next one locks the row, so numbers are gap-free and in order.
    last_seq: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="messages_seq"),
        # A retried send with the same client id is the same message.
        UniqueConstraint("conversation_id", "client_msg_id", name="messages_client_id"),
        CheckConstraint("sender IN ('visitor', 'staff')", name="messages_sender"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    client_msg_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sender: Mapped[str] = mapped_column(String(10))
    sender_name: Mapped[str] = mapped_column(String(100))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Event(Base):
    """Staff-only timeline entry."""
    __tablename__ = "events"
    __table_args__ = (Index("events_by_chat", "conversation_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Read(Base):
    """How far each staff member has read each chat (for unread counts)."""
    __tablename__ = "reads"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"),
                                                       primary_key=True)
    last_read_seq: Mapped[int] = mapped_column(Integer)


class TranscriptJob(Base):
    """One email per 'resolved' event. The row is the source of truth; the queue only carries its id."""
    __tablename__ = "transcript_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name="transcript_jobs_status"),
        Index("jobs_due", "status", "next_try"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), unique=True)
    to_email: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_try: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
