# TASK-1: Customer support agent with ticketing

An end to end support agent for a fictional outdoor store, Lumen Outfitters.
A customer chats with Ava, who answers from a real policy handbook, opens and maintains tickets, and hands over to a human with a written summary when it should.
The human then answers from the agent desk, in the same chat, while Ava stays silent.

## Screenshots

| Customer chat | Agent desk |
| --- | --- |
| ![Chat with Ava](docs/chat.png) | ![Support queue](docs/admin.png) |

| The customer talks to a person | The same ticket on the desk |
| --- | --- |
| ![A specialist answers in the chat](docs/handoff.png) | ![Escalated ticket with a handoff summary and a reply box](docs/ticket.png) |

![Chat with Ava on a phone](docs/chat-mobile.png)

## What is in here

| Requirement | Where it lives |
| --- | --- |
| Understand the issue | `SYSTEM_PROMPT` in `app/agent.py`, plus `list_tickets` and `lookup_order` so it never asks for facts it can find |
| Create tickets | `create_ticket`, with duplicate protection and a generated `TKT-100x` ID |
| Maintain tickets | `get_ticket`, `list_tickets`, `update_ticket` for status, priority, category and notes |
| Human handoff | Deterministic pre-check in `app/escalation.py` plus the `escalate` tool, both writing a handoff summary |
| Human answers | `app/desk.py`: a specialist replies from the desk, takes the chat over from Ava and hands it back when the ticket is resolved |
| Stays on topic | `search_policy` over a seeded handbook, with a prompt rule to say "I cannot confirm that" and escalate when policy is missing |
| Dashboard | `/admin` queue with escalation highlighting and a ticket detail view including the transcript |
| Voice bonus | Browser speech recognition for input and `speechSynthesis` for output |
| Self improvement bonus | Helpful / not helpful feedback stored per message in `feedback` and shown in the transcript on the desk |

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
7. Open `/admin` in a second window, filter to Escalated, and read the handoff summary and transcript.
8. Write a reply on the ticket page. It appears in the customer's chat within a few seconds, and the header there changes from Ava to "Lumen specialist".
9. Answer as the customer. The message goes to the desk, not to the model, and the ticket moves back to the top of the queue.
10. Press "Send and resolve". Ava takes the chat over again and knows what the specialist said.

## Architecture

```mermaid
flowchart TD
    chat["Browser chat"] -->|message| api["FastAPI<br/>/api/chat"]
    api --> held{"Specialist holds<br/>the chat?"}
    held -->|yes| db
    held -->|no| rules{"Escalation rule<br/>matches?"}
    rules -->|yes| db[("SQLite<br/>orders, tickets, policies")]
    rules -->|no| agent["Agent loop<br/>up to six steps"]
    agent -->|tool calls| tools["tools.py<br/>checks who owns what"]
    tools --> db
    agent -->|streamed answer| chat
    db <--> desk["Agent desk<br/>/admin"]
    desk -->|reply| chat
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
| `escalate` | Sets status to escalated, records the handoff summary and raises the priority, never lowers it |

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
The pre-check hands over the customer's active ticket on the same subject, or else the latest active one.
A request outside support always gets a ticket of its own.
It also works while the model is down or not configured: the customer gets a fixed answer with the ticket ID.

### Specialist handover

| Step | What happens |
| --- | --- |
| A specialist replies on the ticket page | The reply is shown in the customer's chat, the ticket is marked with the specialist's name and waits for the customer |
| The customer writes back | The message goes to the desk without a model call, and the ticket is escalated again |
| The ticket is resolved or closed | Ava answers again, with the specialist's messages in her history |

The chat asks for new replies every four seconds, and the ticket page refreshes itself every five without touching a half-written reply.
The desk accepts changes only from its own pages, because a browser sends the saved desk password along with any request.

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
    desk.py          a specialist takes the chat over and hands it back
    db.py            schema, connection helpers, seed data
    security.py      signed session cookie
    templates/       Jinja pages for login, chat, admin, ticket
    static/          CSS and chat client (SSE, voice, feedback)
  tests/             47 tests: tools, rules, agent loop, API, specialist handover
  colab/             one click Colab notebook with a Cloudflare quick tunnel
```

## Tests

```bash
.venv/bin/python -m pytest -q
```

The suite covers ticket ownership, duplicate handling, escalation rules and idempotency, policy search, order scoping, the streaming tool loop with a fake model, the SSE endpoint, admin auth, feedback and the handover to a specialist and back.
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
- The deterministic pre-check matches a ticket by category, and falls back to the most recent active one. A customer with two open tickets on the same subject could see the wrong one escalated.
- There is one desk login. Every specialist signs in with the same name, and that name is what the ticket history shows.
- Default admin password and secret must be changed before any deployment.
- Voice input needs Chrome, Edge or recent Safari, and HTTPS outside localhost.
- Feedback is stored and shown on the desk, but nothing retrains from it. That is the honest version of "self improvement" for this scope.
