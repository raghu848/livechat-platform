"""Background worker (Arq). Run with:  arq app.worker.WorkerSettings

Jobs:
- send_transcript(job_id): email a resolved chat's transcript, with retries.
- sweep (every 30 s): re-queue transcript jobs that are due (covers a lost Redis queue or a dead
  worker), and set agents offline whose dashboards have all been closed for a while.
"""
import logging

from arq import cron
from arq.connections import RedisSettings
from redis.asyncio import Redis
from sqlalchemy import select, update

from app import transcripts
from app.config import settings
from app.db import make_engine, make_sessionmaker
from app.hub import Hub
from app.models import User

log = logging.getLogger("livechat.worker")


async def startup(ctx):
    s = settings()
    ctx["engine"] = make_engine(s.database_url, pool_size=5)
    ctx["sessionmaker"] = make_sessionmaker(ctx["engine"])
    ctx["pub"] = Redis.from_url(s.redis_url, decode_responses=True)
    ctx["hub"] = Hub(ctx["pub"], ctx["sessionmaker"])  # used to publish only
    ctx["send_mail"] = transcripts.smtp_sender(s)
    ctx["arq"] = ctx["redis"]


async def shutdown(ctx):
    await ctx["pub"].aclose()
    await ctx["engine"].dispose()


async def send_transcript(ctx, job_id):
    return await transcripts.process(ctx, job_id)


async def sweep(ctx):
    for job_id in await transcripts.due_jobs(ctx["sessionmaker"]):
        await transcripts.enqueue(ctx["arq"], job_id)
    await expire_presence(ctx)


async def expire_presence(ctx):
    """An agent marked online whose dashboards were all closed for 45 s+ stops getting new chats.

    Only agents who have opened a dashboard are tracked, so an agent set online through the API
    alone (as in scripted tests) is left as is.
    """
    redis = ctx["pub"]
    async with ctx["sessionmaker"]() as session:
        online = (await session.scalars(select(User.id).where(User.status == "online", User.role == "agent"))).all()
        gone = []
        for user_id in online:
            tracked, present = await redis.mget(f"presence_tracked:{user_id}", f"presence:{user_id}")
            if tracked and not present:
                gone.append(user_id)
        if gone:
            await session.execute(update(User).where(User.id.in_(gone)).values(status="offline"))
            await session.commit()
            log.info("set offline after closing their dashboards: %s", gone)


class WorkerSettings:
    functions = [send_transcript]
    cron_jobs = [cron(sweep, second={0, 30}, run_at_startup=True)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings().redis_url)
    max_tries = 3          # Arq-level retries if the worker itself dies mid-job
    job_timeout = 60
    retry_jobs = True
