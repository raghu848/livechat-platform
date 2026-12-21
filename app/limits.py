"""Rate limits and login lockout, kept in Redis so every backend instance shares them."""
import logging

from fastapi import HTTPException
from redis.exceptions import RedisError

log = logging.getLogger("livechat.limits")

LOCK_FAILURES = 5          # wrong passwords from one address for one email before it is locked
LOCK_SECONDS = 15 * 60
EMAIL_FAILURES = 50        # wrong passwords for one email from anywhere before it is slowed for everyone


async def hit(redis, key, limit, seconds):
    """Count one call in a fixed window. True if still within the limit.

    If Redis is down the call is allowed (fail open): an outage must not stop every chat.
    """
    try:
        async with redis.pipeline(transaction=True) as pipe:
            count, _ = await pipe.incr(f"rl:{key}").expire(f"rl:{key}", seconds, nx=True).execute()
        return count <= limit
    except RedisError as error:
        log.warning("rate limit skipped, Redis unavailable: %s", error)
        return True


async def check(redis, key, limit, seconds):
    if not await hit(redis, key, limit, seconds):
        raise HTTPException(429, "Too many requests. Please slow down.")


def _keys(email, ip):
    return f"lf:{email}:{ip}", f"lf:{email}"


async def login_locked(redis, email, ip):
    """Locked if this address got the password wrong 5 times, or the email is under a wide attack.

    Locking per email *and* address means an attacker cannot lock the real admin out just by
    knowing the email address, unless they spread a large attack across many addresses.
    """
    pair, total = _keys(email, ip)
    try:
        a, b = await redis.mget(pair, total)
    except RedisError:
        return False
    return int(a or 0) >= LOCK_FAILURES or int(b or 0) >= EMAIL_FAILURES


async def login_failed(redis, email, ip):
    try:
        async with redis.pipeline(transaction=True) as pipe:
            for key in _keys(email, ip):
                pipe.incr(key).expire(key, LOCK_SECONDS, nx=True)
            await pipe.execute()
    except RedisError:
        pass


async def login_succeeded(redis, email, ip):
    try:
        await redis.delete(_keys(email, ip)[0])
    except RedisError:
        pass
