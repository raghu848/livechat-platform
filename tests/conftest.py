"""Tests run against real PostgreSQL and Redis (the same ones Docker Compose starts).

    docker compose run --rm tests

or locally, with TEST_DATABASE_URL / TEST_REDIS_URL pointing at a throwaway database.
The schema is built once with the Alembic migrations, then every test starts from empty tables.
"""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "postgresql+asyncpg://chat:chat@localhost:5432/chat_test")
os.environ["REDIS_URL"] = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 32)
os.environ["ADMIN_PASSWORD"] = "admin12345"
os.environ["AGENT_PASSWORD"] = "agent12345"

from fastapi.testclient import TestClient  # noqa: E402
from redis.asyncio import Redis  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import make_sessionmaker  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import seed  # noqa: E402

ADMIN = {"email": "admin@example.com", "password": "admin12345"}
AGENT = {"email": "agent@example.com", "password": "agent12345"}
TABLES = "transcript_jobs, reads, events, messages, inbox_agents, conversations, inboxes, users"


async def _create_database():
    url = os.environ["DATABASE_URL"]
    base, name = url.rsplit("/", 1)
    engine = create_async_engine(base + "/postgres", isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        if not await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}):
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def schema():
    asyncio.run(_create_database())
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True, env=os.environ)


async def _reset():
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    settings = Settings()
    await seed(make_sessionmaker(engine), settings)
    # The seeded demo inbox would take part in assignment tests; these tests make their own inboxes.
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM inboxes"))
        await conn.execute(text("UPDATE users SET all_inboxes = false"))
    await engine.dispose()
    redis = Redis.from_url(os.environ["REDIS_URL"])
    await redis.flushdb()
    await redis.aclose()


def make_client(ip="203.0.113.7", **overrides):
    settings = Settings()
    for key, value in overrides.items():
        setattr(settings, key, value)
    return TestClient(create_app(settings), client=(ip, 50000))


@pytest.fixture
def client():
    asyncio.run(_reset())
    with make_client() as c:
        c.portal.call(c.app.state.hub.subscribed.wait)
        yield c


def run(client, fn, *args):
    """Run an async function in the app's own event loop (for direct database checks)."""
    return client.portal.call(fn, *args)


def sql(client, query, **params):
    async def go():
        async with client.app.state.sessionmaker() as session:
            result = await session.execute(text(query), params)
            rows = [dict(r._mapping) for r in result] if result.returns_rows else []
            await session.commit()
            return rows
    return run(client, go)


def headers_for(client, who):
    r = client.post("/api/login", json=who)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def admin(client):
    return headers_for(client, ADMIN)


@pytest.fixture
def agent(client):
    return headers_for(client, AGENT)


@pytest.fixture
def no_rate_limit(client):
    s = client.app.state.settings
    s.rate_sessions_per_min = s.rate_messages_per_10s = s.rate_login_per_min = 10 ** 6
