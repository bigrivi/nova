"""POST /api/sessions/{id}/btw: a side question that never joins the history."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nova.server import routers
from nova.server.deps import get_session_service
from nova.server.routers.sessions import router
from nova.server.schemas import MessageListResponse, MessageRecord


def _record(role: str, content: str, index: int) -> MessageRecord:
    return MessageRecord(
        id=f"m{index}",
        session_id="s1",
        role=role,
        content=content,
        time_created=index,
    )


class _StubService:
    """The two service reads the btw route makes; routes to nowhere else."""

    def __init__(self, records: list[MessageRecord], route: dict | None):
        self.records = records
        self.route = route

    async def get_session_route(self, session_id: str) -> dict | None:
        return self.route

    async def list_messages(self, session_id: str) -> MessageListResponse:
        return MessageListResponse(items=list(self.records))


def _client(service: _StubService, monkeypatch, answer):
    captured: dict = {}

    async def fake_answer(messages, provider, model, session_id):
        captured["messages"] = messages
        captured["provider"] = provider
        captured["model"] = model
        captured["session_id"] = session_id
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(routers.sessions, "_answer_btw", fake_answer)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session_service] = lambda: service
    return TestClient(app), captured


_DEFAULT_ROUTE = {"provider": "gw", "model": "gpt-x", "reasoning_effort": None}


def _service(records=None, route=_DEFAULT_ROUTE) -> _StubService:
    return _StubService(records or [], route)


def test_empty_question_is_a_400(monkeypatch) -> None:
    client, _ = _client(_service(), monkeypatch, "unused")

    response = client.post("/api/sessions/s1/btw", json={"question": "  "})

    assert response.status_code == 400


def test_unknown_session_is_a_404(monkeypatch) -> None:
    client, _ = _client(_service(route=None), monkeypatch, "unused")

    response = client.post("/api/sessions/nope/btw", json={"question": "why?"})

    assert response.status_code == 404


def test_answer_comes_back_and_no_message_is_stored(monkeypatch) -> None:
    records = [
        _record("user", "how do retries work?", 1),
        _record("assistant", "three attempts with backoff", 2),
        _record("tool", "tool noise that must not leak in", 3),
    ]
    service = _service(records)
    client, captured = _client(service, monkeypatch, "because backoff avoids storms")

    before = len(service.records)
    response = client.post(
        "/api/sessions/s1/btw", json={"question": "why three attempts?"}
    )

    assert response.status_code == 200
    assert response.json() == {"answer": "because backoff avoids storms"}
    assert len(service.records) == before
    messages = captured["messages"]
    assert messages[0].role == "system"
    assert "no tools" in messages[0].content or "no " in messages[0].content
    assert [(m.role, m.content) for m in messages[1:]] == [
        ("user", "how do retries work?"),
        ("assistant", "three attempts with backoff"),
        ("user", "why three attempts?"),
    ]
    assert captured["provider"] == "gw"
    assert captured["model"] == "gpt-x"
    assert captured["session_id"] == "s1"


def test_history_is_trimmed_to_the_newest_within_budget(monkeypatch) -> None:
    records = [
        _record("user", "old " + "o" * 70_000, 1),
        _record("assistant", "mid " + "m" * 70_000, 2),
        _record("user", "new question from before", 3),
    ]
    client, captured = _client(_service(records), monkeypatch, "ok")

    response = client.post("/api/sessions/s1/btw", json={"question": "summarise?"})

    assert response.status_code == 200
    contents = [m.content for m in captured["messages"]]
    assert not any(c.startswith("old ") for c in contents)
    assert any(c.startswith("mid ") for c in contents)
    assert "new question from before" in contents
    assert contents[-1] == "summarise?"
    history_chars = sum(len(c) for c in contents[1:-1])
    assert history_chars <= 120_000


def test_a_failed_model_call_is_a_502_without_upstream_detail(monkeypatch) -> None:
    client, _ = _client(
        _service([_record("user", "hi", 1)]),
        monkeypatch,
        RuntimeError("upstream said token=secret-value"),
    )

    response = client.post("/api/sessions/s1/btw", json={"question": "hi?"})

    assert response.status_code == 502
    assert "secret-value" not in response.text
    assert "could not be answered" in response.text


def test_an_empty_answer_is_a_502(monkeypatch) -> None:
    client, _ = _client(_service(), monkeypatch, None)

    response = client.post("/api/sessions/s1/btw", json={"question": "hi?"})

    assert response.status_code == 502
