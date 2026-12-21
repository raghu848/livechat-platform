from conftest import headers_for
from test_inboxes import make_inbox

NEW = {"email": "Sam@Example.com", "name": "Sam", "password": "samsecret1"}


def add(client, admin, **extra):
    r = client.post("/api/users", json={**NEW, **extra}, headers=admin)
    assert r.status_code == 201, r.text
    return r.json()


def visible(client, who):
    return [i["name"] for i in client.get("/api/inboxes", headers=who).json()]


def test_new_agent_sees_only_assigned_inboxes(client, admin):
    shop, _ = make_inbox(client, admin), make_inbox(client, admin, name="Blog")
    add(client, admin, inbox_ids=[shop["id"]])
    sam = headers_for(client, {"email": "sam@example.com", "password": "samsecret1"})
    assert visible(client, sam) == ["Shop"]


def test_all_inbox_access_sees_every_inbox(client, admin):
    make_inbox(client, admin), make_inbox(client, admin, name="Blog")
    add(client, admin, all_inboxes=True)
    sam = headers_for(client, {"email": "sam@example.com", "password": "samsecret1"})
    assert visible(client, sam) == ["Shop", "Blog"]


def test_duplicate_email_rejected(client, admin):
    add(client, admin)
    assert client.post("/api/users", json=NEW, headers=admin).status_code == 409


def test_deactivated_agent_is_logged_out(client, admin):
    user = add(client, admin)
    sam = headers_for(client, {"email": "sam@example.com", "password": "samsecret1"})
    client.patch(f"/api/users/{user['id']}", json={"active": False}, headers=admin)
    assert client.get("/api/me", headers=sam).status_code == 401


def test_delete_agent(client, admin):
    user = add(client, admin)
    assert client.delete(f"/api/users/{user['id']}", headers=admin).status_code == 204
    assert "sam@example.com" not in [u["email"] for u in client.get("/api/users", headers=admin).json()]


def test_admin_cannot_delete_or_deactivate_self(client, admin):
    me = client.get("/api/me", headers=admin).json()["id"]
    assert client.delete(f"/api/users/{me}", headers=admin).status_code == 400
    assert client.patch(f"/api/users/{me}", json={"active": False}, headers=admin).status_code == 400


def test_agent_cannot_manage_users(client, agent):
    assert client.post("/api/users", json={**NEW, "role": "admin"}, headers=agent).status_code == 403
    assert client.patch("/api/users/2", json={"role": "admin"}, headers=agent).status_code == 403
