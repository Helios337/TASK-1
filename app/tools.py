import inspect
import json
import re
import sqlite3

from .db import (
    ACTIVE_STATUSES,
    CATEGORIES,
    PRIORITIES,
    STATUSES,
    add_event,
    db,
    next_ticket_id,
    now,
    ticket_payload,
)

"""Tool implementations. Every tool validates ownership and enum values so a
confused model cannot read another customer's ticket or write junk statuses."""

# Escalation has its own tool so a handoff always gets a summary.
MUTABLE_STATUSES = [status for status in STATUSES if status != "escalated"]

SEARCH_STOPWORDS = {
    "what", "your", "you", "the", "and", "for", "with", "have", "does", "how",
    "can", "are", "was", "were", "this", "that", "from", "about", "tell", "please",
    "policy", "item", "items", "want", "need", "would", "could", "should", "there",
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "Open a support ticket. Use this once the issue is clear. Returns the new ticket ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short title, at most 90 characters."},
                    "description": {"type": "string", "description": "What the customer needs, with order IDs and facts."},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "priority": {"type": "string", "enum": PRIORITIES},
                },
                "required": ["title", "description", "category", "priority"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ticket",
            "description": "Look up one of this customer's tickets by ID, including status and notes.",
            "parameters": {
                "type": "object",
                "properties": {"ticket_id": {"type": "string"}},
                "required": ["ticket_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_tickets",
            "description": "List this customer's tickets. Use before asking for a ticket ID.",
            "parameters": {
                "type": "object",
                "properties": {"status": {"type": "string", "enum": STATUSES}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_ticket",
            "description": "Update status, priority or category, or add a note to a ticket.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string"},
                    "status": {"type": "string", "enum": MUTABLE_STATUSES},
                    "priority": {"type": "string", "enum": PRIORITIES},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "note": {"type": "string", "description": "Note to append to the ticket history."},
                },
                "required": ["ticket_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_policy",
            "description": "Search the company policy handbook. Always use this before answering policy questions. If it returns nothing, say you do not know and escalate.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_order",
            "description": "Look up this customer's orders, or one order by ID. Use for status, tracking and item questions.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate",
            "description": "Hand a ticket to a human. Use when the customer asks for a person, is abusive or threatening, reports fraud, or the request is outside policy. Include a summary the human can act on without rereading the chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string"},
                    "reason": {"type": "string"},
                    "summary": {"type": "string", "description": "What happened, what was tried, what the human must do."},
                    "priority": {"type": "string", "enum": ["high", "urgent"], "description": "Urgent only for fraud, account takeover or a legal threat."},
                },
                "required": ["ticket_id", "reason", "summary"],
            },
        },
    },
]


def _clean(text: str | None, limit: int) -> str:
    return (text or "").strip()[:limit]


def _ticket_row(conn: sqlite3.Connection, customer_id: int, ticket_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM tickets WHERE id = ? AND customer_id = ?",
        (_clean(ticket_id, 32).upper(), customer_id),
    ).fetchone()


def create_ticket(
    conn: sqlite3.Connection,
    customer_id: int,
    title: str,
    description: str,
    category: str = "other",
    priority: str = "normal",
) -> dict:
    title = _clean(title, 90) or "Support request"
    description = _clean(description, 2000) or title
    category = category if category in CATEGORIES else "other"
    priority = priority if priority in PRIORITIES else "normal"

    existing = conn.execute(
        "SELECT * FROM tickets WHERE customer_id = ? AND title = ? AND status IN (?, ?, ?, ?)",
        (customer_id, title, *ACTIVE_STATUSES),
    ).fetchone()
    if existing:
        return {"ticket": ticket_payload(conn, existing), "already_open": True}

    ticket_id = next_ticket_id(conn)
    stamp = now()
    conn.execute(
        "INSERT INTO tickets (id, customer_id, title, description, category, priority, status,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)",
        (ticket_id, customer_id, title, description, category, priority, stamp, stamp),
    )
    add_event(conn, ticket_id, "created", "Ticket opened from chat.")
    row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    return {"ticket": ticket_payload(conn, row)}


def get_ticket(conn: sqlite3.Connection, customer_id: int, ticket_id: str) -> dict:
    row = _ticket_row(conn, customer_id, ticket_id)
    if not row:
        return {"error": f"No ticket {ticket_id} found for this customer."}
    return {"ticket": ticket_payload(conn, row)}


def list_tickets(conn: sqlite3.Connection, customer_id: int, status: str | None = None) -> dict:
    if status in STATUSES:
        rows = conn.execute(
            "SELECT * FROM tickets WHERE customer_id = ? AND status = ? ORDER BY updated_at DESC",
            (customer_id, status),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM tickets WHERE customer_id = ? ORDER BY updated_at DESC",
            (customer_id,),
        ).fetchall()
    return {
        "tickets": [
            {
                "id": row["id"],
                "title": row["title"],
                "category": row["category"],
                "priority": row["priority"],
                "status": row["status"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]
    }


def update_ticket(
    conn: sqlite3.Connection,
    customer_id: int,
    ticket_id: str,
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    note: str | None = None,
) -> dict:
    row = _ticket_row(conn, customer_id, ticket_id)
    if not row:
        return {"error": f"No ticket {ticket_id} found for this customer."}

    changes = {}
    if status == "escalated":
        return {"error": "Use the escalate tool to hand a ticket to a human."}
    if status in MUTABLE_STATUSES:
        changes["status"] = status
    if priority in PRIORITIES:
        changes["priority"] = priority
    if category in CATEGORIES:
        changes["category"] = category
    if not changes and not note:
        return {"error": "Nothing to update. Provide a status, priority, category or note."}

    if changes:
        assignments = ", ".join(f"{column} = ?" for column in changes)
        conn.execute(
            f"UPDATE tickets SET {assignments}, updated_at = ? WHERE id = ?",
            (*changes.values(), now(), row["id"]),
        )
        detail = ", ".join(f"{key}: {value.replace('_', ' ')}" for key, value in changes.items())
        add_event(conn, row["id"], "updated", f"{detail.capitalize()}.")

    if note:
        add_event(conn, row["id"], "note", _clean(note, 2000))
        conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now(), row["id"]))

    refreshed = conn.execute("SELECT * FROM tickets WHERE id = ?", (row["id"],)).fetchone()
    return {"ticket": ticket_payload(conn, refreshed)}


def search_policy(conn: sqlite3.Connection, query: str) -> dict:
    words = [
        word.lower()
        for word in re.findall(r"[a-zA-Z]{3,}", query)
        if word.lower() not in SEARCH_STOPWORDS
    ]
    if not words:
        return {"results": []}
    match = " OR ".join(dict.fromkeys(words[:6]))
    try:
        rows = conn.execute(
            "SELECT p.slug, p.title, p.body FROM policies_fts f"
            " JOIN policies p ON p.id = f.rowid"
            " WHERE policies_fts MATCH ? ORDER BY rank LIMIT 3",
            (match,),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    return {
        "results": [
            {"slug": row["slug"], "title": row["title"], "body": row["body"][:800]}
            for row in rows
        ]
    }


def lookup_order(conn: sqlite3.Connection, customer_id: int, order_id: str | None = None) -> dict:
    email = conn.execute("SELECT email FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if not email:
        return {"error": "Customer not found."}

    if order_id:
        row = conn.execute(
            "SELECT * FROM orders WHERE order_id = ? AND lower(customer_email) = ?",
            (_clean(order_id, 32).upper(), email["email"].lower()),
        ).fetchone()
        if not row:
            return {"error": f"No order {order_id} found for this account."}
        return {"order": _order_payload(row)}

    rows = conn.execute(
        "SELECT * FROM orders WHERE lower(customer_email) = ? ORDER BY placed_at DESC",
        (email["email"].lower(),),
    ).fetchall()
    return {"orders": [_order_payload(row) for row in rows]}


def _order_payload(row: sqlite3.Row) -> dict:
    return {
        "order_id": row["order_id"],
        "item": row["item"],
        "status": row["status"],
        "total": f"${row['total_cents'] / 100:.2f}",
        "placed_at": row["placed_at"],
        "tracking": row["tracking"],
        "eta": row["eta"],
    }


def escalate(
    conn: sqlite3.Connection,
    customer_id: int,
    ticket_id: str,
    reason: str,
    summary: str,
    priority: str = "high",
) -> dict:
    row = _ticket_row(conn, customer_id, ticket_id)
    if not row:
        return {"error": f"No ticket {ticket_id} found for this customer."}

    # A new escalation can raise the priority of a ticket, never lower it.
    wanted = priority if priority in PRIORITIES else "high"
    priority = max(row["priority"], wanted, "high", key=PRIORITIES.index)
    stamp = now()

    if row["status"] == "escalated":
        conn.execute(
            "UPDATE tickets SET priority = ?, updated_at = ? WHERE id = ?", (priority, stamp, row["id"])
        )
        add_event(conn, row["id"], "note", f"Customer followed up on the open escalation. Reason: {_clean(reason, 200)}")
        refreshed = conn.execute("SELECT * FROM tickets WHERE id = ?", (row["id"],)).fetchone()
        return {"ticket": ticket_payload(conn, refreshed), "already_escalated": True}

    ticket_summary = _clean(summary, 4000) or _clean(reason, 200)
    conn.execute(
        "UPDATE tickets SET status = 'escalated', priority = ?, handoff_summary = ?,"
        " escalated_at = ?, updated_at = ? WHERE id = ?",
        (priority, ticket_summary, stamp, stamp, row["id"]),
    )
    add_event(conn, row["id"], "escalated", f"{_clean(reason, 300).rstrip('.')}. Handoff summary written.")
    refreshed = conn.execute("SELECT * FROM tickets WHERE id = ?", (row["id"],)).fetchone()
    return {
        "ticket": ticket_payload(conn, refreshed),
        "queued": True,
        "message": "A human support specialist has the full summary and will reply in this chat.",
    }


def ensure_ticket_for_handoff(
    conn: sqlite3.Connection,
    customer_id: int,
    text: str,
    category: str,
    priority: str,
    reuse: bool = True,
) -> dict:
    """The ticket to hand over: an active one on the same subject, else the latest active one, else a new one."""
    row = conn.execute(
        "SELECT * FROM tickets WHERE customer_id = ? AND status IN (?, ?, ?, ?)"
        " ORDER BY (category = ?) DESC, updated_at DESC LIMIT 1",
        (customer_id, *ACTIVE_STATUSES, category),
    ).fetchone()
    if row and reuse:
        return ticket_payload(conn, row)
    created = create_ticket(
        conn,
        customer_id,
        title=_clean(text, 90) or "Support request",
        description=_clean(text, 2000),
        category=category,
        priority=priority,
    )
    return created["ticket"]


def dispatch(customer_id: int, name: str, args: dict) -> dict:
    functions = {
        "create_ticket": create_ticket,
        "get_ticket": get_ticket,
        "list_tickets": list_tickets,
        "update_ticket": update_ticket,
        "search_policy": search_policy,
        "lookup_order": lookup_order,
        "escalate": escalate,
    }
    function = functions.get(name)
    if not function:
        return {"error": f"Unknown tool: {name}"}

    allowed = set(inspect.signature(function).parameters) - {"conn", "customer_id"}
    clean_args = {key: value for key, value in (args or {}).items() if key in allowed}
    accepts_customer = "customer_id" in inspect.signature(function).parameters
    try:
        with db() as conn:
            if accepts_customer:
                return function(conn, customer_id, **clean_args)
            return function(conn, **clean_args)
    except Exception as error:  # tool errors go back to the model, never crash the chat
        return {"error": f"{type(error).__name__}: {error}"}


def parse_arguments(raw: str) -> dict:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}
