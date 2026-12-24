"""A specialist takes a chat over from Ava, answers in it and hands it back."""

import sqlite3

import pytest

from app import agent, config, db, main, tools
from test_agent_flow import FakeClient, text_chunk

ADMIN = (config.ADMIN_USER, config.ADMIN_PASSWORD)


@pytest.fixture()
def client(chat_client):
    chat_client.post("/api/session", data={"email": "demo@lumen.shop"})
    return chat_client


@pytest.fixture()
def ava(monkeypatch):
    """Ava with a scripted model that answers every message with the same sentence."""
    fake = FakeClient([[text_chunk("Ava here.")] for _ in range(5)])
    monkeypatch.setattr(agent, "client", lambda: fake)
    return fake


def say(client, message):
    with client.stream("POST", "/api/chat", json={"message": message}) as response:
        return "".join(response.iter_text())


def reply(client, message="Sam here, I will sort this out.", ticket="TKT-1002", **extra):
    return client.post(
        f"/admin/tickets/{ticket}/reply",
        data={"message": message, **extra.pop("form", {})},
        auth=ADMIN,
        follow_redirects=False,
        **extra,
    )


def ticket(ticket_id="TKT-1002"):
    with db.db() as conn:
        return conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()


def test_reply_reaches_the_customer(client):
    assert reply(client).status_code == 303
    news = client.get("/api/messages").json()
    assert [m["content"] for m in news["messages"]] == ["Sam here, I will sort this out."]
    assert news["specialist"] is True
    assert ticket()["status"] == "waiting_on_customer"
    assert ticket()["handled_by"] == ADMIN[0]

    seen = news["messages"][0]["id"]
    assert client.get("/api/messages", params={"after": seen}).json()["messages"] == []


def test_customer_talks_to_the_specialist_and_not_to_the_model(client, ava):
    reply(client)
    body = say(client, "The left toe is scuffed.")
    assert "Sent to your specialist" in body
    assert "Ava here." not in body
    assert ava.requests == []
    assert ticket()["status"] == "escalated"
    assert "The left toe is scuffed." in client.get("/admin/tickets/TKT-1002", auth=ADMIN).text


def test_resolving_hands_the_chat_back_to_ava(client, ava):
    reply(client)
    reply(client, "Refund approved.", form={"resolve": "true"})
    assert ticket()["status"] == "resolved"
    assert ticket()["handled_by"] is None
    assert client.get("/api/messages").json()["specialist"] is False

    assert "Ava here." in say(client, "Thanks, and another question")
    told = [m["content"] for m in ava.requests[0]["messages"] if m["role"] == "assistant"]
    assert "[Human specialist] Refund approved." in told


def test_status_can_change_without_a_reply(client, ava):
    change = {"auth": ADMIN, "follow_redirects": False}
    url = "/admin/tickets/TKT-1002/status"
    assert client.post(url, data={"status": "in_progress"}, **change).status_code == 303
    assert ticket()["status"] == "in_progress"
    assert "Ava here." in say(client, "Hello")
    assert client.post(url, data={"status": "banana"}, **change).status_code == 400


def test_another_customer_sees_nothing_of_it(client):
    reply(client)
    client.post("/api/session", data={"email": "alex@example.com"})
    assert client.get("/api/messages").json() == {"messages": [], "specialist": False}
    assert "Sam here" not in client.get("/").text


def test_only_the_desk_can_reply(client):
    url = "/admin/tickets/TKT-1002/reply"
    assert client.post(url, data={"message": "Hi"}).status_code == 401
    # A page on another website makes the browser send the request with the desk's password.
    assert reply(client, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert reply(client, headers={"origin": "https://elsewhere.example"}).status_code == 403
    assert reply(client, headers={"origin": "http://testserver"}).status_code == 303


def test_empty_reply_and_unknown_ticket(client):
    assert reply(client, "   ").status_code == 400
    assert reply(client, ticket="TKT-9999").status_code == 404
    assert client.get("/api/messages").json()["messages"] == []


def test_the_chat_survives_a_reload(client, ava):
    say(client, "Hello <b>there</b>")
    page = client.get("/").text
    assert "Hello &lt;b&gt;there&lt;/b&gt;" in page
    assert "Ava here." in page


def test_a_legal_threat_makes_an_existing_ticket_urgent(client, ava):
    assert ticket()["priority"] == "high"
    say(client, "My lawyer will do a chargeback")
    say(client, "Can I speak to a human?")
    with db.db() as conn:
        rows = conn.execute("SELECT priority FROM tickets WHERE status = 'escalated'").fetchall()
    assert "urgent" in {row["priority"] for row in rows}


def test_a_later_escalation_never_lowers_the_priority(conn, customer):
    tools.escalate(conn, customer["id"], "TKT-1002", "Legal threat", "Summary.", "urgent")
    after = tools.escalate(conn, customer["id"], "TKT-1002", "Wants a person", "Summary.")
    assert after["ticket"]["priority"] == "urgent"


def test_the_matching_ticket_is_handed_over(client, ava):
    # The hoodie ticket TKT-1001 is newer, but this is about the refund.
    assert "TKT-1002" in say(client, "I want my refund of $189 now")
    assert ticket("TKT-1001")["status"] == "in_progress"


def test_a_request_outside_support_gets_its_own_ticket(client, ava):
    assert "TKT-1003" in say(client, "Can you sponsor our hiking club?")
    assert ticket("TKT-1001")["status"] == "in_progress"


@pytest.mark.parametrize("key", ["", "sk-or-v1-" + "a" * 64])
def test_a_human_is_reached_even_without_the_model(client, monkeypatch, key):
    def broken():
        raise RuntimeError("The model is down")

    monkeypatch.setattr(config, "OPENROUTER_API_KEY", key)
    monkeypatch.setattr(agent, "client", broken)
    body = say(client, "I want to talk to a human")
    assert "I have passed this to a specialist. Your ticket is TKT-1001" in body
    assert "went wrong" not in body and "not configured" not in body
    assert ticket("TKT-1001")["status"] == "escalated"


def test_an_older_database_gets_the_new_column(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "old.db")
    db.init_db()
    old = sqlite3.connect(config.DB_PATH)
    old.execute("ALTER TABLE tickets DROP COLUMN handled_by")
    old.commit()
    old.close()

    db.init_db()
    assert ticket()["handled_by"] is None
    assert main.admin_rows(None, None, None)
