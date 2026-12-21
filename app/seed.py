"""First-run data: the admin, a demo agent and the demo website's inbox. Safe to run again.

Run once by the `migrate` service after `alembic upgrade head`:  python -m app.seed
"""
import asyncio
import os
import secrets
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import auth
from app.db import make_engine, make_sessionmaker
from app.models import Inbox, User


def ensure_secret_file():
    """Docker first run: create a random JWT secret in the shared volume unless one is given."""
    if os.getenv("JWT_SECRET"):
        return
    path = Path(os.getenv("JWT_SECRET_FILE", "/run/secrets-data/jwt_secret"))
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
        print(f"created {path}")


async def seed(sessionmaker, s):
    async with sessionmaker() as session, session.begin():
        await session.execute(text("SELECT pg_advisory_xact_lock(724202)"))
        if await session.scalar(select(User.id).limit(1)) is None:
            for email, name, role, password in ((s.admin_email, "Admin", "admin", s.admin_password),
                                                ("agent@example.com", "Demo Agent", "agent", s.agent_password)):
                session.add(User(email=email, name=name, role=role, all_inboxes=role == "agent",
                                 password_hash=await auth.hash_password(password)))
            print("seeded admin and demo agent")
        await session.execute(pg_insert(Inbox).values(
            widget_key=s.demo_widget_key, name="Demo Shop", website_url=s.demo_origin,
            allowed_origins=sorted({s.demo_origin, s.demo_origin.replace("localhost", "127.0.0.1")}),
            greeting="Hi! Ask us anything about your order.", theme_color="#2563eb", auto_assign=True,
            enabled=True, prechat_enabled=True,
            form=[{"id": "name", "label": "Name", "type": "text", "required": True, "options": []},
                  {"id": "email", "label": "Email", "type": "email", "required": False, "options": []}],
        ).on_conflict_do_nothing(index_elements=[Inbox.widget_key]))


async def main():
    ensure_secret_file()
    from app.config import settings
    s = settings()
    engine = make_engine(s.database_url, pool_size=1)
    await seed(make_sessionmaker(engine), s)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
