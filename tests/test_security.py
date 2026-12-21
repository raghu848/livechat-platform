"""Things an attacker might try."""
import uuid

from conftest import ADMIN
from test_chat import ORIGIN, start_chat
from test_inboxes import make_inbox

HUGE = 10 ** 30


def test_api_sends_protective_headers(client):
    headers = client.get("/health").headers
    assert "script-src 'self'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert headers["x-content-type-options"] == "nosniff"


def test_oversized_request_is_refused(client):
    r = client.post("/api/login", content=b"x" * 100_000, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_many_logins_from_one_address_are_slowed(client):
    codes = [client.post("/api/login", json={"email": f"{i}@x.com", "password": "no"}).status_code for i in range(25)]
    assert codes[0] == 401 and codes[-1] == 429


def test_too_many_form_answers_refused(client, admin):
    box = make_inbox(client, admin)
    answers = {str(i): "x" for i in range(50)}
    r = client.post("/api/widget/sessions", json={"key": box["widget_key"], "answers": answers}, headers=ORIGIN)
    assert r.status_code == 422


def test_absurd_numbers_and_broken_text_do_not_crash_the_server(client, admin):
    _, visitor, _ = start_chat(client, make_inbox(client, admin))
    assert client.get(f"/api/widget/messages?after={HUGE}", headers=visitor).status_code == 422
    assert client.patch(f"/api/inboxes/{HUGE}", json={"name": "x"}, headers=admin).status_code == 422
    broken = '{"client_msg_id": "%s", "body": "\\ud800"}' % uuid.uuid4()
    r = client.post("/api/widget/messages", content=broken, headers={**visitor, "Content-Type": "application/json"})
    assert r.status_code in (400, 422)


def test_sql_in_input_is_just_text(client, admin):
    attack = {"email": "' OR 1=1 --", "password": ADMIN["password"]}
    assert client.post("/api/login", json=attack).status_code == 401
    box = make_inbox(client, admin, name="x'); DROP TABLE users; --")
    assert box["name"].startswith("x')")
    assert client.get("/api/users", headers=admin).status_code == 200


def test_agent_cannot_give_itself_admin_through_status(client, agent):
    client.patch("/api/me/status", json={"status": "online", "role": "admin"}, headers=agent)
    assert client.get("/api/me", headers=agent).json()["role"] == "agent"


def test_password_change_ends_existing_logins(client, admin):
    r = client.post("/api/users", headers=admin, json={"email": "s@x.com", "name": "S", "password": "password123"})
    token = client.post("/api/login", json={"email": "s@x.com", "password": "password123"}).json()["token"]
    old = {"Authorization": f"Bearer {token}"}
    client.patch(f"/api/users/{r.json()['id']}", json={"password": "another-pass-9"}, headers=admin)
    assert client.get("/api/me", headers=old).status_code == 401


def test_unexpected_error_is_a_clean_500_not_a_dropped_connection(client):
    """Behind Nginx a dropped keep-alive connection turns into 502s for other users' requests."""
    def boom():
        raise RuntimeError("bug")
    client.app.add_api_route("/api/boom", boom)
    r = client.get("/api/boom")
    assert r.status_code == 500 and r.json() == {"detail": "Internal error"}
    assert r.headers["x-content-type-options"] == "nosniff"
