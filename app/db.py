import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

CATEGORIES = ["order_status", "refund", "account_access", "damaged_item", "billing", "other"]
PRIORITIES = ["low", "normal", "high", "urgent"]
STATUSES = ["open", "in_progress", "waiting_on_customer", "escalated", "resolved", "closed"]
ACTIVE_STATUSES = ["open", "in_progress", "waiting_on_customer", "escalated"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    priority TEXT NOT NULL,
    status TEXT NOT NULL,
    handoff_summary TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    escalated_at TEXT,
    handled_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets(customer_id, status);

CREATE TABLE IF NOT EXISTS ticket_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL REFERENCES tickets(id),
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ticket ON ticket_events(ticket_id);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_customer ON messages(customer_id, id);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_email TEXT NOT NULL,
    item TEXT NOT NULL,
    status TEXT NOT NULL,
    total_cents INTEGER NOT NULL,
    placed_at TEXT NOT NULL,
    tracking TEXT,
    eta TEXT
);

CREATE TABLE IF NOT EXISTS policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    body TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS policies_fts USING fts5(title, body);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id),
    rating INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)")}
        if "handled_by" not in columns:  # a database from before the desk could answer
            conn.execute("ALTER TABLE tickets ADD COLUMN handled_by TEXT")
        if conn.execute("SELECT count(*) FROM policies").fetchone()[0] == 0:
            seed(conn)


def next_ticket_id(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT id FROM tickets").fetchall()
    highest = 1000
    for row in rows:
        match = re.fullmatch(r"TKT-(\d+)", row["id"])
        if match:
            highest = max(highest, int(match.group(1)))
    return f"TKT-{highest + 1}"


def save_message(conn: sqlite3.Connection, customer_id: int, role: str, content: str) -> int:
    cursor = conn.execute(
        "INSERT INTO messages (customer_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        (customer_id, role, content, now()),
    )
    return cursor.lastrowid


def add_event(
    conn: sqlite3.Connection,
    ticket_id: str,
    kind: str,
    body: str,
    actor: str = "agent",
    when: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO ticket_events (ticket_id, kind, body, actor, created_at) VALUES (?, ?, ?, ?, ?)",
        (ticket_id, kind, body, actor, when or now()),
    )


def create_customer(conn: sqlite3.Connection, email: str, name: str | None = None) -> sqlite3.Row:
    email = email.strip().lower()
    row = conn.execute("SELECT * FROM customers WHERE email = ?", (email,)).fetchone()
    if row:
        return row
    conn.execute(
        "INSERT INTO customers (email, name, created_at) VALUES (?, ?, ?)",
        (email, name or None, now()),
    )
    return conn.execute("SELECT * FROM customers WHERE email = ?", (email,)).fetchone()


def ticket_payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    events = conn.execute(
        "SELECT kind, body, actor, created_at FROM ticket_events WHERE ticket_id = ? ORDER BY id",
        (row["id"],),
    ).fetchall()
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "category": row["category"],
        "priority": row["priority"],
        "status": row["status"],
        "handoff_summary": row["handoff_summary"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "escalated_at": row["escalated_at"],
        "events": [dict(event) for event in events],
    }


POLICIES = [
    (
        "shipping",
        "Shipping and delivery",
        "Standard shipping is free on orders over $75 and costs $6 under that. Standard delivery takes 3 to 5 business days after dispatch. Express shipping is $12 and takes 1 to 2 business days. A tracking link is emailed when the order ships and is also visible on the order page. If tracking has not moved for 7 days, the agent should open an order_status ticket and escalate to the carrier team.",
    ),
    (
        "returns",
        "Returns and exchanges",
        "Returns are accepted within 30 days of delivery. Items must be unworn, unwashed and have the original tags attached. A $6 return label fee is deducted from the refund. Size exchanges are free once per order within 30 days. Final sale items and gift cards cannot be returned. Start every return by opening a ticket with the order ID and the reason.",
    ),
    (
        "refunds",
        "Refund policy",
        "Refunds are issued to the original payment method 5 to 7 business days after the returned item is received and inspected. Damaged or defective items do not need to be returned: the customer sends a photo, gets a full refund, and keeps the item. Refunds above $150 require supervisor approval and must be escalated. Agents never promise a refund before eligibility is confirmed.",
    ),
    (
        "cancellation",
        "Order cancellation",
        "An order can be cancelled free of charge within 60 minutes of placing it, as long as it has not shipped. After that the customer should use the return flow. Agents cannot cancel orders that already show a tracking number.",
    ),
    (
        "warranty",
        "Defects and warranty",
        "Outerwear and boots carry a one year warranty against manufacturing defects. Normal wear, accidental damage and improper care are not covered. Warranty claims need the order ID and clear photos of the defect. Approved claims get a repair, replacement or refund at the customer's choice.",
    ),
    (
        "account",
        "Account access and password resets",
        "Customers reset their own password from the sign in page using the 'Forgot password' link. Agents cannot see or set passwords. Agents can trigger a reset email after confirming the account email address. Changing the account email requires a verification link sent to both the old and new address. Agents never ask for a password, full card number or security code.",
    ),
    (
        "billing",
        "Billing and payment",
        "Agents can explain charges and resend receipts. Agents cannot change a card on file, take a payment over chat, or issue a refund that is not tied to an order. Unrecognized charges are treated as fraud: open a billing ticket and escalate immediately.",
    ),
    (
        "privacy",
        "Privacy and data requests",
        "Agents can confirm what data is stored for an account and start a deletion request. Agents never share another customer's data. Data deletion requests are completed within 30 days by the privacy team and must be escalated.",
    ),
]

ORDERS = [
    ("LMN-10428", "demo@lumen.shop", "Merino Trail Hoodie (M, Moss)", "In transit", 12800, "2026-11-28", "1Z999AA10123456784", "2026-12-05"),
    ("LMN-10391", "demo@lumen.shop", "All-Terrain Boots (10, Brown)", "Delivered", 18900, "2026-11-12", "1Z999AA10123456001", "Delivered 2026-11-16"),
    ("LMN-10302", "demo@lumen.shop", "Everyday Crew Socks 3-pack", "Delivered", 2400, "2026-10-30", "1Z999AA10123455882", "Delivered 2026-11-03"),
    ("LMN-10455", "alex@example.com", "Storm Shell Jacket (L, Black)", "Processing", 24900, "2026-12-01", None, "Ships by 2026-12-04"),
]


def seed(conn: sqlite3.Connection) -> None:
    for slug, title, body in POLICIES:
        cursor = conn.execute(
            "INSERT INTO policies (slug, title, body) VALUES (?, ?, ?)", (slug, title, body)
        )
        conn.execute(
            "INSERT INTO policies_fts (rowid, title, body) VALUES (?, ?, ?)",
            (cursor.lastrowid, title, body),
        )

    for order in ORDERS:
        conn.execute(
            "INSERT INTO orders (order_id, customer_email, item, status, total_cents, placed_at, tracking, eta)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            order,
        )

    demo = create_customer(conn, "demo@lumen.shop", "Demo Customer")

    conn.execute(
        "INSERT INTO tickets (id, customer_id, title, description, category, priority, status,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "TKT-1001",
            demo["id"],
            "Where is order LMN-10428?",
            "Customer asked for an update on the Merino Trail Hoodie ordered on 2026-11-28.",
            "order_status",
            "normal",
            "in_progress",
            "2026-12-02T09:14:00+00:00",
            "2026-12-02T09:20:00+00:00",
        ),
    )
    add_event(conn, "TKT-1001", "created", "Ticket opened from chat.", when="2026-12-02T09:14:00+00:00")
    add_event(
        conn,
        "TKT-1001",
        "note",
        "Tracking 1Z999AA10123456784 shows the parcel moving, ETA 2026-12-05.",
        when="2026-12-02T09:20:00+00:00",
    )

    conn.execute(
        "INSERT INTO tickets (id, customer_id, title, description, category, priority, status,"
        " handoff_summary, created_at, updated_at, escalated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "TKT-1002",
            demo["id"],
            "Refund for scuffed boots, order LMN-10391",
            "Boots arrived with scuffing on the left toe. Customer wants a full refund and is asking for a supervisor.",
            "refund",
            "high",
            "escalated",
            "Customer received scuffed boots (order LMN-10391, $189) and requested a supervisor. Photos were promised but not yet received. Full refund is within policy, but above the $150 approval line, so supervisor sign off is needed.",
            "2026-12-01T16:40:00+00:00",
            "2026-12-01T17:02:00+00:00",
            "2026-12-01T17:02:00+00:00",
        ),
    )
    add_event(conn, "TKT-1002", "created", "Ticket opened from chat.", when="2026-12-01T16:40:00+00:00")
    add_event(
        conn,
        "TKT-1002",
        "escalated",
        "Customer asked for a supervisor. Handoff summary written.",
        when="2026-12-01T17:02:00+00:00",
    )
