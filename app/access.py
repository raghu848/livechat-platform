"""Who may use which inbox. Every staff REST call and every live event goes through here."""
from sqlalchemy import and_, exists, or_, select

from app.models import Inbox, InboxAgent, User


def can_use_clause(user_col, inbox_col):
    """SQL condition: the user (a users row) is active and may use the inbox."""
    return and_(
        User.active.is_(True),
        or_(User.role == "admin", User.all_inboxes.is_(True),
            exists().where(InboxAgent.user_id == user_col, InboxAgent.inbox_id == inbox_col)),
    )


async def can_use_inbox(session, user_id, inbox_id):
    query = select(User.id).where(User.id == user_id, can_use_clause(User.id, inbox_id))
    return (await session.execute(query)).first() is not None


async def accessible_inboxes(session, user):
    """Admins and all-inbox agents see every inbox; other agents only the ones assigned to them."""
    query = select(Inbox).order_by(Inbox.id)
    if user["role"] != "admin" and not user["all_inboxes"]:
        query = query.join(InboxAgent, InboxAgent.inbox_id == Inbox.id).where(InboxAgent.user_id == user["id"])
    return list((await session.scalars(query)).all())


async def access_of(session, user_id):
    """(active, sees_all, inbox ids) for one user, used by the live-event cache."""
    user = (await session.execute(select(User.active, User.role, User.all_inboxes).where(User.id == user_id))).first()
    if user is None or not user.active:
        return False, False, frozenset()
    if user.role == "admin" or user.all_inboxes:
        return True, True, frozenset()
    ids = await session.scalars(select(InboxAgent.inbox_id).where(InboxAgent.user_id == user_id))
    return True, False, frozenset(ids.all())
