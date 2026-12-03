import pytest
from fastapi.testclient import TestClient

from app import config, db


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "api.db")
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-v1-" + "a" * 64)
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def login(client):
    response = client.post(
        "/api/session",
        data={"email": "demo@lumen.shop", "name": "Demo Customer"},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_login_sets_cookie_and_chat_page(client):
    login(client)
    page = client.get("/")
    assert page.status_code == 200
    assert "TKT-1001" in page.text
    assert "Ava" in page.text


def test_admin_requires_auth(client):
    assert client.get("/admin").status_code == 401
    assert client.get("/admin", auth=("admin", "admin")).status_code == 200


def test_chat_streams_tokens(client, monkeypatch):
    from app import main

    async def fake_agent(customer_id, message, forced_note=None):
        yield {"type": "token", "text": "Hello from Ava."}
        yield {"type": "done", "message_id": 1}

    monkeypatch.setattr(main, "run_agent", fake_agent)
    login(client)

    with client.stream("POST", "/api/chat", json={"message": "Hi"}) as response:
        body = "".join(response.iter_text())

    assert "Hello from Ava." in body
    assert '"type": "done"' in body


def test_chat_precheck_escalates_and_streams(client, monkeypatch):
    from app import main

    async def fake_agent(customer_id, message, forced_note=None):
        assert forced_note and "already escalated" in forced_note
        yield {"type": "token", "text": "A specialist has this."}
        yield {"type": "done", "message_id": 2}

    monkeypatch.setattr(main, "run_agent", fake_agent)
    login(client)

    with client.stream(
        "POST", "/api/chat", json={"message": "I want to talk to a human"}
    ) as response:
        body = "".join(response.iter_text())

    assert "Escalated to a human" in body
    assert "A specialist has this." in body

    with db.db() as connection:
        ticket = connection.execute(
            "SELECT status, priority, handoff_summary FROM tickets"
            " WHERE customer_id = 1 AND status = 'escalated' ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
    assert ticket["priority"] == "high"
    assert "human" in ticket["handoff_summary"].lower()


def test_feedback_only_for_own_messages(client):
    login(client)
    with db.db() as connection:
        message_id = db.save_message(connection, 1, "assistant", "Test reply.")

    response = client.post("/api/feedback", json={"message_id": message_id, "rating": 1})
    assert response.status_code == 200
    assert client.post("/api/feedback", json={"message_id": message_id, "rating": 5}).status_code == 400
