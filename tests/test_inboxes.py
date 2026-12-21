INBOX = {"name": "Shop", "website_url": "http://localhost:8000", "allowed_origins": ["http://localhost:8000"]}


def make_inbox(client, admin, **extra):
    r = client.post("/api/inboxes", json={**INBOX, **extra}, headers=admin)
    assert r.status_code == 201, r.text
    return r.json()


def test_admin_creates_inbox_with_unique_key_and_snippet(client, admin):
    a, b = make_inbox(client, admin), make_inbox(client, admin, name="Blog")
    assert a["widget_key"] != b["widget_key"]
    assert f'data-widget-key="{a["widget_key"]}"' in a["snippet"]
    assert "/widget.js" in a["snippet"]


def test_admin_edits_and_disables_inbox(client, admin):
    box = make_inbox(client, admin)
    r = client.patch(f"/api/inboxes/{box['id']}", json={"greeting": "Hi!", "enabled": False}, headers=admin)
    assert (r.json()["greeting"], r.json()["enabled"], r.json()["name"]) == ("Hi!", False, "Shop")
    assert r.json()["widget_key"] == box["widget_key"]


def test_agent_cannot_create_or_edit_inbox(client, admin, agent):
    box = make_inbox(client, admin)
    assert client.post("/api/inboxes", json=INBOX, headers=agent).status_code == 403
    assert client.patch(f"/api/inboxes/{box['id']}", json={"name": "x"}, headers=agent).status_code == 403


def test_bad_origin_and_colour_rejected(client, admin):
    for bad in ({"allowed_origins": ["*"]}, {"allowed_origins": ["http://a.com/path"]}, {"theme_color": "red"}):
        assert client.post("/api/inboxes", json={**INBOX, **bad}, headers=admin).status_code == 422


def test_form_fields_keep_their_order_and_ids(client, admin):
    box = make_inbox(client, admin)
    fields = [
        {"label": "Name", "type": "text", "required": True},
        {"label": "Plan", "type": "dropdown", "options": ["Free", "Paid"]},
    ]
    url = f"/api/inboxes/{box['id']}"
    saved = client.patch(url, json={"form": fields, "prechat_enabled": True}, headers=admin).json()["form"]
    swapped = client.patch(url, json={"form": saved[::-1]}, headers=admin).json()["form"]
    assert [f["label"] for f in swapped] == ["Plan", "Name"]
    assert [f["id"] for f in swapped] == [saved[1]["id"], saved[0]["id"]]


def test_dropdown_without_options_rejected(client, admin):
    box = make_inbox(client, admin)
    r = client.patch(f"/api/inboxes/{box['id']}", json={"form": [{"label": "P", "type": "dropdown"}]}, headers=admin)
    assert r.status_code == 422
