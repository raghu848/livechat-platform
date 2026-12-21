from collections import Counter

import pytest

from conftest import headers_for
from test_chat import say, start_chat
from test_inboxes import make_inbox


pytestmark = pytest.mark.usefixtures("no_rate_limit")


def add_agent(client, admin, name, online=True, **extra):
    body = {"email": f"{name}@example.com", "name": name, "password": "password123", "all_inboxes": True, **extra}
    user = client.post("/api/users", json=body, headers=admin).json()
    user["headers"] = headers_for(client, {"email": body["email"], "password": body["password"]})
    if online:
        set_status(client, user["headers"], "online")
    return user


def set_status(client, headers, status):
    assert client.patch("/api/me/status", json={"status": status}, headers=headers).status_code == 200


def detail(client, admin, conv):
    return client.get(f"/api/conversations/{conv}", headers=admin).json()


def events(client, admin, conv):
    return [e["text"] for e in detail(client, admin, conv)["events"]]


def assignee(client, admin, conv):
    return detail(client, admin, conv)["assignee_id"]


def test_30_chats_across_3_agents_is_10_each(client, admin):
    box = make_inbox(client, admin)
    ids = [add_agent(client, admin, n, max_open=50)["id"] for n in ("a", "b", "c")]
    got = Counter(assignee(client, admin, start_chat(client, box)[0]) for _ in range(30))
    assert got == {i: 10 for i in ids}


def test_offline_busy_no_access_and_full_agents_are_skipped(client, admin):
    box, other = make_inbox(client, admin), make_inbox(client, admin, name="Other")
    add_agent(client, admin, "offline", online=False)
    busy = add_agent(client, admin, "busy")
    set_status(client, busy["headers"], "busy")
    add_agent(client, admin, "outsider", all_inboxes=False, inbox_ids=[other["id"]])
    one = add_agent(client, admin, "one", max_open=1)
    first, second = start_chat(client, box)[0], start_chat(client, box)[0]
    assert assignee(client, admin, first) == one["id"]
    assert assignee(client, admin, second) is None


def test_queued_chat_is_assigned_when_an_agent_comes_online(client, admin):
    conv = start_chat(client, make_inbox(client, admin))[0]
    assert assignee(client, admin, conv) is None
    sam = add_agent(client, admin, "sam")
    assert assignee(client, admin, conv) == sam["id"]


def test_auto_assign_off_leaves_chat_unassigned(client, admin):
    box = make_inbox(client, admin, auto_assign=False)
    add_agent(client, admin, "sam")
    assert assignee(client, admin, start_chat(client, box)[0]) is None


def test_resolving_frees_a_slot_for_the_next_chat(client, admin):
    box = make_inbox(client, admin)
    sam = add_agent(client, admin, "sam", max_open=1)
    first, second = start_chat(client, box)[0], start_chat(client, box)[0]
    client.post(f"/api/conversations/{first}/status", json={"status": "resolved"}, headers=sam["headers"])
    assert assignee(client, admin, second) == sam["id"]


def test_transfer_to_agent_and_admin_is_recorded(client, admin):
    box = make_inbox(client, admin)
    sam, kim = add_agent(client, admin, "sam"), add_agent(client, admin, "kim", online=False)
    conv = start_chat(client, box)[0]
    url = f"/api/conversations/{conv}/assign"
    r = client.post(url, json={"user_id": kim["id"], "note": "Billing question"}, headers=sam["headers"])
    assert r.status_code == 200 and assignee(client, admin, conv) == kim["id"]
    client.post(url, json={"user_id": 1}, headers=kim["headers"])
    assert assignee(client, admin, conv) == 1
    assert "sam transferred the chat to kim. Note: Billing question" in events(client, admin, conv)
    assert "kim transferred the chat to Admin" in events(client, admin, conv)


def test_first_manual_assignment_says_assigned(client, admin):
    conv = start_chat(client, make_inbox(client, admin, auto_assign=False))[0]
    kim = add_agent(client, admin, "kim", online=False)
    client.post(f"/api/conversations/{conv}/assign", json={"user_id": kim["id"]}, headers=admin)
    assert events(client, admin, conv) == ["Admin assigned the chat to kim"]


def test_transfer_to_someone_without_access_or_deactivated_is_refused(client, admin):
    box, other = make_inbox(client, admin), make_inbox(client, admin, name="Other")
    outsider = add_agent(client, admin, "out", all_inboxes=False, inbox_ids=[other["id"]])
    gone = add_agent(client, admin, "gone", online=False)
    client.patch(f"/api/users/{gone['id']}", json={"active": False}, headers=admin)
    conv = start_chat(client, box)[0]
    for target in (outsider["id"], gone["id"], 999):
        r = client.post(f"/api/conversations/{conv}/assign", json={"user_id": target}, headers=admin)
        assert r.status_code == 400, target


def test_resolve_and_reopen_record_one_event_each(client, admin):
    conv, visitor, _ = start_chat(client, make_inbox(client, admin))
    url = f"/api/conversations/{conv}/status"
    for status in ("resolved", "resolved", "open", "open"):
        client.post(url, json={"status": status}, headers=admin)
    assert events(client, admin, conv) == ["Admin resolved the chat", "Admin reopened the chat"]


def test_visitor_message_reopens_a_resolved_chat(client, admin):
    conv, visitor, _ = start_chat(client, make_inbox(client, admin))
    client.post(f"/api/conversations/{conv}/status", json={"status": "resolved"}, headers=admin)
    say(client, visitor, "one more thing")
    assert detail(client, admin, conv)["status"] == "open"


def test_replying_event_once_per_change_and_hidden_from_visitor(client, admin):
    conv, visitor, _ = start_chat(client, make_inbox(client, admin))
    sam = add_agent(client, admin, "sam", online=False)
    url = f"/api/conversations/{conv}/messages"
    for who, text in ((admin, "a"), (admin, "b"), (sam["headers"], "c")):
        say(client, who, text, url=url)
    assert events(client, admin, conv) == ["Admin started replying", "sam started replying"]
    seen = client.get("/api/widget/messages", headers=visitor).json()
    assert [m["body"] for m in seen] == ["a", "b", "c"]
    assert client.get(f"/api/conversations/{conv}", headers=visitor).status_code == 401


def test_chats_of_a_deactivated_agent_move_to_someone_else(client, admin):
    box = make_inbox(client, admin)
    sam = add_agent(client, admin, "sam")
    conv = start_chat(client, box)[0]
    kim = add_agent(client, admin, "kim")
    client.patch(f"/api/users/{sam['id']}", json={"active": False}, headers=admin)
    assert assignee(client, admin, conv) == kim["id"]


def test_list_filters(client, admin):
    box = make_inbox(client, admin)
    sam = add_agent(client, admin, "sam", max_open=1)
    mine, waiting = start_chat(client, box)[0], start_chat(client, box)[0]

    def ids(query):
        return [c["id"] for c in client.get(f"/api/conversations?{query}", headers=sam["headers"]).json()]

    assert ids("scope=mine") == [mine]
    assert ids("scope=unassigned") == [waiting]
    assert set(ids("scope=all")) == {mine, waiting}
    assert ids("status=resolved") == []
    assert ids(f"inbox_id={box['id'] + 1}") == []
