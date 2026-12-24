import json
import logging
import re
import secrets
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import config, db, desk, security
from .agent import handoff_reply, precheck_escalation, run_agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("task1.web")

BASE_DIR = Path(__file__).resolve().parent
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_MESSAGE = 4000


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    if not config.has_api_key():
        logger.warning("No usable OpenRouter key. Chat will return a configuration error.")
    yield


app = FastAPI(title="TASK-1 Support Agent", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.filters["dt"] = lambda value: (value or "").replace("T", " ")[:16] + (" UTC" if value else "")
templates.env.filters["label"] = lambda value: str(value or "").replace("_", " ").title()


# ---------------------------------------------------------------- helpers


def current_customer(request: Request) -> sqlite3.Row | None:
    raw = security.unsign(request.cookies.get("customer"))
    if not raw or not raw.isdigit():
        return None
    with db.db() as conn:
        return conn.execute("SELECT * FROM customers WHERE id = ?", (int(raw),)).fetchone()


def require_customer(request: Request) -> sqlite3.Row:
    customer = current_customer(request)
    if not customer:
        raise HTTPException(status_code=401, detail="Start a chat session first.")
    return customer


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def tool_event(name: str, label: str, detail: str) -> dict:
    return {"type": "tool", "name": name, "label": label, "detail": detail, "ok": True}


def conversation(conn: sqlite3.Connection, customer_id: int, limit: int = 50) -> list[sqlite3.Row]:
    """The last messages of a customer's chat, oldest first, with the customer's latest rating."""
    rows = conn.execute(
        "SELECT m.*, (SELECT rating FROM feedback f WHERE f.message_id = m.id"
        " ORDER BY f.id DESC LIMIT 1) AS rating"
        " FROM messages m WHERE m.customer_id = ? ORDER BY m.id DESC LIMIT ?",
        (customer_id, limit),
    ).fetchall()
    return rows[::-1]


def admin_rows(status: str | None, category: str | None, query: str | None) -> list[sqlite3.Row]:
    sql = (
        "SELECT t.*, c.email AS customer_email, c.name AS customer_name"
        " FROM tickets t JOIN customers c ON c.id = t.customer_id WHERE 1 = 1"
    )
    params: list[str] = []
    if status:
        sql += " AND t.status = ?"
        params.append(status)
    if category:
        sql += " AND t.category = ?"
        params.append(category)
    if query:
        sql += " AND (t.title LIKE ? OR t.id LIKE ? OR c.email LIKE ?)"
        like = f"%{query.strip()}%"
        params.extend([like, like, like])
    sql += " ORDER BY (t.status = 'escalated') DESC, t.updated_at DESC"
    with db.db() as conn:
        return conn.execute(sql, params).fetchall()


def admin_context() -> dict:
    with db.db() as conn:
        counts = {
            row["status"]: row["count"]
            for row in conn.execute("SELECT status, count(*) AS count FROM tickets GROUP BY status")
        }
    return {
        "counts": counts,
        "total": sum(counts.values()),
        "escalations": counts.get("escalated", 0),
        "categories": db.CATEGORIES,
        "statuses": db.STATUSES,
        "priorities": db.PRIORITIES,
    }


# ---------------------------------------------------------------- customer pages


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    customer = current_customer(request)
    if not customer:
        return templates.TemplateResponse(request, "login.html", {"business": config})
    with db.db() as conn:
        tickets = conn.execute(
            "SELECT id, title, status, priority, category, updated_at FROM tickets"
            " WHERE customer_id = ? ORDER BY updated_at DESC LIMIT 12",
            (customer["id"],),
        ).fetchall()
        messages = conversation(conn, customer["id"])
        held = desk.held_ticket(conn, customer["id"])
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            "customer": customer,
            "tickets": tickets,
            "business": config,
            "messages": messages,
            "held": held is not None,
        },
    )


@app.post("/api/session")
def start_session(
    request: Request,
    email: str = Form(...),
    name: str = Form(""),
):
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"business": config, "error": "Enter a valid email address.", "email": email},
            status_code=400,
        )
    with db.db() as conn:
        customer = db.create_customer(conn, email, name.strip() or None)

    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "customer",
        security.sign(str(customer["id"])),
        httponly=True,
        samesite="lax",
        secure=config.APP_URL.startswith("https"),
        max_age=60 * 60 * 24 * 30,
    )
    return response


@app.post("/api/logout")
def logout():
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie("customer")
    return response


# ---------------------------------------------------------------- chat API


class ChatIn(BaseModel):
    message: str


class FeedbackIn(BaseModel):
    message_id: int
    rating: int


@app.get("/api/tickets")
def my_tickets(request: Request):
    customer = require_customer(request)
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, title, status, priority, category, updated_at FROM tickets"
            " WHERE customer_id = ? ORDER BY updated_at DESC LIMIT 20",
            (customer["id"],),
        ).fetchall()
    return {"tickets": [dict(row) for row in rows]}


@app.get("/api/messages")
def new_messages(request: Request, after: int = 0):
    """What a specialist has written since the page last asked."""
    customer = require_customer(request)
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, content FROM messages"
            " WHERE customer_id = ? AND role = 'specialist' AND id > ? ORDER BY id",
            (customer["id"], after),
        ).fetchall()
        held = desk.held_ticket(conn, customer["id"])
    return {"messages": [dict(row) for row in rows], "specialist": held is not None}


@app.post("/api/feedback")
def leave_feedback(request: Request, body: FeedbackIn):
    customer = require_customer(request)
    if body.rating not in (-1, 1):
        raise HTTPException(status_code=400, detail="rating must be -1 or 1")
    with db.db() as conn:
        message = conn.execute(
            "SELECT id FROM messages WHERE id = ? AND customer_id = ?",
            (body.message_id, customer["id"]),
        ).fetchone()
        if not message:
            raise HTTPException(status_code=404, detail="Message not found")
        conn.execute(
            "INSERT INTO feedback (message_id, rating, created_at) VALUES (?, ?, ?)",
            (body.message_id, body.rating, db.now()),
        )
    return {"ok": True}


@app.post("/api/chat")
async def chat(request: Request, body: ChatIn):
    customer = require_customer(request)
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message is empty")
    if len(message) > MAX_MESSAGE:
        raise HTTPException(status_code=400, detail="Message is too long")

    async def event_stream():
        # While a specialist holds the chat, messages go to the desk and not to the model.
        with db.db() as conn:
            held = desk.held_ticket(conn, customer["id"])
            if held:
                desk.customer_message(conn, held, message)
        if held:
            yield sse(tool_event("specialist", "Sent to your specialist", held["id"]))
            yield sse({"type": "done"})
            return

        escalated = None
        started = False
        try:
            escalated = await precheck_escalation(customer["id"], message)
            if escalated:
                yield sse(tool_event("escalate", "Escalated to a human", escalated[0]["id"]))
            elif not config.has_api_key():
                yield sse(
                    {
                        "type": "error",
                        "message": "The agent is not configured. Add OPENROUTER_API_KEY to .env and restart the server.",
                    }
                )
                return
            async for event in run_agent(
                customer["id"],
                message,
                forced_note=escalated[1] if escalated else None,
            ):
                started = started or event["type"] == "token"
                yield sse(event)
        except Exception:
            logger.exception("Agent turn failed")
            if escalated:
                # The ticket is with a person already, so say that and not "something went wrong".
                if started:
                    yield sse({"type": "token", "text": "\n\n"})
                for event in handoff_reply(customer["id"], escalated[0]["id"]):
                    yield sse(event)
                return
            yield sse(
                {
                    "type": "error",
                    "message": "Something went wrong on our side. Your message was saved. Please try again or ask for a human.",
                }
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------- admin


basic = HTTPBasic(auto_error=False)


def admin_auth(credentials: HTTPBasicCredentials | None = Depends(basic)) -> str:
    valid = (
        credentials is not None
        and secrets.compare_digest(credentials.username, config.ADMIN_USER)
        and secrets.compare_digest(credentials.password, config.ADMIN_PASSWORD)
    )
    if not valid:
        raise HTTPException(
            status_code=401,
            detail="Admin login required",
            headers={"WWW-Authenticate": 'Basic realm="TASK-1 admin"'},
        )
    return credentials.username


def own_page(request: Request) -> None:
    """Accept changes only from the desk's own pages.

    A browser sends the desk password along with every request to this address,
    also with one that another website starts.
    """
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site:
        trusted = site in ("same-origin", "none")
    else:
        trusted = not origin or urlsplit(origin).netloc == request.headers.get("host")
    if not trusted:
        raise HTTPException(status_code=403, detail="Open the desk to do this.")


def desk_ticket(conn: sqlite3.Connection, ticket_id: str) -> sqlite3.Row:
    ticket = conn.execute(
        "SELECT t.*, c.email AS customer_email, c.name AS customer_name"
        " FROM tickets t JOIN customers c ON c.id = t.customer_id WHERE t.id = ?",
        (ticket_id.upper(),),
    ).fetchone()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return ticket


@app.get("/admin", response_class=HTMLResponse)
def admin(
    request: Request,
    status: str = "",
    category: str = "",
    q: str = "",
    _user: str = Depends(admin_auth),
):
    rows = admin_rows(status or None, category or None, q or None)
    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "rows": rows,
            "filters": {"status": status, "category": category, "q": q},
            "active_page": "admin",
            **admin_context(),
        },
    )


@app.get("/admin/table", response_class=HTMLResponse)
def admin_table(
    request: Request,
    status: str = "",
    category: str = "",
    q: str = "",
    _user: str = Depends(admin_auth),
):
    rows = admin_rows(status or None, category or None, q or None)
    return templates.TemplateResponse(request, "table.html", {"rows": rows})


@app.get("/admin/tickets/{ticket_id}", response_class=HTMLResponse)
def admin_ticket(request: Request, ticket_id: str, _user: str = Depends(admin_auth)):
    with db.db() as conn:
        ticket = desk_ticket(conn, ticket_id)
        events = conn.execute(
            "SELECT * FROM ticket_events WHERE ticket_id = ? ORDER BY id", (ticket["id"],)
        ).fetchall()
        messages = conversation(conn, ticket["customer_id"])
    return templates.TemplateResponse(
        request,
        "ticket.html",
        {
            "ticket": ticket,
            "events": events,
            "messages": messages,
            "active_page": "admin",
            **admin_context(),
        },
    )


@app.post("/admin/tickets/{ticket_id}/reply", dependencies=[Depends(own_page)])
def admin_reply(
    ticket_id: str,
    message: str = Form(""),
    resolve: bool = Form(False),
    user: str = Depends(admin_auth),
):
    message = message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Write a reply first.")
    if len(message) > MAX_MESSAGE:
        raise HTTPException(status_code=400, detail="The reply is too long")
    with db.db() as conn:
        ticket = desk_ticket(conn, ticket_id)
        desk.reply(conn, ticket, user, message, resolve=resolve)
    return RedirectResponse(f"/admin/tickets/{ticket['id']}", status_code=303)


@app.post("/admin/tickets/{ticket_id}/status", dependencies=[Depends(own_page)])
def admin_status(ticket_id: str, status: str = Form(...), user: str = Depends(admin_auth)):
    if status not in db.STATUSES:
        raise HTTPException(status_code=400, detail="Unknown status")
    with db.db() as conn:
        ticket = desk_ticket(conn, ticket_id)
        desk.set_status(conn, ticket, status, user)
    return RedirectResponse(f"/admin/tickets/{ticket['id']}", status_code=303)


@app.get("/healthz")
def healthz():
    return {"ok": True, "model": config.MODEL, "configured": config.has_api_key()}
