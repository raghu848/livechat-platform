"""Round robin assignment and the staff-only timeline.

Correct across backend instances: every assignment runs inside a transaction that first takes one
PostgreSQL advisory lock, so two instances can never pick an agent at the same moment. The
round-robin pointer (inboxes.last_assigned) and the open-chat counts are read and written under
that lock, so there is no double assignment and no agent is skipped.
"""
from sqlalchemy import and_, exists, func, insert, or_, select, text, update
from sqlalchemy.orm import aliased

from app.access import can_use_clause
from app.models import Conversation, Event, Inbox, InboxAgent, User

ASSIGN_LOCK = 724_201  # any constant; shared by every instance
BATCH = 200


async def add_event(session, conversation_id, text_):
    """Add a staff-only timeline entry (in the caller's transaction) and return its id."""
    return await session.scalar(insert(Event).values(conversation_id=conversation_id, text=text_).returning(Event.id))


def _open_count():
    return (select(func.count()).select_from(Conversation)
            .where(Conversation.assignee_id == User.id, Conversation.status != "resolved")
            .scalar_subquery())


async def eligible_agents(session, inbox_id):
    """Online, active agents with access to the inbox and below their open-chat limit, by id."""
    query = (select(User.id, User.name)
             .where(User.role == "agent", User.status == "online", can_use_clause(User.id, inbox_id),
                    _open_count() < User.max_open)
             .order_by(User.id))
    return (await session.execute(query)).all()


def pick_next(agents, last_assigned):
    """The first agent after the one who got the previous chat, wrapping round."""
    if not agents:
        return None
    return next((a for a in agents if a.id > (last_assigned or 0)), agents[0])


async def assign_waiting(sessionmaker):
    """Give waiting chats, oldest first, to eligible agents. Returns [(inbox_id, conversation_id)]."""
    changed = []
    async with sessionmaker() as session, session.begin():
        await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": ASSIGN_LOCK})
        waiting = (await session.execute(
            select(Conversation.id, Conversation.inbox_id)
            .join(Inbox, Inbox.id == Conversation.inbox_id)
            .where(Conversation.assignee_id.is_(None), Conversation.status != "resolved", Inbox.auto_assign.is_(True))
            .order_by(Conversation.created_at).limit(BATCH))).all()
        full = set()  # inboxes with no free agent left in this pass
        for chat in waiting:
            if chat.inbox_id in full:
                continue
            agents = await eligible_agents(session, chat.inbox_id)
            last = await session.scalar(select(Inbox.last_assigned).where(Inbox.id == chat.inbox_id))
            agent = pick_next(agents, last)
            if agent is None:
                full.add(chat.inbox_id)
                continue
            await session.execute(update(Conversation).where(Conversation.id == chat.id).values(assignee_id=agent.id))
            await session.execute(update(Inbox).where(Inbox.id == chat.inbox_id).values(last_assigned=agent.id))
            await add_event(session, chat.id, f"Assigned to {agent.name}")
            changed.append((chat.inbox_id, chat.id))
    return changed


async def release_lost_chats(sessionmaker):
    """Put back in the queue any open chat whose agent was deactivated, deleted or lost access."""
    owner = aliased(User)
    still_allowed = exists().where(
        owner.id == Conversation.assignee_id,
        and_(owner.active.is_(True),
             or_(owner.role == "admin", owner.all_inboxes.is_(True),
                 exists().where(InboxAgent.user_id == owner.id, InboxAgent.inbox_id == Conversation.inbox_id))))
    async with sessionmaker() as session, session.begin():
        await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": ASSIGN_LOCK})
        rows = (await session.execute(
            update(Conversation)
            .where(Conversation.assignee_id.is_not(None), Conversation.status != "resolved", ~still_allowed)
            .values(assignee_id=None).returning(Conversation.inbox_id, Conversation.id))).all()
        for row in rows:
            await add_event(session, row.id, "Returned to the queue: the assigned person can no longer take it")
    return [(r.inbox_id, r.id) for r in rows]


async def announce(hub, changed):
    """Tell every dashboard that may see these chats to refresh them."""
    for inbox_id, conversation_id in changed:
        await hub.to_staff(inbox_id, {"type": "conversation", "conversation_id": str(conversation_id)})


async def refresh(app, release=True):
    """Run after anything that changes who can take chats. A new chat only needs the queue drained."""
    changed = await release_lost_chats(app.state.sessionmaker) if release else []
    changed += await assign_waiting(app.state.sessionmaker)
    await announce(app.state.hub, changed)
