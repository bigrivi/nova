"""Steer delivery: adapter frames, kick turns, and the HTTP route.

The fakes model the real novakit loop poll contract: the agent loop drains the
inbox between turns, so a stub that wants to observe a steer calls
``poll_inbox`` the way the loop would.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

import nova.server.chat_service as chat_service_module
from nova.agent import AgentEvent
from nova.db.database import close_db
from nova.server import create_app
from nova.server.ai_sdk_stream import AISDKStreamAdapter
from nova.server.chat_service import ChatService
from nova.server.request_registry import RequestRegistry
from nova.server.schemas import AttachmentData, ChatRequest
from nova.server.steer_inbox import SteerItem
from nova.server.stream_buffer import StreamBuffer
from nova.settings import get_settings

SESSION_ID = "sess-steer"


@pytest_asyncio.fixture(autouse=True)
async def reset_state():
    get_settings.cache_clear()
    await close_db()
    yield
    get_settings.cache_clear()
    await close_db()


def _payload(chunk: bytes) -> dict:
    text = chunk.split(b"\n", 1)[1] if chunk.startswith(b"id:") else chunk
    assert text.startswith(b"data: ")
    return json.loads(text[len(b"data: ") :])


async def _drain(agen):
    return [chunk async for chunk in agen]


async def _wait_until(predicate, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < deadline, "timed out waiting"
        await asyncio.sleep(0.02)


def test_steer_event_frame_shape() -> None:
    adapter = AISDKStreamAdapter()
    chunks = adapter.feed(
        AgentEvent.STEER,
        {
            "message_ids": ["m1", "m2"],
            "count": 2,
            "text": "a\n\nb",
            "display_text": "a\n\nb",
        },
    )
    assert len(chunks) == 1
    frame = _payload(chunks[0])
    assert frame["type"] == "data-nova-steer"
    assert frame["data"] == {
        "messageId": "m1",
        "messageIds": ["m1", "m2"],
        "messages": [],
        "count": 2,
        "ids": [],
        "text": "a\n\nb",
        "displayText": "a\n\nb",
    }


def test_steer_event_does_not_break_tool_invariant() -> None:
    """STEER is not a tool event: the open-call guard must stay empty."""

    class _Call:
        id = "t1"
        name = "read"

    adapter = AISDKStreamAdapter()
    adapter.feed(AgentEvent.TOOL_CALL, _Call())
    adapter.feed(AgentEvent.STEER, {"message_ids": [], "count": 0})
    assert adapter._open_tool_calls == {"t1": "read"}
    adapter.feed(AgentEvent.TURN_END, None)
    assert adapter._open_tool_calls == {}


def test_wake_frame_carries_count_for_steer() -> None:
    adapter = AISDKStreamAdapter(wake_variant="steer", wake_text="go", wake_count=3)
    chunks = adapter.feed(AgentEvent.TURN_START, None)
    wake = _payload(chunks[0])
    assert wake["type"] == "data-nova-wake"
    assert wake["data"]["variant"] == "steer"
    assert wake["data"]["count"] == 3


def test_wake_frame_without_count_for_subagent() -> None:
    adapter = AISDKStreamAdapter(wake_variant="subagent", wake_text="report")
    chunks = adapter.feed(AgentEvent.TURN_START, None)
    wake = _payload(chunks[0])
    assert wake["data"]["variant"] == "subagent"
    assert "count" not in wake["data"]


class _FakeDataSource:
    def __init__(self, sessions: dict | None = None) -> None:
        self._sessions = (
            sessions
            if sessions is not None
            else {SESSION_ID: {"id": SESSION_ID, "agent_key": "main"}}
        )

    async def get_session(self, session_id: str) -> dict | None:
        return self._sessions.get(session_id)


class _FakeAgent:
    """One scripted turn; optionally polls the inbox like the real loop."""

    def __init__(
        self,
        session_id: str,
        text: str = "answer",
        *,
        started: asyncio.Event | None = None,
        release: asyncio.Event | None = None,
        poll_after_turn_end: bool = False,
    ) -> None:
        self._session_id = session_id
        self._text = text
        self._started = started
        self._release = release
        self._poll_after_turn_end = poll_after_turn_end
        self.calls: list[dict] = []
        self.interrupts = 0
        self.poll_inbox = None

    def interrupt(self) -> None:
        self.interrupts += 1

    async def chat_stream(self, message: str, **kwargs):
        self.calls.append({"message": message, **kwargs})
        session_id = kwargs.get("session_id") or self._session_id
        if self._started is not None:
            self._started.set()
        yield AgentEvent.SESSION, session_id
        yield AgentEvent.TURN_START, None
        yield AgentEvent.TEXT_START, None
        yield AgentEvent.TEXT_DELTA, self._text
        yield AgentEvent.TEXT_END, None
        if self._release is not None:
            await self._release.wait()
        yield AgentEvent.TURN_END, None
        if self._poll_after_turn_end and self.poll_inbox is not None:
            injected = await self.poll_inbox(session_id)
            if injected:
                yield (
                    AgentEvent.STEER,
                    {
                        "message_ids": [f"m{i}" for i in range(len(injected))],
                        "count": len(injected),
                        "text": "\n\n".join(item.content for item in injected),
                        "display_text": "\n\n".join(
                            item.display_text or item.content for item in injected
                        ),
                    },
                )
        yield AgentEvent.DONE, {"reason": "", "content": self._text}


def _make_service(**kwargs) -> ChatService:
    return ChatService(
        settings=get_settings(),
        data_source=kwargs.get("data_source", _FakeDataSource()),
        request_registry=kwargs.get("request_registry", RequestRegistry()),
        stream_buffer=kwargs.get("stream_buffer", StreamBuffer()),
    )


def _install_build(monkeypatch, agents: list[_FakeAgent]) -> list[dict]:
    captured: list[dict] = []
    queue = list(agents)

    async def _fake_build_agent(**kwargs):
        captured.append(kwargs)
        agent = queue.pop(0)
        agent.poll_inbox = kwargs.get("poll_inbox")
        return agent

    monkeypatch.setattr(chat_service_module, "build_agent", _fake_build_agent)
    return captured


def _spy_turns(service: ChatService) -> list:
    seen: list = []
    original = service.chat_stream_ai_sdk

    async def _spy(request):
        seen.append(request)
        async for chunk in original(request):
            yield chunk

    service.chat_stream_ai_sdk = _spy  # type: ignore[method-assign]
    return seen


@pytest.mark.asyncio
async def test_poll_inbox_is_wired_to_build_agent(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    service = _make_service()
    agent = _FakeAgent(SESSION_ID)
    captured = _install_build(monkeypatch, [agent])

    chunks = await _drain(
        service.chat_stream_ai_sdk(ChatRequest(session_id=SESSION_ID, message="hi"))
    )
    assert chunks and chunks[-1].endswith(b"data: [DONE]\n\n")

    assert len(captured) == 1
    assert captured[0]["poll_inbox"] == service.steer_inbox.drain


@pytest.mark.asyncio
async def test_idle_steer_kicks_turn_with_steer_message(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    service = _make_service()
    agent = _FakeAgent(SESSION_ID)
    _install_build(monkeypatch, [agent])
    seen = _spy_turns(service)

    position, _item_id = await service.steer(
        SESSION_ID, SteerItem(message="go deeper")
    )
    assert position == 1
    await _wait_until(lambda: not service._steer_kicks and agent.calls)

    assert len(agent.calls) == 1
    assert "go deeper" in agent.calls[0]["message"]
    assert agent.calls[0]["message_variant"] == "steer"
    assert len(seen) == 1
    assert seen[0].metadata["steer"] is True
    assert seen[0].metadata["steer_count"] == 1
    assert len(seen[0].metadata["steer_ids"]) == 1
    assert not service.steer_inbox.has_pending(SESSION_ID)
    assert await service.request_registry.slot_state(SESSION_ID) == "done"


@pytest.mark.asyncio
async def test_busy_turn_receives_steer_through_poll(monkeypatch, tmp_path) -> None:
    """A steer queued mid-turn is drained by the loop, not a second turn."""
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    service = _make_service()
    started = asyncio.Event()
    release = asyncio.Event()
    agent = _FakeAgent(
        SESSION_ID, started=started, release=release, poll_after_turn_end=True
    )
    _install_build(monkeypatch, [agent])

    turn = asyncio.create_task(
        _drain(
            service.chat_stream_ai_sdk(ChatRequest(session_id=SESSION_ID, message="hi"))
        )
    )
    await asyncio.wait_for(started.wait(), timeout=10)

    position, _item_id = await service.steer(
        SESSION_ID, SteerItem(message="actually this")
    )
    assert position == 1
    release.set()
    chunks = await asyncio.wait_for(turn, timeout=10)

    assert agent.interrupts == 0
    assert len(agent.calls) == 1
    body = b"".join(chunks).decode("utf-8")
    assert '"type":"data-nova-steer"' in body
    assert "actually this" in body
    assert not service.steer_inbox.has_pending(SESSION_ID)


@pytest.mark.asyncio
async def test_late_steer_kicks_second_turn(monkeypatch, tmp_path) -> None:
    """A steer past the last poll starts a follow-up turn after DONE."""
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    service = _make_service()
    started = asyncio.Event()
    release = asyncio.Event()
    first = _FakeAgent(SESSION_ID, text="first", started=started, release=release)
    second = _FakeAgent(SESSION_ID, text="second")
    _install_build(monkeypatch, [first, second])
    seen = _spy_turns(service)

    turn = asyncio.create_task(
        _drain(
            service.chat_stream_ai_sdk(ChatRequest(session_id=SESSION_ID, message="hi"))
        )
    )
    await asyncio.wait_for(started.wait(), timeout=10)

    position, _item_id = await service.steer(
        SESSION_ID, SteerItem(message="one more thing")
    )
    assert position == 1
    # The kick must observe the busy slot and stand down before turn 1 ends.
    await _wait_until(lambda: not service._steer_kicks)
    assert len(first.calls) == 1

    release.set()
    await asyncio.wait_for(turn, timeout=10)
    await _wait_until(lambda: not service._steer_kicks and len(second.calls) == 1)

    assert first.interrupts == 0
    assert len(seen) == 2
    assert "one more thing" in second.calls[0]["message"]
    assert second.calls[0]["message_variant"] == "steer"
    assert seen[1].metadata["steer"] is True
    assert seen[1].metadata["steer_count"] == 1
    assert len(seen[1].metadata["steer_ids"]) == 1


@pytest.mark.asyncio
async def test_steer_turn_merges_multiple_items(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    service = _make_service()
    agent = _FakeAgent(SESSION_ID)
    _install_build(monkeypatch, [agent])
    seen = _spy_turns(service)

    def _doc(i: int) -> AttachmentData:
        return AttachmentData(
            id=f"d{i}",
            type="document",
            name="n.txt",
            content=[{"type": "text", "text": f"doc{i}"}],
        )

    service.steer_inbox.enqueue(
        SESSION_ID, SteerItem(message="a", attachments=[_doc(1)])
    )
    service.steer_inbox.enqueue(
        SESSION_ID, SteerItem(message="b", display_text="B", attachments=[_doc(2)])
    )
    await service._steer_turn_loop(SESSION_ID)

    assert len(agent.calls) == 1
    assert agent.calls[0]["message"] == "a\n\nb"
    assert agent.calls[0]["display_text"] == "a\n\nB"
    assert len(agent.calls[0]["attachments"]) == 2
    assert seen[0].metadata["steer"] is True
    assert seen[0].metadata["steer_count"] == 2
    assert len(seen[0].metadata["steer_ids"]) == 2


def _route_app(monkeypatch, tmp_path, name: str, sessions: dict | None = None):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / name))
    app = create_app(settings=get_settings())
    service = app.state.context.chat_service
    fake_source = _FakeDataSource(sessions)
    service._data_source = fake_source
    service.session_service._data_source = fake_source
    calls: list = []

    async def _stub(request):
        calls.append(request)
        yield AgentEvent.SESSION, request.session_id
        yield AgentEvent.TURN_START, None
        yield AgentEvent.TURN_END, None
        yield AgentEvent.DONE, {"reason": "", "content": "ok"}

    service._agent_event_stream = _stub
    return app, service, calls


def test_steer_route_queues_and_delivers(monkeypatch, tmp_path) -> None:
    app, service, calls = _route_app(monkeypatch, tmp_path, "home-route")
    client = TestClient(app)

    response = client.post(
        f"/api/sessions/{SESSION_ID}/steer", json={"message": "redirect"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "steering"
    assert body["position"] == 1
    assert body["item_id"]

    deadline = time.monotonic() + 10
    while not any("redirect" in call.message for call in calls):
        assert time.monotonic() < deadline, "steer turn never ran"
        time.sleep(0.02)
    assert not service.steer_inbox.has_pending(SESSION_ID)


def test_steer_route_unknown_session_is_404(monkeypatch, tmp_path) -> None:
    app, _, _ = _route_app(monkeypatch, tmp_path, "home-404", sessions={})
    client = TestClient(app)

    response = client.post("/api/sessions/gone/steer", json={"message": "x"})
    assert response.status_code == 404


def test_steer_route_full_inbox_is_409(monkeypatch, tmp_path) -> None:
    app, service, _ = _route_app(monkeypatch, tmp_path, "home-409")
    for index in range(20):
        service.steer_inbox.enqueue(SESSION_ID, SteerItem(message=f"m{index}"))
    client = TestClient(app)

    response = client.post(
        f"/api/sessions/{SESSION_ID}/steer", json={"message": "overflow"}
    )
    assert response.status_code == 409


def test_cancel_route_withdraws_a_queued_steer(monkeypatch, tmp_path) -> None:
    app, service, _ = _route_app(monkeypatch, tmp_path, "home-cancel")
    item = SteerItem(message="withdraw me")
    service.steer_inbox.enqueue(SESSION_ID, item)
    client = TestClient(app)

    response = client.delete(f"/api/sessions/{SESSION_ID}/steer/{item.id}")

    assert response.status_code == 200
    assert response.json() == {"status": "cancelled", "item_id": item.id}
    assert not service.steer_inbox.has_pending(SESSION_ID)


def test_cancel_route_unknown_item_is_404(monkeypatch, tmp_path) -> None:
    app, _, _ = _route_app(monkeypatch, tmp_path, "home-cancel-404")
    client = TestClient(app)

    response = client.delete(f"/api/sessions/{SESSION_ID}/steer/gone")

    assert response.status_code == 404


def test_cancel_route_unknown_session_is_404(monkeypatch, tmp_path) -> None:
    app, _, _ = _route_app(monkeypatch, tmp_path, "home-cancel-gone", sessions={})
    client = TestClient(app)

    response = client.delete("/api/sessions/gone/steer/x")

    assert response.status_code == 404


def test_steer_frame_carries_server_ids() -> None:
    adapter = AISDKStreamAdapter(wake_ids=["a", "b"])
    (chunk,) = adapter.feed(
        AgentEvent.STEER,
        {
            "message_ids": ["m1", "m2"],
            "count": 2,
            "text": "x",
            "display_text": "x",
        },
    )
    frame = _payload(chunk)
    assert frame["data"]["ids"] == ["a", "b"]
