"""Live delivery across backend instances.

Every instance publishes events to one Redis channel and every instance subscribes to it, then
hands each event to the sockets connected to *it*. So a visitor on instance 1 and an agent on
instance 2 still see each other's messages. If Redis is unreachable, events are delivered to this
instance's own sockets only, and when the subscription comes back every socket here is told to
"resync" (fetch what it missed from the database, which is the source of truth).
"""
import asyncio
import json
import logging
import time

from redis.exceptions import RedisError

from app.access import access_of

log = logging.getLogger("livechat.hub")
CHANNEL = "livechat:events"
ACCESS_TTL = 5  # seconds a cached access answer is trusted; changes also clear it at once
PRESENCE_TTL = 45


class Hub:
    def __init__(self, redis, sessionmaker):
        self.redis = redis
        self.sessionmaker = sessionmaker
        self.visitors: dict[str, set] = {}   # conversation id -> sockets on this instance
        self.staff: dict[int, set] = {}      # user id -> sockets on this instance
        self._access: dict[int, tuple] = {}  # user id -> (expires, active, sees_all, inbox ids)
        self._tasks = []
        self.subscribed = asyncio.Event()

    # ---------- sockets on this instance ----------

    def add_visitor(self, conv_id, socket):
        self.visitors.setdefault(conv_id, set()).add(socket)

    def remove_visitor(self, conv_id, socket):
        self._discard(self.visitors, conv_id, socket)

    async def add_staff(self, user_id, socket):
        self.staff.setdefault(user_id, set()).add(socket)
        try:
            async with self.redis.pipeline() as pipe:
                await pipe.set(f"presence:{user_id}", 1, ex=PRESENCE_TTL).set(
                    f"presence_tracked:{user_id}", 1, ex=86400).execute()
        except RedisError:
            pass

    def remove_staff(self, user_id, socket):
        self._discard(self.staff, user_id, socket)

    @staticmethod
    def _discard(index, key, socket):
        sockets = index.get(key)
        if sockets:
            sockets.discard(socket)
            if not sockets:
                index.pop(key, None)

    # ---------- publishing ----------

    async def publish(self, message):
        try:
            await self.redis.publish(CHANNEL, json.dumps(message, default=str))
        except RedisError as error:
            log.warning("publish failed, delivering locally only: %s", error)
            await self.deliver(message)

    async def to_visitor(self, conv_id, event):
        await self.publish({"to": "visitor", "conv": str(conv_id), "event": event})

    async def to_staff(self, inbox_id, event):
        await self.publish({"to": "staff", "inbox": inbox_id, "event": event})

    async def access_changed(self, user_id=None, disconnect=False):
        """Tell every instance to forget cached access; optionally close that user's sockets."""
        await self.publish({"to": "access", "user": user_id, "disconnect": disconnect})

    # ---------- delivering on this instance ----------

    async def _allowed(self, user_id, inbox_id):
        now = time.monotonic()
        cached = self._access.get(user_id)
        if cached is None or cached[0] < now:
            async with self.sessionmaker() as session:
                active, sees_all, ids = await access_of(session, user_id)
            cached = (now + ACCESS_TTL, active, sees_all, ids)
            self._access[user_id] = cached
        _, active, sees_all, ids = cached
        return active and (sees_all or inbox_id in ids)

    @staticmethod
    async def _send(socket, text):
        try:
            await asyncio.wait_for(socket.send_text(text), 5)
            return True
        except Exception:  # gone or too slow: drop it; the client reconnects and catches up
            try:
                await socket.close(code=1011)
            except Exception:
                pass
            return False

    async def deliver(self, message):
        target = message.get("to")
        if target == "access":
            user_id = message.get("user")
            if user_id is None:
                self._access.clear()
            else:
                self._access.pop(user_id, None)
            if message.get("disconnect") and user_id in self.staff:
                for socket in list(self.staff.get(user_id, ())):
                    try:
                        await socket.close(code=4401)
                    except Exception:
                        pass
            return
        text = json.dumps(message["event"], default=str)
        if target == "visitor":
            sockets = list(self.visitors.get(message["conv"], ()))
        elif target == "staff":
            sockets = []
            for user_id, owned in list(self.staff.items()):
                # Checked on every event, so removing access takes effect within ACCESS_TTL at most.
                if await self._allowed(user_id, message["inbox"]):
                    sockets += owned
        elif target == "all":
            sockets = [s for group in (*self.visitors.values(), *self.staff.values()) for s in group]
        else:
            return
        if sockets:
            await asyncio.gather(*(self._send(s, text) for s in sockets))

    # ---------- background tasks ----------

    def start(self):
        self._tasks = [asyncio.create_task(self._listen()), asyncio.create_task(self._presence())]

    async def stop(self):
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _listen(self):
        delay, first = 0.5, True
        while True:
            pubsub = self.redis.pubsub(ignore_subscribe_messages=True)
            try:
                await pubsub.subscribe(CHANNEL)
                self.subscribed.set()
                if not first:
                    log.info("Redis subscription restored; asking clients to resync")
                    await self.deliver({"to": "all", "event": {"type": "resync"}})
                first, delay = False, 0.5
                async for item in pubsub.listen():
                    if item.get("type") == "message":
                        try:
                            await self.deliver(json.loads(item["data"]))
                        except Exception:
                            log.exception("could not deliver event")
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.subscribed.clear()
                first = False
                log.warning("Redis subscription lost (%s); retrying in %.1fs", error, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5)
            finally:
                try:
                    await pubsub.aclose()
                except Exception:
                    pass

    async def _presence(self):
        """Keep 'this agent has a dashboard open' alive in Redis for agents connected here."""
        while True:
            await asyncio.sleep(15)
            try:
                if self.staff:
                    async with self.redis.pipeline() as pipe:
                        for user_id in list(self.staff):
                            pipe.set(f"presence:{user_id}", 1, ex=PRESENCE_TTL)
                        await pipe.execute()
            except RedisError:
                pass
