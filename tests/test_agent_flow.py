from types import SimpleNamespace

from app import agent, db


def text_chunk(text):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text, tool_calls=None))]
    )


def tool_chunk(index, call_id, name, arguments):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=index,
                            id=call_id,
                            function=SimpleNamespace(name=name, arguments=arguments),
                        )
                    ],
                )
            )
        ]
    )


class FakeClient:
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []

    @property
    def chat(self):
        return self

    @property
    def completions(self):
        return self

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        chunks = self.turns.pop(0)

        async def stream():
            for chunk in chunks:
                yield chunk

        return stream()


async def test_agent_runs_a_tool_then_replies(conn, customer, monkeypatch):
    fake = FakeClient(
        [
            [
                text_chunk("Let me check that. "),
                tool_chunk(0, "call_1", "lookup_order", '{"order_id": "LMN-10428"}'),
            ],
            [text_chunk("Your hoodie is in transit and lands on 2026-12-05.")],
        ]
    )
    monkeypatch.setattr(agent, "client", lambda: fake)

    events = [
        event
        async for event in agent.run_agent(customer["id"], "Where is order LMN-10428?")
    ]

    tool_events = [event for event in events if event["type"] == "tool"]
    assert tool_events and tool_events[0]["name"] == "lookup_order"
    assert tool_events[0]["detail"] == "LMN-10428"
    assert any(event["type"] == "done" for event in events)

    # The second model call must include the tool result.
    second_messages = fake.requests[1]["messages"]
    assert any(message["role"] == "tool" for message in second_messages)

    with db.db() as connection:
        rows = connection.execute(
            "SELECT role, content FROM messages WHERE customer_id = ? ORDER BY id",
            (customer["id"],),
        ).fetchall()
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert "2026-12-05" in rows[-1]["content"]


async def test_agent_survives_a_broken_tool_call(conn, customer, monkeypatch):
    fake = FakeClient(
        [
            [tool_chunk(0, "call_1", "get_ticket", '{"ticket_id": "TKT-9999"}')],
            [text_chunk("I could not find that ticket, but I can open a new one.")],
        ]
    )
    monkeypatch.setattr(agent, "client", lambda: fake)

    events = [event async for event in agent.run_agent(customer["id"], "What is TKT-9999?")]
    tool_events = [event for event in events if event["type"] == "tool"]
    assert tool_events[0]["ok"] is False
    assert any(event["type"] == "done" for event in events)
