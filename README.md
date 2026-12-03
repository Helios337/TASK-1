# TASK-1: Customer support agent with ticketing

An end to end support agent for a fictional outdoor store, Lumen Outfitters.
A customer chats with Ava, who answers from a real policy handbook, opens and maintains tickets, and hands over to a human with a written summary when it should.

## Screenshots

| Customer chat | Agent desk |
| --- | --- |
| ![Chat with Ava](docs/chat.png) | ![Support queue](docs/admin.png) |

![Escalated ticket with a handoff summary](docs/ticket.png)

![Chat with Ava on a phone](docs/chat-mobile.png)

## What is in here

| Requirement | Where it lives |
| --- | --- |
| Understand the issue | `SYSTEM_PROMPT` in `app/agent.py`, plus `list_tickets` and `lookup_order` so it never asks for facts it can find |
| Create tickets | `create_ticket`, with duplicate protection and a generated `TKT-100x` ID |
| Maintain tickets | `get_ticket`, `list_tickets`, `update_ticket` for status, priority, category and notes |
| Human handoff | Deterministic pre-check in `app/escalation.py` plus the `escalate` tool, both writing a handoff summary |
| Stays on topic | `search_policy` over a seeded handbook, with a prompt rule to say "I cannot confirm that" and escalate when policy is missing |
| Dashboard | `/admin` queue with escalation highlighting and a ticket detail view including the transcript |
| Voice bonus | Browser speech recognition for input and `speechSynthesis` for output |
| Self improvement bonus | Helpful / not helpful feedback stored per message in `feedback` |

## Quick start

```bash
cd TASK-1
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# put your OpenRouter key in .env
.venv/bin/uvicorn app.main:app --reload
```

Open http://localhost:8000 and sign in with `demo@lumen.shop`, or any email you invent.
The demo account has three orders and two tickets on file.
The agent desk is at http://localhost:8000/admin and uses the basic auth from `.env`, default `admin` / `admin`.

The app works with any OpenAI compatible endpoint.
Set `OPENROUTER_BASE_URL` and `OPENROUTER_MODEL` to change provider or model.

## Run in Colab (no local setup)

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Helios337/TASK-1/blob/main/colab/TASK-1_Support_Agent.ipynb)

Open the notebook, paste an OpenRouter key when asked, and run all cells.
It installs dependencies, starts the app on the VM, and prints a temporary public URL from a Cloudflare quick tunnel, plus a generated admin password.
The URL, tickets and SQLite data last only for that Colab session.
The notebook lives at `colab/TASK-1_Support_Agent.ipynb`.

## Demo script

1. Sign in as `demo@lumen.shop` and ask "Where is my hoodie, order LMN-10428?"
2. Ava looks up the order, quotes the real tracking status, and opens a ticket.
3. Ask "What is happening with my ticket?" and Ava runs `list_tickets` instead of asking for an ID.
4. Ask "What is your return policy for boots?" and Ava answers from the handbook only.
5. Ask something out of scope like "Can you sponsor my hiking club?" and Ava declines without inventing a policy.
6. Say "I want to talk to a human" and the pre-check escalates immediately, writes the summary, and Ava replies with the ticket ID.
7. Open `/admin`, filter to Escalated, and read the handoff summary and transcript.

## Architecture

```
browser chat (SSE)  ->  FastAPI /api/chat  ->  agent loop (OpenAI SDK, OpenRouter)
                                                    |  stream deltas
                                                    |  tool calls
                                                    v
                                              tools.py  ->  SQLite
                                                    |
dashboard /admin  <---------------------------------+
```

One process, one database, one model.
The agent loop is hand written in `app/agent.py`: stream a turn, execute any tool calls, append the results, repeat up to six steps, persist only the human visible text.
Tools validate ownership and enum values, so a confused model cannot read another customer's ticket or write a bad status.

### Tools

| Tool | Purpose |
| --- | --- |
| `lookup_order` | Orders and tracking for the signed in customer, scoped by email |
| `search_policy` | SQLite FTS5 search over the policy handbook |
| `create_ticket` | Opens a ticket, returns an existing one on an exact duplicate |
| `get_ticket` | One ticket with its event history |
| `list_tickets` | All tickets, optional status filter |
| `update_ticket` | Status, priority, category and appended notes |
| `escalate` | Sets status to escalated, records priority and the handoff summary |

### Escalation rules

These run before the model, so behaviour is deterministic and unit tested.

| Trigger | Priority |
| --- | --- |
| Legal action, lawsuit, chargeback, regulator | urgent |
| Account compromise, fraud, unauthorized charge | urgent |
| Explicit request for a human, supervisor or manager | high |
| Abusive language | high |
| Clear frustration signals, for example "third time" or "this is ridiculous" | high |
| Refund at or above $150, which needs supervisor approval | high |
| Sponsorship, partnership, press or hiring request, which is outside support | high |

The model can also call `escalate` for anything outside policy, or after two failed attempts.
Escalation is idempotent: a second escalation appends a note instead of overwriting the original summary.

### Policy grounding

Eight policy documents cover shipping, returns, refunds, cancellation, warranty, account access, billing and privacy.
They are searched with SQLite FTS5, which is enough for a handbook this size and avoids a vector database.
The prompt forbids stating anything that did not come from a tool result.

## Project layout

```
TASK-1/
  app/
    main.py          FastAPI routes, SSE, auth, admin
    agent.py         streaming tool loop and system prompt
    tools.py         tool schemas, implementations, ownership checks
    escalation.py    deterministic rules and handoff summary
    db.py            schema, connection helpers, seed data
    security.py      signed session cookie
    templates/       Jinja pages for login, chat, admin, ticket
    static/          CSS and chat client (SSE, voice, feedback)
  tests/             32 tests: tools, rules, agent loop, API
  colab/             one click Colab notebook with a Cloudflare quick tunnel
```

## Tests

```bash
.venv/bin/python -m pytest -q
```

The suite covers ticket ownership, duplicate handling, escalation rules and idempotency, policy search, order scoping, the streaming tool loop with a fake model, the SSE endpoint, admin auth and feedback.
No API key is needed to run it.

## Configuration

| Variable | Default | Notes |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | empty | Required for chat |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | Any OpenAI compatible base URL |
| `OPENROUTER_MODEL` | `openai/gpt-4o-mini` | Use a model with solid tool calling |
| `SECRET_KEY` | `dev-secret-change-me` | Signs the session cookie, change it |
| `ADMIN_USER` / `ADMIN_PASSWORD` | `admin` / `admin` | Basic auth for the agent desk |
| `DB_PATH` | `data/task1.db` | SQLite file |

## Known limits

- Identity is an email address typed at chat start, with no password. It anchors returning customers for the demo but is not authentication.
- SQLite and a single uvicorn worker. Move to Postgres before running more than one worker.
- The deterministic pre-check reuses the most recent active ticket rather than matching on category. That is the right call for a live case, but a customer with several open tickets could see the wrong one escalated.
- Default admin password and secret must be changed before any deployment.
- Voice input needs Chrome, Edge or recent Safari, and HTTPS outside localhost.
- Feedback is stored but nothing retrains from it. That is the honest version of "self improvement" for this scope.
