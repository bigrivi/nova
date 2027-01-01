"""Generic background-task auto-wake and ACP streaming tests."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from acp.schema import AgentMessageChunk

from nova.acp.agent import NovaAcpAgent
from nova.acp.state import AcpSession
from nova.server.auto_wake import TaskAutoWake
from nova.server.request_registry import RequestRegistry


class _DataSource:
    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        if session_id == "sid":
            return {"id": session_id, "agent_key": "main"}
        return None


class _Chat:
    def __init__(self, reply: str = "WAKE_DONE") -> None:
        self.reply = reply
        self.requests: list[tuple[object, str]] = []
        self.request_registry = RequestRegistry()
        self._data_source = _DataSource()

    async def _get_data_source(self) -> _DataSource:
        return self._data_source

    async def chat_stream_ai_sdk(self, request: object, origin: str = "user"):
        self.requests.append((request, origin))
        yield f"data: {json.dumps({'type': 'start'})}\n\n".encode()
        yield f"data: {json.dumps({'type': 'text-delta', 'delta': self.reply})}\n\n".encode()
        yield f"data: {json.dumps({'type': 'finish'})}\n\n".encode()
        session_id = getattr(request, "session_id", None)
        if session_id:
            await self.request_registry.mark_done(session_id)

    async def interrupt(self, session_id: str) -> bool:
        del session_id
        return True


class _Connection:
    def __init__(self) -> None:
        self.updates: list[tuple[str, object]] = []

    async def session_update(self, session_id: str, update: object) -> None:
        self.updates.append((session_id, update))


class _TaskManager:
    def __init__(self) -> None:
        self.listener: Any = None

    def set_completion_listener(self, listener: Any) -> None:
        self.listener = listener


def _completion(record: dict[str, Any]) -> SimpleNamespace:
    defaults = {
        "background": True,
        "status": "succeeded",
        "session_id": "sid",
        "task_id": "task-1",
        "kind": "subagent",
        "output_tail": "",
        "result": "SUBAGENT_OK",
        "error": "",
        "exit_code": 0,
        "label": "delegate:helper",
        "metadata": {"target": "helper"},
    }
    defaults.update(record)
    return SimpleNamespace(**defaults)


def _agent_with_session(service: _Chat) -> tuple[NovaAcpAgent, _Connection]:
    agent = NovaAcpAgent(chat_service=service)  # type: ignore[arg-type]
    conn = _Connection()
    agent.on_connect(conn)  # type: ignore[arg-type]
    agent._sessions["sid"] = AcpSession(cwd="/tmp", agent_key="main")
    return agent, conn


@pytest.mark.asyncio
async def test_headless_turn_streams_parts_through_observer() -> None:
    service = _Chat("WAKE_DONE")
    seen: list[dict[str, Any]] = []

    async def on_part(part: dict[str, Any]) -> None:
        seen.append(part)

    from nova.server.headless_turn import start_headless_turn

    started = await start_headless_turn(
        service,  # type: ignore[arg-type]
        "sid",
        "[subagent:helper status=done]\nSUBAGENT_WAKE_OK",
        {"from_subagent": True},
        on_part=on_part,
    )

    assert started is True
    assert [part["type"] for part in seen] == ["start", "text-delta", "finish"]
    request, origin = service.requests[-1]
    assert origin == "headless"
    assert request.session_id == "sid"
    assert "SUBAGENT_WAKE_OK" in request.message


@pytest.mark.asyncio
async def test_acp_background_parts_become_session_updates() -> None:
    service = _Chat("WAKE_DONE")
    agent, conn = _agent_with_session(service)
    state = agent._sessions["sid"]

    await agent.handle_background_part("sid", {"type": "start"})
    await agent.handle_background_part(
        "sid", {"type": "text-delta", "delta": "WAKE_DONE"}
    )
    await agent.handle_background_part("sid", {"type": "finish"})

    assert state.cancel.is_set() is False
    assert "sid" not in agent._background_translators
    messages = [
        update.content.text
        for session_id, update in conn.updates
        if session_id == "sid" and isinstance(update, AgentMessageChunk)
    ]
    assert messages == ["WAKE_DONE"]


@pytest.mark.asyncio
async def test_acp_background_part_dropped_for_unknown_or_locked_session() -> None:
    service = _Chat("WAKE_DONE")
    agent, conn = _agent_with_session(service)

    await agent.handle_background_part("missing", {"type": "text-delta", "delta": "x"})
    assert conn.updates == []

    state = agent._sessions["sid"]
    async with state.lock:
        await agent.handle_background_part("sid", {"type": "text-delta", "delta": "x"})
    assert conn.updates == []


@pytest.mark.asyncio
async def test_generic_auto_wake_streams_to_observer() -> None:
    service = _Chat("SUBAGENT_DONE")
    manager = _TaskManager()
    observed: list[tuple[str, dict[str, Any]]] = []

    async def on_part(session_id: str, part: dict[str, Any]) -> None:
        observed.append((session_id, part))

    runtime = TaskAutoWake(
        service,  # type: ignore[arg-type]
        task_manager=manager,  # type: ignore[arg-type]
        on_part=on_part,
    )
    runtime.start()
    try:
        assert manager.listener is not None
        manager.listener(_completion({}))
        for _ in range(200):
            if service.requests:
                break
            await asyncio.sleep(0.01)
        assert len(service.requests) == 1
        request, origin = service.requests[0]
        assert origin == "headless"
        assert request.metadata.get("from_subagent") is True
        assert "[subagent:helper status=done]" in request.message
        assert "SUBAGENT_OK" in request.message
        assert [part["type"] for _, part in observed] == [
            "start",
            "text-delta",
            "finish",
        ]
        assert {session_id for session_id, _ in observed} == {"sid"}
    finally:
        await runtime.close()
    assert manager.listener is None


@pytest.mark.asyncio
async def test_acp_runtime_auto_wake_translates_background_turn() -> None:
    service = _Chat("SUBAGENT_DONE")
    agent, conn = _agent_with_session(service)
    manager = _TaskManager()
    runtime = TaskAutoWake(
        service,  # type: ignore[arg-type]
        task_manager=manager,  # type: ignore[arg-type]
        on_part=agent.handle_background_part,
    )
    runtime.start()
    try:
        manager.listener(_completion({}))
        for _ in range(200):
            messages = [
                update.content.text
                for session_id, update in conn.updates
                if session_id == "sid" and isinstance(update, AgentMessageChunk)
            ]
            if messages:
                break
            await asyncio.sleep(0.01)
        assert messages == ["SUBAGENT_DONE"]
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_auto_wake_skips_completion_for_unserved_session() -> None:
    service = _Chat("NEVER")
    manager = _TaskManager()
    runtime = TaskAutoWake(
        service,  # type: ignore[arg-type]
        task_manager=manager,  # type: ignore[arg-type]
        can_start=lambda session_id: session_id == "other",
    )
    runtime.start()
    try:
        manager.listener(_completion({}))
        await asyncio.sleep(0.05)
        assert service.requests == []
    finally:
        await runtime.close()


class _Owner:
    async def interrupt(self) -> None:
        return None


@pytest.mark.asyncio
async def test_acquire_user_slot_preempts_headless_turn() -> None:
    registry = RequestRegistry()
    assert await registry.try_register("sid", _Owner(), origin="headless") is True

    assert await registry.acquire_user_slot("sid") is True
    assert await registry.slot_state("sid") == "active"

    assert await registry.acquire_user_slot("sid") is False
