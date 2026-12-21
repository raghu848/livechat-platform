"""Round-robin fairness through the load balancer: 1,000 new chats across 10 online agents.

    RATE_SESSIONS_PER_MIN=100000 RATE_LOGIN_PER_MIN=100000 docker compose up -d
    python loadtest/fairness.py http://localhost:8000 http://localhost:8001

The brief's target is 100 +/- 2 chats per agent, with no chat assigned twice.
"""
import asyncio
import collections
import sys
import time

import httpx

API = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
ORIGIN = sys.argv[2] if len(sys.argv) > 2 else "http://localhost:8001"
CHATS, AGENTS, CONCURRENCY = 1000, 10, 40


async def main():
    run = hex(int(time.time()))[2:]
    async with httpx.AsyncClient(base_url=API, timeout=60) as c:
        token = (await c.post("/api/login", json={"email": "admin@example.com", "password": "admin12345"})).json()["token"]
        admin = {"Authorization": f"Bearer {token}"}
        box = (await c.post("/api/inboxes", headers=admin, json={
            "name": f"Fairness {run}", "website_url": ORIGIN, "allowed_origins": [ORIGIN]})).json()
        names = {}
        for i in range(AGENTS):
            email = f"fair-{run}-{i}@example.com"
            user = (await c.post("/api/users", headers=admin, json={
                "email": email, "name": f"fair{i}", "password": "fairness-pass", "inbox_ids": [box["id"]],
                "max_open": 100})).json()
            names[user["id"]] = user["name"]
            t = (await c.post("/api/login", json={"email": email, "password": "fairness-pass"})).json()["token"]
            await c.patch("/api/me/status", headers={"Authorization": f"Bearer {t}"}, json={"status": "online"})

        sem = asyncio.Semaphore(CONCURRENCY)
        ids = []

        async def new_chat():
            async with sem:
                r = await c.post("/api/widget/sessions", headers={"Origin": ORIGIN}, json={"key": box["widget_key"]})
                r.raise_for_status()
                ids.append(r.json()["conversation_id"])

        started = time.time()
        await asyncio.gather(*[new_chat() for _ in range(CHATS)])
        took = time.time() - started

        counts, assigned_events = collections.Counter(), collections.Counter()
        for i in range(0, CHATS, 1):
            d = (await c.get(f"/api/conversations/{ids[i]}", headers=admin)).json()
            counts[d["assignee"]] += 1
            assigned_events[sum(e["text"].startswith("Assigned") for e in d["events"])] += 1
        print(f"{CHATS} chats in {took:.1f}s ({CHATS / took:.0f}/s) across {AGENTS} agents")
        print("per agent:", dict(sorted(counts.items(), key=lambda kv: str(kv[0]))))
        print("'Assigned' events per chat:", dict(assigned_events))
        spread = [counts[n] for n in names.values()]
        ok = all(98 <= n <= 102 for n in spread) and set(assigned_events) == {1}
        print("PASS" if ok else "FAIL", f"min {min(spread)} max {max(spread)}")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
