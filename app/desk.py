"""The human side of a ticket: a specialist answers in the customer's chat.

A reply takes the chat over. From then on the customer's messages go to the
desk and Ava stays silent, until the ticket is resolved or closed.
"""

import sqlite3

from .db import ACTIVE_STATUSES, add_event, now, save_message


def held_ticket(conn: sqlite3.Connection, customer_id: int) -> sqlite3.Row | None:
    """The ticket a specialist is answering in this customer's chat, if there is one."""
    return conn.execute(
        "SELECT * FROM tickets WHERE customer_id = ? AND handled_by IS NOT NULL"
        " ORDER BY updated_at DESC LIMIT 1",
        (customer_id,),
    ).fetchone()


def reply(
    conn: sqlite3.Connection, ticket: sqlite3.Row, specialist: str, text: str, resolve: bool = False
) -> None:
    """Answer in the customer's chat and take it over from Ava."""
    save_message(conn, ticket["customer_id"], "specialist", text)
    add_event(conn, ticket["id"], "replied", "Answered in the customer's chat.", actor=specialist)
    conn.execute("UPDATE tickets SET handled_by = ? WHERE id = ?", (specialist, ticket["id"]))
    set_status(conn, ticket, "resolved" if resolve else "waiting_on_customer", specialist)


def set_status(conn: sqlite3.Connection, ticket: sqlite3.Row, status: str, specialist: str) -> None:
    """Change the status. A resolved or closed ticket hands the chat back to Ava."""
    conn.execute(
        "UPDATE tickets SET status = ?, updated_at = ? WHERE id = ?", (status, now(), ticket["id"])
    )
    if status not in ACTIVE_STATUSES:
        conn.execute("UPDATE tickets SET handled_by = NULL WHERE id = ?", (ticket["id"],))
    if status != ticket["status"]:
        add_event(
            conn, ticket["id"], "updated", f"Status: {status.replace('_', ' ')}.", actor=specialist
        )


def customer_message(conn: sqlite3.Connection, ticket: sqlite3.Row, text: str) -> None:
    """Pass a customer's message to the specialist and put the ticket back on top of the queue."""
    save_message(conn, ticket["customer_id"], "user", text)
    if ticket["status"] != "escalated":
        add_event(conn, ticket["id"], "answered", "The customer wrote back in the chat.", actor="customer")
    conn.execute(
        "UPDATE tickets SET status = 'escalated', updated_at = ? WHERE id = ?", (now(), ticket["id"])
    )
