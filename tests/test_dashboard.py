from test_chat import ORIGIN, say, start_chat
from test_inboxes import make_inbox


def unread(client, headers, conv):
    return [c for c in client.get("/api/conversations", headers=headers).json() if c["id"] == conv][0]["unread"]


def test_unread_counts_are_kept_per_staff_member(client, admin, agent):
    box = make_inbox(client, admin)
    conv, visitor, _ = start_chat(client, box)
    say(client, visitor, "one")
    say(client, visitor, "two")
    assert unread(client, admin, conv) == 2
    client.get(f"/api/conversations/{conv}/messages", headers=admin)  # opening the chat reads it
    assert unread(client, admin, conv) == 0
    say(client, visitor, "three")
    assert unread(client, admin, conv) == 1
    assert client.post(f"/api/conversations/{conv}/read", headers=admin).status_code == 204
    assert unread(client, admin, conv) == 0
    # The agent has no access to this inbox, so cannot mark it read either.
    assert client.post(f"/api/conversations/{conv}/read", headers=agent).status_code == 403


def test_staff_replies_are_not_counted_as_unread(client, admin):
    conv, visitor, _ = start_chat(client, make_inbox(client, admin))
    say(client, admin, "hello", url=f"/api/conversations/{conv}/messages")
    assert unread(client, admin, conv) == 0


def test_visitor_details_are_shown_to_staff(client, admin):
    box = make_inbox(client, admin)
    r = client.post("/api/widget/sessions", json={"key": box["widget_key"], "page": "http://localhost:8000/pricing"},
                    headers={**ORIGIN, "User-Agent": "TestBrowser/1.0"})
    conv = r.json()["conversation_id"]
    visitor = client.get(f"/api/conversations/{conv}", headers=admin).json()["visitor"]
    assert visitor["page"] == "http://localhost:8000/pricing"
    assert visitor["browser"] == "TestBrowser/1.0"
    assert visitor["started"] > 0


def test_unread_counts_with_many_chats_read_by_several_people(client, admin, agent):
    """Regression: the unread subquery once returned several rows and the list failed with 500."""
    box = make_inbox(client, admin)
    me = client.get("/api/me", headers=agent).json()
    client.patch(f"/api/users/{me['id']}", json={"inbox_ids": [box["id"]]}, headers=admin)
    convs = []
    for text in ("a", "b", "c"):
        conv, visitor, _ = start_chat(client, box)
        say(client, visitor, text)
        convs.append(conv)
        for who in (admin, agent):
            client.get(f"/api/conversations/{conv}/messages", headers=who)
    say(client, start_chat(client, box)[1], "new")
    for who in (admin, agent):
        listed = client.get("/api/conversations", headers=who)
        assert listed.status_code == 200
        assert sorted(c["unread"] for c in listed.json()) == [0, 0, 0, 1]
