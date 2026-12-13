"""Unattended (headless) turns: preemption by users and approval expiry.

A headless turn (auto-wake / scheduled / goal resume) runs with nobody
watching, so two attended-turn rules do not apply to it: it must yield the
slot when a user message arrives, and its approvals must expire instead of
parking the turn until the slot reaper finds it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request

import nova.tools.approval as approval_module
from nova.server.chat_stream import ChatStreamOrchestrator
from nova.server.headless_turn import start_headless_turn
from nova.server.request_registry import _RESERVED, RequestRegistry
from nova.server.schemas import ChatRequest
from nova.server.stream_buffer import StreamBuffer
from nova.tools.approval import UNATTENDED, ApprovalManager


class _FakeAgent:
    def __init__(self) -> None:
        self.interrupted = False

    def interrupt(self) -> None:
        self.interrupted = True


def _http_request(chat_service: Any) -> Request:
    app = FastAPI()
    app.state.context = SimpleNamespace(chat_service=chat_service)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [],
        "app": app,
    }
    return Request(scope)


class _GateChatService:
    """Minimal ChatService double for the stream gate under test."""

    def __init__(self, registry: RequestRegistry) -> None:
        self._request_registry = registry
        self._stream_buffer = StreamBuffer()

    async def chat_stream_ai_sdk(self, request: ChatRequest):  # type: ignore[no-untyped-def]
        return
        yield  # pragma: no cover - makes this an async generator


class _HeadlessChatService:
    """Mimics the real register(origin=...) flow of chat_stream_ai_sdk."""

    def __init__(self, registry: RequestRegistry) -> None:
        self.request_registry = registry
        self.seen_origins: list[str] = []
        self._data_source = _FakeDataSource()

    async def _get_data_source(self):  # type: ignore[no-untyped-def]
        return self._data_source

    async def chat_stream_ai_sdk(self, request, origin: str = "user"):  # type: ignore[no-untyped-def]
        self.seen_origins.append(origin)
        agent = _FakeAgent()
        await self.request_registry.register(request.session_id, agent, origin=origin)
        await self.request_registry.mark_done(request.session_id)
        return
        yield  # pragma: no cover - makes this an async generator


class _FakeDataSource:
    async def get_session(self, session_id: str) -> dict | None:
        return {"agent_key": "main"}


# ── interrupt_if_headless ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_interrupt_if_headless_ignores_user_slots() -> None:
    registry = RequestRegistry()
    agent = _FakeAgent()
    assert await registry.try_register("s1", agent, origin="user") is True

    assert await registry.interrupt_if_headless("s1") is False

    assert agent.interrupted is False
    assert await registry.slot_state("s1") == "active"


@pytest.mark.asyncio
async def test_interrupt_if_headless_misses_empty_slots() -> None:
    registry = RequestRegistry()

    assert await registry.interrupt_if_headless("gone") is False


@pytest.mark.asyncio
async def test_user_turn_preempts_headless_slot() -> None:
    registry = RequestRegistry()
    old = _FakeAgent()
    assert await registry.try_register("s1", old, origin="headless") is True

    assert await registry.interrupt_if_headless("s1") is True
    assert old.interrupted is True

    await registry.wait_free("s1")
    new = _FakeAgent()
    assert await registry.try_register("s1", new) is True
    assert await registry.slot_origin("s1") == "user"


@pytest.mark.asyncio
async def test_register_keeps_reservation_origin_when_unset() -> None:
    registry = RequestRegistry()
    assert await registry.try_register("s1", _RESERVED, origin="headless") is True

    await registry.register("s1", _FakeAgent())

    assert await registry.slot_origin("s1") == "headless"


# ── the stream gate ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_user_message_preempts_headless_turn_at_the_gate() -> None:
    registry = RequestRegistry()
    old = _FakeAgent()
    assert await registry.try_register("s1", old, origin="headless") is True
    service = _GateChatService(registry)
    orchestrator = ChatStreamOrchestrator(_http_request(service))

    response = await orchestrator.handle_chat_stream(
        ChatRequest(session_id="s1", message="hi")
    )

    assert old.interrupted is True
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_user_message_against_user_turn_still_409() -> None:
    registry = RequestRegistry()
    assert await registry.try_register("s1", _FakeAgent(), origin="user") is True
    service = _GateChatService(registry)
    orchestrator = ChatStreamOrchestrator(_http_request(service))

    with pytest.raises(HTTPException) as exc_info:
        await orchestrator.handle_chat_stream(
            ChatRequest(session_id="s1", message="hi")
        )

    assert exc_info.value.status_code == 409


# ── unattended approval expiry ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_unattended_approval_expires_as_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.05)
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("rm -rf /", "", session_id="s1", rule="r")

        verdicts: list[bool | None] = []
        async for verdict in manager.wait_with_heartbeat(
            req_id, heartbeat_interval=0.01
        ):
            verdicts.append(verdict)

        assert verdicts and verdicts[-1] is False
        assert manager.get_pending() == []
        assert manager.resolve(req_id, approved=True) is False
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_unattended_expiry_does_not_abort_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.05)
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("rm -rf /", "", session_id="s1", rule="r")
        abort = asyncio.Event()

        verdicts: list[bool | None] = []
        async for verdict in manager.wait_with_heartbeat(
            req_id, heartbeat_interval=0.01, abort_event=abort
        ):
            verdicts.append(verdict)

        assert verdicts[-1] is False
        assert abort.is_set() is False
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_attended_approval_still_waits_forever() -> None:
    manager = ApprovalManager()
    req_id = manager.pre_request("rm -rf /", "", session_id="s1", rule="r")
    abort = asyncio.Event()

    async def consume() -> list[bool | None]:
        seen: list[bool | None] = []
        async for tick in manager.wait_with_heartbeat(
            req_id, heartbeat_interval=0.01, abort_event=abort
        ):
            seen.append(tick)
        return seen

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    assert manager.get_pending() != [], "no timeout may refuse an attended prompt"
    abort.set()
    seen = await asyncio.wait_for(task, timeout=2)

    assert all(tick is None for tick in seen), "the abort ends with no verdict"
    assert manager.get_pending() == []


# ── headless turn registers its origin ────────────────────────────────


@pytest.mark.asyncio
async def test_headless_turn_registers_headless_origin() -> None:
    registry = RequestRegistry()
    service = _HeadlessChatService(registry)

    started = await start_headless_turn(service, "p1", "result", {})

    assert started is True
    assert service.seen_origins == ["headless"]
    assert await registry.slot_origin("p1") == "headless"


# ── the unattended flag is set and restored without tokens ─────────────


class _StreamStub:
    """Borrows the real generator so its ``finally`` runs on close."""

    chat_stream_ai_sdk = None

    async def _chat_stream_turn(self, request: ChatRequest, **kwargs: Any):
        yield b"one"
        yield b"two"


def _bound_stream(origin: str = "headless"):
    from nova.server.chat_service import ChatService

    stub = _StreamStub()
    stub.chat_stream_ai_sdk = ChatService.chat_stream_ai_sdk.__get__(stub)
    return stub.chat_stream_ai_sdk(
        ChatRequest(session_id="s1", message="hi"), origin=origin
    )


@pytest.mark.asyncio
async def test_stream_restores_the_unattended_flag_when_drained() -> None:
    stream = _bound_stream("headless")

    assert [chunk async for chunk in stream] == [b"one", b"two"]
    assert UNATTENDED.get() is False


@pytest.mark.asyncio
async def test_stream_closes_from_another_task_without_raising() -> None:
    stream = _bound_stream("headless")

    assert await anext(stream) == b"one"
    # A client disconnect can finalize the generator in another task; resetting
    # a ContextVar token there raised "created in a different Context".
    await asyncio.create_task(stream.aclose())
