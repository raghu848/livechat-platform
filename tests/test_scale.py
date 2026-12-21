"""Two backend instances sharing PostgreSQL and Redis: delivery, assignment and abuse limits."""
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import ADMIN, headers_for, make_client, sql
from test_assignment import add_agent, assignee
from test_chat import ORIGIN, connect, next_message, say, start_chat
from test_inboxes import make_inbox


@pytest.fixture
def second(client):
    """Another backend instance, like api-2 behind Nginx."""
    with make_client() as c:
        c.portal.call(c.app.state.hub.subscribed.wait)
        for key in ("rate_sessions_per_min", "rate_messages_per_10s", "rate_login_per_min"):
            setattr(c.app.state.settings, key, getattr(client.app.state.settings, key))
        yield c


def test_visitor_on_one_instance_and_agent_on_the_other_both_ways(client, second, admin):
    conv, visitor, token = start_chat(client, make_inbox(client, admin))
    with connect(second, "/ws/staff", admin["Authorization"].split()[1]) as staff_ws, \
            connect(client, "/ws/visitor", token) as visitor_ws:
        say(client, visitor, "from instance 1")
        assert next_message(staff_ws) == "from instance 1"
        assert next_message(visitor_ws) == "from instance 1"  # its own message, echoed
        say(second, admin, "from instance 2", url=f"/api/conversations/{conv}/messages")
        assert next_message(visitor_ws) == "from instance 2"


@pytest.mark.usefixtures("no_rate_limit")
def test_chats_arriving_at_once_on_two_instances_are_shared_exactly(client, second, admin):
    box = make_inbox(client, admin)
    agents = [add_agent(client, admin, n, max_open=100)["id"] for n in ("a", "b", "c")]

    def new_chat(i):
        return start_chat(client if i % 2 else second, box)[0]

    with ThreadPoolExecutor(12) as pool:
        convs = list(pool.map(new_chat, range(60)))
    got = Counter(assignee(client, admin, c) for c in convs)
    assert got == {a: 20 for a in agents}
    rows = sql(client, "SELECT conversation_id, count(*) AS n FROM events WHERE text LIKE 'Assigned%' "
                       "GROUP BY conversation_id HAVING count(*) > 1")
    assert rows == []  # nothing assigned twice


def test_reconnecting_visitor_gets_exactly_what_it_missed(client, admin):
    conv, visitor, _ = start_chat(client, make_inbox(client, admin))
    for text in ("one", "two"):
        say(client, visitor, text)
    seen = client.get("/api/widget/messages", headers=visitor).json()
    assert [m["seq"] for m in seen] == [1, 2]
    # ...connection drops; staff reply meanwhile...
    say(client, admin, "three", url=f"/api/conversations/{conv}/messages")
    missed = client.get("/api/widget/messages?after=2", headers=visitor).json()
    assert [(m["seq"], m["body"]) for m in missed] == [(3, "three")]


def test_message_ids_shown_to_visitors_are_uuids(client, admin):
    _, visitor, _ = start_chat(client, make_inbox(client, admin))
    message = say(client, visitor, "hi").json()
    assert uuid.UUID(message["id"]) and uuid.UUID(message["conversation_id"])


def test_visitor_endpoints_check_origin_on_every_call(client, admin):
    _, visitor, _ = start_chat(client, make_inbox(client, admin))
    evil = {**visitor, "Origin": "http://evil.example"}
    assert client.get("/api/widget/messages", headers=evil).status_code == 403
    body = {"client_msg_id": str(uuid.uuid4()), "body": "x"}
    assert client.post("/api/widget/messages", json=body, headers=evil).status_code == 403


def test_typing_flood_is_throttled_and_socket_closed(client, admin):
    conv, visitor, token = start_chat(client, make_inbox(client, admin))
    with connect(client, "/ws/staff", admin["Authorization"].split()[1]) as staff_ws:
        with connect(client, "/ws/visitor", token) as visitor_ws:
            for _ in range(40):
                visitor_ws.send_json({"type": "typing"})
            say(client, visitor, "done")
            typing = 0
            while (event := staff_ws.receive_json())["type"] != "message":
                typing += event["type"] == "typing"
            assert typing <= 1
            for _ in range(30):
                visitor_ws.send_json({"type": "typing"})
            with pytest.raises(WebSocketDisconnect):
                for _ in range(10):
                    visitor_ws.receive_json()


def test_agents_do_not_get_widget_keys(client, admin, agent):
    box = make_inbox(client, admin)
    me = client.get("/api/me", headers=agent).json()
    client.patch(f"/api/users/{me['id']}", json={"inbox_ids": [box["id"]]}, headers=admin)
    listed = client.get("/api/inboxes", headers=agent).json()[0]
    assert "widget_key" not in listed and "snippet" not in listed and "allowed_origins" not in listed


def test_wrong_passwords_from_one_address_do_not_lock_out_another(client, second):
    for _ in range(5):
        client.post("/api/login", json={**ADMIN, "password": "nope"})
    assert client.post("/api/login", json=ADMIN).status_code == 429
    with make_client(ip="198.51.100.9") as elsewhere:
        assert elsewhere.post("/api/login", json=ADMIN).status_code == 200


def test_deactivating_an_agent_closes_their_live_connection(client, admin):
    sam = add_agent(client, admin, "sam")
    with connect(client, "/ws/staff", sam["headers"]["Authorization"].split()[1]) as ws:
        client.patch(f"/api/users/{sam['id']}", json={"active": False}, headers=admin)
        with pytest.raises(WebSocketDisconnect):
            for _ in range(5):
                ws.receive_json()
    assert client.get("/api/me", headers=sam["headers"]).status_code == 401


def test_two_transfers_at_once_only_one_wins(client, admin):
    box = make_inbox(client, admin)
    conv = start_chat(client, box)[0]
    a = add_agent(client, admin, "a", online=False)
    b = add_agent(client, admin, "b", online=False)

    def transfer(target):
        return client.post(f"/api/conversations/{conv}/assign", json={"user_id": target}, headers=admin).status_code

    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(transfer, (a["id"], b["id"])))
    events = [e["text"] for e in client.get(f"/api/conversations/{conv}", headers=admin).json()["events"]]
    assert len([e for e in events if " the chat to " in e]) == codes.count(200)


def test_staff_login_tokens_and_visitor_tokens_are_not_interchangeable(client, admin):
    _, _, visitor_token = start_chat(client, make_inbox(client, admin))
    assert client.get("/api/me", headers={"Authorization": f"Bearer {visitor_token}"}).status_code == 401
    staff_token = admin["Authorization"].split()[1]
    assert client.get("/api/widget/messages",
                      headers={"Authorization": f"Bearer {staff_token}", **ORIGIN}).status_code == 401


def test_new_admin_can_log_in(client, admin):
    client.post("/api/users", headers=admin,
                json={"email": "boss@x.com", "name": "Boss", "password": "password123", "role": "admin"})
    assert headers_for(client, {"email": "boss@x.com", "password": "password123"})


def test_chat_keeps_working_on_one_instance_while_redis_is_down(client, admin):
    """Publishing falls back to this instance's own sockets and rate limits fail open."""
    from redis.exceptions import ConnectionError as RedisDown

    conv, visitor, token = start_chat(client, make_inbox(client, admin))
    redis = client.app.state.redis

    async def down(*args, **kwargs):
        raise RedisDown("redis is restarting")

    real_publish, real_pipeline = redis.publish, redis.pipeline
    with connect(client, "/ws/visitor", token) as visitor_ws:
        redis.publish = down
        redis.pipeline = lambda *a, **k: (_ for _ in ()).throw(RedisDown("redis is restarting"))
        try:
            assert say(client, admin, "still here", url=f"/api/conversations/{conv}/messages").status_code == 201
            assert next_message(visitor_ws) == "still here"
            assert say(client, visitor, "me too").status_code == 201
        finally:
            redis.publish, redis.pipeline = real_publish, real_pipeline
