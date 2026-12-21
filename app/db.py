"""PostgreSQL connection pool and the per-request session."""
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def make_engine(url, pool_size=20):
    return create_async_engine(url, pool_size=pool_size, max_overflow=pool_size, pool_pre_ping=True,
                               pool_recycle=1800)


def make_sessionmaker(engine):
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session(request: Request):
    """One session per request. Handlers commit what they change; anything else is rolled back."""
    async with request.app.state.sessionmaker() as session:
        yield session
