"""Transcript emails: a job row is written when a chat is resolved; the Arq worker sends it, with retries.

Not sending twice: the job row is created in the same transaction as the "resolved" event and has a
UNIQUE event_id, so one resolve makes one job. Before sending, the worker *claims* the row
(pending -> sending) with a conditional UPDATE, so only one worker can work on it at a time, however
many times the job id is queued. The queue only carries the row id; the row is the source of truth.
If Redis loses the queue, the worker's sweep re-queues due rows from the database.
"""
import asyncio
import logging
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from redis.exceptions import RedisError
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import assign
from app.models import Conversation, Inbox, Message, TranscriptJob

log = logging.getLogger("livechat.transcripts")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Seconds to wait before each retry. After the last one the job is marked failed.
RETRY_DELAYS = [10, 60, 300, 1800]
STALE_CLAIM = timedelta(minutes=5)  # a 'sending' row this old means its worker died mid-send


def now():
    return datetime.now(timezone.utc)


def visitor_email(answers):
    """The email the pre-chat form collected, if any."""
    for a in answers:
        if a.get("type") == "email" and EMAIL.match(a.get("value", "")):
            return a["value"]
    return None


async def create_job(session, conversation, event_id):
    """Called in the resolve transaction. Returns the job id, or None if no email was collected."""
    to = visitor_email(conversation.answers)
    if not to:
        return None
    return await session.scalar(pg_insert(TranscriptJob).values(
        conversation_id=conversation.id, event_id=event_id, to_email=to)
        .on_conflict_do_nothing(index_elements=[TranscriptJob.event_id]).returning(TranscriptJob.id))


async def enqueue(arq_pool, job_id, defer=None):
    """Queue the job. If Redis is down the sweep picks the row up later, so this never fails a request."""
    try:
        await arq_pool.enqueue_job("send_transcript", job_id, _defer_by=defer)
    except (RedisError, OSError) as error:
        log.warning("could not queue transcript %s now (%s); the sweep will retry", job_id, error)


async def build(session, job):
    conv = (await session.execute(select(Conversation.created_at, Inbox.name)
                                  .join(Inbox, Inbox.id == Conversation.inbox_id)
                                  .where(Conversation.id == job.conversation_id))).first()
    messages = (await session.execute(select(Message.sender_name, Message.body, Message.created_at)
                                      .where(Message.conversation_id == job.conversation_id)
                                      .order_by(Message.seq))).all()
    fmt = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"Your chat with {conv.name}, started {fmt(conv.created_at)}.", ""]
    lines += [f"[{fmt(m.created_at)}] {m.sender_name}: {m.body}" for m in messages] or ["(no messages)"]
    mail = EmailMessage()
    mail["To"] = job.to_email
    mail["Subject"] = f"Your chat transcript from {' '.join(conv.name.split())}"
    # Same id on every attempt, so a mail server can drop a repeat if one ever gets through twice.
    mail["Message-ID"] = f"<transcript-{job.id}@livechat.local>"
    mail.set_content("\n".join(lines))
    return mail


def smtp_sender(settings):
    def send(mail):
        mail["From"] = settings.mail_from
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_user:
                smtp.starttls()
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(mail)
    return send


async def claim(session, job_id):
    """pending (and due) -> sending, or a stale 'sending' left by a dead worker. Returns the row or None."""
    t = now()
    job = await session.scalar(
        update(TranscriptJob)
        .where(TranscriptJob.id == job_id,
               or_((TranscriptJob.status == "pending") & (TranscriptJob.next_try <= t + timedelta(seconds=1)),
                   (TranscriptJob.status == "sending") & (TranscriptJob.claimed_at < t - STALE_CLAIM)))
        .values(status="sending", claimed_at=t).returning(TranscriptJob))
    await session.commit()
    return job


async def process(ctx, job_id):
    """Send one transcript. Returns 'sent', 'retry', 'failed' or 'skipped'."""
    sessionmaker, hub = ctx["sessionmaker"], ctx["hub"]
    async with sessionmaker() as session:
        job = await claim(session, job_id)
        if job is None:
            return "skipped"  # already sent, being sent, or not due yet
        try:
            mail = await build(session, job)
            await asyncio.to_thread(ctx["send_mail"], mail)
        except Exception as error:  # any failure: try again later
            attempts = job.attempts + 1
            done = attempts > len(RETRY_DELAYS)
            delay = 0 if done else RETRY_DELAYS[attempts - 1]
            await session.execute(update(TranscriptJob).where(TranscriptJob.id == job.id).values(
                status="failed" if done else "pending", attempts=attempts,
                next_try=now() + timedelta(seconds=delay), last_error=str(error)[:500]))
            if done:
                await note(session, hub, job, f"Transcript email to {job.to_email} failed")
            await session.commit()
            if not done and ctx.get("arq") is not None:
                await enqueue(ctx["arq"], job.id, defer=timedelta(seconds=delay))
            return "failed" if done else "retry"
        await session.execute(update(TranscriptJob).where(TranscriptJob.id == job.id)
                              .values(status="sent", attempts=job.attempts + 1))
        await note(session, hub, job, f"Transcript emailed to {job.to_email}")
        await session.commit()
        return "sent"


async def note(session, hub, job, text):
    """Record the outcome on the staff timeline and tell open dashboards."""
    await assign.add_event(session, job.conversation_id, text)
    inbox = await session.scalar(select(Conversation.inbox_id).where(Conversation.id == job.conversation_id))
    await assign.announce(hub, [(inbox, job.conversation_id)])


async def due_jobs(sessionmaker):
    """Ids of jobs that should be running now: due 'pending' rows and stale 'sending' rows."""
    t = now()
    async with sessionmaker() as session:
        return (await session.scalars(select(TranscriptJob.id).where(or_(
            (TranscriptJob.status == "pending") & (TranscriptJob.next_try <= t),
            (TranscriptJob.status == "sending") & (TranscriptJob.claimed_at < t - STALE_CLAIM)))
            .order_by(TranscriptJob.id).limit(500))).all()
