from conftest import ADMIN, AGENT, sql


def token(client, who):
    return client.post("/api/login", json=who).json()["token"]


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def test_admin_and_agent_can_log_in(client):
    for who, role in ((ADMIN, "admin"), (AGENT, "agent")):
        r = client.post("/api/login", json=who)
        assert r.status_code == 200
        me = client.get("/api/me", headers=auth(r.json()["token"]))
        assert me.json()["role"] == role


def test_wrong_password_rejected(client):
    r = client.post("/api/login", json={**ADMIN, "password": "nope"})
    assert r.status_code == 401


def test_locked_after_five_failures(client):
    for _ in range(5):
        client.post("/api/login", json={**ADMIN, "password": "nope"})
    assert client.post("/api/login", json=ADMIN).status_code == 429


def test_me_requires_valid_token(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=auth("garbage")).status_code == 401


def test_agent_cannot_use_admin_endpoint(client):
    assert client.get("/api/users", headers=auth(token(client, AGENT))).status_code == 403
    assert client.get("/api/users", headers=auth(token(client, ADMIN))).status_code == 200


def test_passwords_are_not_stored_in_plain_text(client):
    rows = sql(client, "SELECT password_hash FROM users")
    assert rows and all(r["password_hash"].startswith("$argon2") for r in rows)
