from app.db import create_customer
from app.tools import (
    create_ticket,
    dispatch,
    escalate,
    get_ticket,
    list_tickets,
    lookup_order,
    search_policy,
    update_ticket,
)


def test_create_ticket_returns_id_and_event(conn, customer):
    result = create_ticket(
        conn,
        customer["id"],
        title="Return the scuffed boots",
        description="Boots arrived scuffed, wants a refund.",
        category="refund",
        priority="high",
    )
    ticket = result["ticket"]
    assert ticket["id"] == "TKT-1003"
    assert ticket["status"] == "open"
    assert ticket["events"][0]["kind"] == "created"


def test_create_ticket_is_idempotent_for_same_title(conn, customer):
    first = create_ticket(conn, customer["id"], "Broken zipper", "Zipper snapped.", "damaged_item", "normal")
    second = create_ticket(conn, customer["id"], "Broken zipper", "Zipper snapped again.", "damaged_item", "normal")
    assert second["already_open"] is True
    assert second["ticket"]["id"] == first["ticket"]["id"]


def test_get_ticket_rejects_other_customers(conn, customer):
    other = create_customer(conn, "other@example.com", "Other")
    result = create_ticket(conn, other["id"], "Private issue", "Not yours.", "other", "low")
    ticket_id = result["ticket"]["id"]
    assert "error" in get_ticket(conn, customer["id"], ticket_id)
    assert "error" in update_ticket(conn, customer["id"], ticket_id, status="resolved")


def test_update_ticket_writes_note_and_status(conn, customer):
    ticket_id = create_ticket(conn, customer["id"], "Cancel order", "Wants to cancel.", "other", "normal")["ticket"]["id"]
    result = update_ticket(
        conn, customer["id"], ticket_id, status="in_progress", note="Asked warehouse to hold the parcel."
    )
    ticket = result["ticket"]
    assert ticket["status"] == "in_progress"
    assert ticket["events"][-1]["body"] == "Asked warehouse to hold the parcel."
    assert any(event["kind"] == "updated" for event in ticket["events"])


def test_update_ticket_rejects_invalid_values(conn, customer):
    ticket_id = create_ticket(conn, customer["id"], "Odd request", "Details.", "other", "normal")["ticket"]["id"]
    result = update_ticket(conn, customer["id"], ticket_id, status="banana")
    assert "error" in result


def test_update_ticket_cannot_fake_an_escalation(conn, customer):
    ticket_id = create_ticket(conn, customer["id"], "Sneaky", "Details.", "other", "normal")["ticket"]["id"]
    result = update_ticket(conn, customer["id"], ticket_id, status="escalated")
    assert "escalate tool" in result["error"]


def test_escalate_sets_status_and_summary(conn, customer):
    ticket_id = create_ticket(conn, customer["id"], "Angry customer", "Wants a manager.", "other", "low")["ticket"]["id"]
    result = escalate(conn, customer["id"], ticket_id, "Customer asked for a human", "Customer wants a manager about a late parcel.")
    ticket = result["ticket"]
    assert ticket["status"] == "escalated"
    assert ticket["priority"] == "high"
    assert result["queued"] is True
    assert "late parcel" in ticket["handoff_summary"]


def test_escalate_twice_keeps_one_handoff(conn, customer):
    ticket_id = create_ticket(conn, customer["id"], "Repeat escalation", "Wants a person.", "other", "high")["ticket"]["id"]
    escalate(conn, customer["id"], ticket_id, "Customer asked for a human", "First summary.")
    second = escalate(conn, customer["id"], ticket_id, "Customer asked for a human", "Second summary.")
    assert second["already_escalated"] is True
    assert second["ticket"]["handoff_summary"] == "First summary."


def test_search_policy_finds_refund_rules(conn):
    result = search_policy(conn, "refund damaged item")
    assert result["results"]
    assert any("Refund" in item["title"] for item in result["results"])


def test_search_policy_returns_empty_for_unknown_topic(conn):
    assert search_policy(conn, "zebra sponsorship")["results"] == []


def test_dispatch_routes_customer_less_tools(conn, customer):
    result = dispatch(customer["id"], "search_policy", {"query": "return policy"})
    assert result["results"]
    assert dispatch(customer["id"], "lookup_order", {"order_id": "LMN-10428"})["order"]["order_id"] == "LMN-10428"


def test_lookup_order_by_id(conn, customer):
    result = lookup_order(conn, customer["id"], "LMN-10428")
    assert result["order"]["status"] == "In transit"
    assert result["order"]["total"] == "$128.00"


def test_lookup_order_scoped_to_customer(conn, customer):
    assert "error" in lookup_order(conn, customer["id"], "LMN-10455")


def test_list_tickets_returns_seeded_tickets(conn, customer):
    result = list_tickets(conn, customer["id"])
    ids = {ticket["id"] for ticket in result["tickets"]}
    assert {"TKT-1001", "TKT-1002"} <= ids
