import uuid
from contextlib import contextmanager

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import AGENT
from test_inboxes import make_inbox

ORIGIN = {"Origin": "http://localhost:8000"}
EVIL = {"Origin": "http://evil.example"}
FORM = [
    {"label": "Name", "type": "text", "required": True},
    {"label": "Email", "type": "email"},
    {"label": "Plan", "type": "dropdown", "options": ["Free", "Paid"]},
]


def start_chat(client, box, answers=None):
    r = client.post("/api/widget/sessions", json={"key": box["widget_key"], "answers": answers or {}}, headers=ORIGIN)
    assert r.status_code == 201, r.text
    data = r.json()
    return data["conversation_id"], {"Authorization": f"Bearer {data['token']}", **ORIGIN}, data["token"]


def say(client, headers, body, msg_id=None, url="/api/widget/messages"):
    return client.post(url, json={"client_msg_id": msg_id or str(uuid.uuid4()), "body": body}, headers=headers)


def bodies(client, headers, url="/api/widget/messages"):
    return [m["body"] for m in client.get(url, headers=headers).json()]


def test_config_only_from_allowed_origin(client, admin):
    key = {"key": make_inbox(client, admin)["widget_key"]}
    assert client.post("/api/widget/config", json=key, headers=ORIGIN).status_code == 200
    assert client.post("/api/widget/config", json=key, headers=EVIL).status_code == 403
    assert client.post("/api/widget/config", json=key).status_code == 403


def test_disabled_inbox_cannot_start_chat(client, admin):
    box = make_inbox(client, admin, enabled=False)
    r = client.post("/api/widget/sessions", json={"key": box["widget_key"], "answers": {}}, headers=ORIGIN)
    assert r.status_code == 403


def test_form_answers_validated_on_server(client, admin):
    box = make_inbox(client, admin, prechat_enabled=True, form=FORM)
    name, email, plan = (f["id"] for f in box["form"])
    for bad in ({}, {name: "Jo", email: "nope"}, {name: "Jo", plan: "Gold"}, {name: "Jo", "other": "x"}):
        r = client.post("/api/widget/sessions", json={"key": box["widget_key"], "answers": bad}, headers=ORIGIN)
        assert r.status_code == 422, bad
    conv, _, _ = start_chat(client, box, {name: "<script>x</script>", plan: "Paid"})


def test_staff_sees_answers_and_replies(client, admin):
    box = make_inbox(client, admin, prechat_enabled=True, form=FORM)
    conv, visitor, _ = start_chat(client, box, {box["form"][0]["id"]: "Jo"})
    say(client, visitor, "hello")
    listed = client.get("/api/conversations", headers=admin).json()
    assert listed[0]["answers"] == [{"label": "Name", "type": "text", "value": "Jo"}]
    say(client, admin, "hi Jo", url=f"/api/conversations/{conv}/messages")
    assert bodies(client, visitor) == ["hello", "hi Jo"]


def test_resending_a_message_does_not_duplicate_it(client, admin):
    _, visitor, _ = start_chat(client, make_inbox(client, admin))
    msg_id = str(uuid.uuid4())
    first, again = say(client, visitor, "once", msg_id), say(client, visitor, "once", msg_id)
    assert first.json()["id"] == again.json()["id"]
    assert bodies(client, visitor) == ["once"]


def test_visitors_cannot_see_each_other_or_use_staff_api(client, admin):
    box = make_inbox(client, admin)
    conv_a, a, _ = start_chat(client, box)
    _, b, _ = start_chat(client, box)
    say(client, a, "secret")
    assert bodies(client, b) == []
    assert client.get("/api/conversations", headers=b).status_code == 401
    assert client.get(f"/api/conversations/{conv_a}/messages", headers=b).status_code == 401
    assert client.get("/api/widget/messages", headers=admin).status_code == 401


def test_agent_without_inbox_access_is_refused(client, admin, agent):
    conv, _, _ = start_chat(client, make_inbox(client, admin))
    url = f"/api/conversations/{conv}/messages"
    assert client.get("/api/conversations", headers=agent).json() == []
    assert client.get(url, headers=agent).status_code == 403
    assert say(client, agent, "hi", url=url).status_code == 403


def test_long_or_empty_messages_rejected_and_floods_slowed(client, admin):
    _, visitor, _ = start_chat(client, make_inbox(client, admin))
    assert say(client, visitor, "x" * 2001).status_code == 422
    assert say(client, visitor, "   ").status_code == 422
    codes = [say(client, visitor, "spam").status_code for _ in range(25)]
    assert 429 in codes


@contextmanager
def connect(client, path, token):
    # "with" closes the socket even when an assert fails, so a failing test cannot hang.
    with client.websocket_connect(path, headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        assert ws.receive_json() == {"type": "ready"}
        yield ws


def next_message(ws):
    while (event := ws.receive_json())["type"] != "message":
        pass
    return event["message"]["body"]


def test_messages_arrive_live_both_ways(client, admin):
    conv, visitor, token = start_chat(client, make_inbox(client, admin))
    with connect(client, "/ws/staff", admin["Authorization"].split()[1]) as staff_ws, \
            connect(client, "/ws/visitor", token) as visitor_ws:
        say(client, visitor, "ping")
        assert next_message(staff_ws) == "ping"
        assert next_message(visitor_ws) == "ping"
        say(client, admin, "pong", url=f"/api/conversations/{conv}/messages")
        assert next_message(visitor_ws) == "pong"


def test_agent_gets_no_live_events_from_other_inboxes(client, admin):
    mine, other = make_inbox(client, admin), make_inbox(client, admin, name="Other")
    agent_id = [u for u in client.get("/api/users", headers=admin).json() if u["email"] == AGENT["email"]][0]["id"]
    client.patch(f"/api/users/{agent_id}", json={"inbox_ids": [mine["id"]]}, headers=admin)
    token = client.post("/api/login", json=AGENT).json()["token"]
    with connect(client, "/ws/staff", token) as ws:
        say(client, start_chat(client, other)[1], "not for you")
        say(client, start_chat(client, mine)[1], "for you")
        assert next_message(ws) == "for you"


def test_websocket_refuses_wrong_origin_and_bad_token(client, admin):
    _, _, token = start_chat(client, make_inbox(client, admin))
    for path, tok, headers in (("/ws/visitor", token, EVIL), ("/ws/visitor", "junk", ORIGIN), ("/ws/staff", token, ORIGIN)):
        with client.websocket_connect(path, headers=headers) as ws:
            ws.send_json({"token": tok})
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
