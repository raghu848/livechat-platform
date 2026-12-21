"""Transcript email job: sent once, retried on failure, never twice."""
import pytest

from app import transcripts
from conftest import run, sql
from test_chat import FORM, say, start_chat
from test_inboxes import make_inbox


class Outbox(list):
    """Catches emails instead of sending them. Set `fail` to make sending fail."""
    fail = False

    def send(self, mail):
        if self.fail:
            raise ConnectionError("mail server down")
        self.append(mail)


@pytest.fixture
def outbox():
    return Outbox()


def worker(client, outbox):
    """Run the worker's job function for every due job, as the Arq worker would."""
    ctx = {"sessionmaker": client.app.state.sessionmaker, "hub": client.app.state.hub, "send_mail": outbox.send,
           "arq": None}

    async def go():
        return [await transcripts.process(ctx, job_id) for job_id in await transcripts.due_jobs(ctx["sessionmaker"])]
    return run(client, go)


def jobs(client):
    return sql(client, "SELECT * FROM transcript_jobs ORDER BY id")


def make_due(client):
    sql(client, "UPDATE transcript_jobs SET next_try = now() - interval '1 second'")


def chat_with_email(client, admin, email="jo@example.com"):
    box = make_inbox(client, admin, prechat_enabled=True, form=FORM)
    name, mail, _ = (f["id"] for f in box["form"])
    conv, visitor, _ = start_chat(client, box, {name: "Jo", mail: email})
    say(client, visitor, "my order is late")
    say(client, admin, "sorry, sending it today", url=f"/api/conversations/{conv}/messages")
    return conv


def resolve(client, admin, conv, status="resolved"):
    return client.post(f"/api/conversations/{conv}/status", json={"status": status}, headers=admin)


def test_resolving_emails_the_transcript_once(client, admin, outbox):
    conv = chat_with_email(client, admin)
    resolve(client, admin, conv)
    resolve(client, admin, conv)  # double click
    worker(client, outbox)
    worker(client, outbox)
    assert len(outbox) == 1
    mail = outbox[0]
    assert mail["To"] == "jo@example.com"
    text = mail.get_content()
    assert "my order is late" in text and "sorry, sending it today" in text
    events = [e["text"] for e in client.get(f"/api/conversations/{conv}", headers=admin).json()["events"]]
    assert "Transcript emailed to jo@example.com" in events


def test_the_same_job_queued_twice_is_sent_once(client, admin, outbox):
    """Arq may deliver a job twice (sweep + retry); the claim makes the second one a no-op."""
    conv = chat_with_email(client, admin)
    resolve(client, admin, conv)
    job_id = jobs(client)[0]["id"]
    ctx = {"sessionmaker": client.app.state.sessionmaker, "hub": client.app.state.hub, "send_mail": outbox.send,
           "arq": None}

    async def twice():
        import asyncio
        return await asyncio.gather(transcripts.process(ctx, job_id), transcripts.process(ctx, job_id))
    assert sorted(run(client, twice)) == ["sent", "skipped"]
    assert len(outbox) == 1


def test_failed_send_is_retried_then_given_up(client, admin, outbox):
    conv = chat_with_email(client, admin)
    resolve(client, admin, conv)
    outbox.fail = True
    worker(client, outbox)
    job = jobs(client)[0]
    assert job["status"] == "pending" and job["attempts"] == 1 and "mail server down" in job["last_error"]
    worker(client, outbox)  # not due yet: nothing happens
    assert jobs(client)[0]["attempts"] == 1

    make_due(client)
    outbox.fail = False
    worker(client, outbox)
    assert jobs(client)[0]["status"] == "sent" and len(outbox) == 1

    # A second chat whose sending always fails ends up marked failed.
    other = chat_with_email(client, admin, "kim@example.com")
    resolve(client, admin, other)
    outbox.fail = True
    for _ in range(len(transcripts.RETRY_DELAYS) + 1):
        make_due(client)
        worker(client, outbox)
    failed = [j for j in jobs(client) if str(j["conversation_id"]) == other][0]
    assert failed["status"] == "failed" and failed["attempts"] == len(transcripts.RETRY_DELAYS) + 1


def test_a_send_interrupted_by_a_crash_is_picked_up_again(client, admin, outbox):
    conv = chat_with_email(client, admin)
    resolve(client, admin, conv)
    sql(client, "UPDATE transcript_jobs SET status = 'sending', claimed_at = now() - interval '10 minutes'")
    worker(client, outbox)
    assert jobs(client)[0]["status"] == "sent" and len(outbox) == 1


def test_no_email_collected_means_no_job(client, admin, outbox):
    conv, _, _ = start_chat(client, make_inbox(client, admin))
    resolve(client, admin, conv)
    worker(client, outbox)
    assert jobs(client) == [] and outbox == []


def test_resolving_again_after_reopen_sends_an_updated_transcript(client, admin, outbox):
    conv = chat_with_email(client, admin)
    resolve(client, admin, conv)
    worker(client, outbox)
    resolve(client, admin, conv, "open")
    resolve(client, admin, conv)
    worker(client, outbox)
    assert len(outbox) == 2
