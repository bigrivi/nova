"""execute_subagent: the sub-agent body that was migrated off SubAgentJobManager.

These lock the parts that only exist because the runner moved into a task
executor: spawn-depth propagation, child-session creation, metadata the parent
can query, and every terminal branch of the event stream.
"""

from __future__ import annotations

import asyncio

import pytest
from novakit.events import AgentEvent

from nova.agent.spawn import SPAWN_DEPTH
from nova.tasks.executors import SubagentExecutor
from nova.tasks.models import TaskExecutionResult


class _FakeSession:
    def __init__(self, sid: str) -> None:
        self.id = sid


class _FakeSessionManager:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def create_session(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeSession("child-from-manager")


class _FakeAgent:
    """Replays a fixed event script and records the chat_stream call."""

    def __init__(self, events):
        self._events = list(events)
        self.calls: list[dict] = []

    async def chat_stream(self, **kwargs):
        self.calls.append(kwargs)
        for event, data in self._events:
            yield event, data


class _RecordingContext:
    """Minimal TaskExecutionContext that keeps what the executor set."""

    def __init__(self) -> None:
        self.metadata: dict[str, object] = {}
        self.output: list[str] = []

    def write_output(self, text: str) -> None:
        self.output.append(text)

    def update_progress(self, progress, message=None) -> None:
        pass

    def set_metadata(self, key: str, value: object) -> None:
        self.metadata[key] = value


@pytest.fixture(autouse=True)
def _parent_route_rows(monkeypatch):
    rows: dict[str, dict[str, object] | None] = {}

    class _Source:
        async def get_session(self, session_id: str):
            return rows.get(session_id)

    async def _get_source():
        return _Source()

    monkeypatch.setattr("nova.db.get_default_data_source", _get_source)
    return rows


def _wire(monkeypatch, agent, session_manager):
    import nova.app.runtime as runtime_mod
    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod

    async def _build_agent(**kwargs):
        _build_agent.kwargs = kwargs
        return agent

    _build_agent.kwargs = None
    monkeypatch.setattr(runtime_mod, "build_agent", _build_agent)
    monkeypatch.setattr(session_mod, "get_session_manager", lambda: session_manager)
    # An app created earlier in this process binds the real ChatService
    # provider; these cases exercise the direct fallback, so unbind it.
    monkeypatch.setattr(service_ref_mod, "_provider", None)
    return _build_agent


def _args(**overrides):
    base = {
        "target": "coder",
        "task_message": "do the thing",
        "depth": 2,
        "workspace": "/tmp/ws",
        "parent_session_id": "parent-1",
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_completes_and_reports_child_session(monkeypatch) -> None:
    agent = _FakeAgent(
        [
            (AgentEvent.TEXT_DELTA, "part one "),
            (AgentEvent.TEXT_DELTA, "part two"),
            (AgentEvent.DONE, {"reason": "completed", "content": "part one part two"}),
        ]
    )
    sessions = _FakeSessionManager()
    _wire(monkeypatch, agent, sessions)
    context = _RecordingContext()

    result = await SubagentExecutor().execute(_args(), context)

    assert isinstance(result, TaskExecutionResult)
    assert result.success is True
    assert result.result == "part one part two"
    # The child id must come from the session manager, not be invented here.
    assert context.metadata["child_session_id"] == "child-from-manager"
    assert context.metadata["target"] == "coder"


@pytest.mark.asyncio
async def test_task_title_uses_collapsed_description(monkeypatch) -> None:
    agent = _FakeAgent([(AgentEvent.DONE, {"reason": "completed", "content": "ok"})])
    _wire(monkeypatch, agent, _FakeSessionManager())
    context = _RecordingContext()

    await SubagentExecutor().execute(
        _args(description="  Fix   the\nlogin  bug  "), context
    )

    assert context.metadata["task_title"] == "Fix the login bug"


@pytest.mark.asyncio
async def test_task_title_falls_back_to_task_message(monkeypatch) -> None:
    agent = _FakeAgent([(AgentEvent.DONE, {"reason": "completed", "content": "ok"})])
    _wire(monkeypatch, agent, _FakeSessionManager())
    context = _RecordingContext()

    await SubagentExecutor().execute(
        _args(task_message="  do   the\nthing  now "), context
    )

    assert context.metadata["task_title"] == "do the thing now"


@pytest.mark.asyncio
async def test_child_session_is_linked_to_the_parent(monkeypatch) -> None:
    agent = _FakeAgent([(AgentEvent.DONE, {"reason": "completed", "content": "ok"})])
    sessions = _FakeSessionManager()
    _wire(monkeypatch, agent, sessions)

    await SubagentExecutor().execute(_args(), _RecordingContext())

    call = sessions.calls[0]
    assert call["parent_id"] == "parent-1"
    assert call["agent_key"] == "coder"
    assert call["first_message"] == "do the thing"
    assert call["workspace_dir"] == "/tmp/ws"
    assert call["persist"] is True


@pytest.mark.asyncio
async def test_spawn_depth_is_propagated_to_the_child(monkeypatch) -> None:
    agent = _FakeAgent([(AgentEvent.DONE, {"reason": "completed", "content": "ok"})])
    _wire(monkeypatch, agent, _FakeSessionManager())
    token = SPAWN_DEPTH.set(0)
    try:
        await SubagentExecutor().execute(_args(depth=2), _RecordingContext())
        # The executor sets depth for the child's own delegation ceiling.
        assert SPAWN_DEPTH.get() == 2
    finally:
        SPAWN_DEPTH.reset(token)


@pytest.mark.asyncio
async def test_child_agent_is_built_as_a_sub_agent(monkeypatch) -> None:
    agent = _FakeAgent([(AgentEvent.DONE, {"reason": "completed", "content": "ok"})])
    build_agent = _wire(monkeypatch, agent, _FakeSessionManager())

    await SubagentExecutor().execute(_args(depth=3), _RecordingContext())

    assert build_agent.kwargs == {
        "agent_key": "coder",
        "is_sub_agent": True,
        "depth": 3,
        "workspace_dir": "/tmp/ws",
    }


@pytest.mark.asyncio
async def test_direct_path_inherits_parent_route(
    monkeypatch, _parent_route_rows
) -> None:
    _parent_route_rows["parent-1"] = {
        "provider": "opencode-go",
        "model": "deepseek-v4.1-flash",
        "reasoning_effort": "high",
    }
    agent = _FakeAgent([(AgentEvent.DONE, {"reason": "completed", "content": "ok"})])
    build_agent = _wire(monkeypatch, agent, _FakeSessionManager())

    await SubagentExecutor().execute(_args(), _RecordingContext())

    assert build_agent.kwargs["provider"] == "opencode-go"
    assert build_agent.kwargs["model"] == "deepseek-v4.1-flash"
    assert build_agent.kwargs["reasoning_effort"] == "high"


@pytest.mark.asyncio
async def test_text_deltas_accumulate_when_done_carries_no_content(
    monkeypatch,
) -> None:
    agent = _FakeAgent(
        [
            (AgentEvent.TEXT_DELTA, "hello "),
            (AgentEvent.TEXT_DELTA, "world"),
            (AgentEvent.DONE, {"reason": "completed"}),
        ]
    )
    _wire(monkeypatch, agent, _FakeSessionManager())

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is True
    assert result.result == "hello world"


@pytest.mark.asyncio
async def test_non_completed_reason_is_a_failure(monkeypatch) -> None:
    agent = _FakeAgent(
        [
            (AgentEvent.TEXT_DELTA, "partial"),
            (AgentEvent.DONE, {"reason": "stopped", "content": "partial"}),
        ]
    )
    _wire(monkeypatch, agent, _FakeSessionManager())

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is False
    assert "stopped" in (result.error or "")
    assert result.result == "partial"


@pytest.mark.asyncio
async def test_error_event_is_a_failure(monkeypatch) -> None:
    agent = _FakeAgent(
        [
            (AgentEvent.TEXT_DELTA, "before boom"),
            (AgentEvent.ERROR, "provider exploded"),
        ]
    )
    _wire(monkeypatch, agent, _FakeSessionManager())

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is False
    assert "provider exploded" in (result.error or "")
    assert result.result == "before boom"


@pytest.mark.asyncio
async def test_cancellation_propagates(monkeypatch) -> None:
    """Interrupting the parent cancels the delegation (decision 4)."""
    started = asyncio.Event()

    class _HangingAgent:
        async def chat_stream(self, **kwargs):
            started.set()
            await asyncio.Event().wait()
            yield AgentEvent.DONE, {}  # pragma: no cover

    _wire(monkeypatch, _HangingAgent(), _FakeSessionManager())
    task = asyncio.create_task(SubagentExecutor().execute(_args(), _RecordingContext()))
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class _FakeChatService:
    """Records the turn call and replays fixed AI-SDK frames."""

    def __init__(self, frames: list[bytes]) -> None:
        from nova.server.request_registry import RequestRegistry

        self.request_registry = RequestRegistry()
        self._frames = list(frames)
        self.calls: list[dict] = []

    async def chat_stream_ai_sdk(self, request, **kwargs):
        self.calls.append({"request": request, **kwargs})
        for frame in self._frames:
            yield frame


def _frames(*parts: dict) -> list[bytes]:
    from nova.server.ai_sdk_stream import encode_ai_sdk_done, encode_ai_sdk_sse

    return [encode_ai_sdk_sse(part) for part in parts] + [encode_ai_sdk_done()]


@pytest.mark.asyncio
async def test_chat_service_path_streams_text_to_result(monkeypatch) -> None:
    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod

    frames = _frames(
        {"type": "text-start", "id": "t"},
        {"type": "text-delta", "id": "t", "delta": "hello "},
        {"type": "text-delta", "id": "t", "delta": "world"},
        {"type": "text-end", "id": "t"},
        {"type": "finish"},
    )
    fake = _FakeChatService(frames)
    monkeypatch.setattr(
        session_mod, "get_session_manager", lambda: _FakeSessionManager()
    )
    monkeypatch.setattr(service_ref_mod, "_provider", lambda: fake)

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is True
    assert result.result == "hello world"
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["is_sub_agent"] is True
    assert call["spawn_depth"] == 2
    request = call["request"]
    assert request.session_id == "child-from-manager"
    assert request.agent_key == "coder"
    assert request.workspace_dir == "/tmp/ws"
    assert request.message == "do the thing"


@pytest.mark.asyncio
async def test_chat_service_path_inherits_parent_route(
    monkeypatch, _parent_route_rows
) -> None:
    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod

    _parent_route_rows["parent-1"] = {
        "provider": "opencode-go",
        "model": "deepseek-v4.1-flash",
        "reasoning_effort": "high",
    }
    frames = _frames({"type": "text-delta", "delta": "ok"}, {"type": "finish"})
    fake = _FakeChatService(frames)
    monkeypatch.setattr(
        session_mod, "get_session_manager", lambda: _FakeSessionManager()
    )
    monkeypatch.setattr(service_ref_mod, "_provider", lambda: fake)

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is True
    request = fake.calls[0]["request"]
    assert request.provider == "opencode-go"
    assert request.model == "deepseek-v4.1-flash"
    assert request.reasoning_effort == "high"


@pytest.mark.asyncio
async def test_chat_service_path_error_frame_is_a_failure(monkeypatch) -> None:
    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod

    frames = _frames(
        {"type": "text-start", "id": "t"},
        {"type": "text-delta", "id": "t", "delta": "before boom"},
        {"type": "error", "errorText": "provider exploded"},
    )
    fake = _FakeChatService(frames)
    monkeypatch.setattr(
        session_mod, "get_session_manager", lambda: _FakeSessionManager()
    )
    monkeypatch.setattr(service_ref_mod, "_provider", lambda: fake)

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is False
    assert "provider exploded" in (result.error or "")
    assert result.result == "before boom"


@pytest.mark.asyncio
async def test_chat_service_path_busy_child_session_is_a_failure(monkeypatch) -> None:
    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod
    from nova.server.request_registry import _RESERVED

    frames = _frames({"type": "finish"})
    fake = _FakeChatService(frames)
    assert await fake.request_registry.try_register("child-from-manager", _RESERVED)
    monkeypatch.setattr(
        session_mod, "get_session_manager", lambda: _FakeSessionManager()
    )
    monkeypatch.setattr(service_ref_mod, "_provider", lambda: fake)

    try:
        result = await SubagentExecutor().execute(_args(), _RecordingContext())
    finally:
        await fake.request_registry.mark_done("child-from-manager")

    assert result.success is False
    assert fake.calls == []


@pytest.mark.asyncio
async def test_chat_service_path_input_required_is_a_failure(monkeypatch) -> None:
    import json

    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod

    message = json.dumps({"questions": [{"id": "q1"}]})
    frames = _frames(
        {"type": "text-delta", "id": "t", "delta": "partial"},
        {"type": "data-nova-input-required", "data": {"message": message}},
        {"type": "finish"},
    )
    fake = _FakeChatService(frames)
    monkeypatch.setattr(
        session_mod, "get_session_manager", lambda: _FakeSessionManager()
    )
    monkeypatch.setattr(service_ref_mod, "_provider", lambda: fake)

    result = await SubagentExecutor().execute(_args(), _RecordingContext())

    assert result.success is False
    assert "requires_input" in (result.error or "")
    assert result.result == "partial"


@pytest.mark.asyncio
async def test_agent_event_stream_forwards_sub_agent_kwargs(monkeypatch) -> None:
    from nova.server.chat_service import ChatService
    from nova.server.schemas import ChatRequest
    from nova.settings import get_settings

    seen: dict = {}

    async def _fake_build_agent(**kwargs):
        seen.update(kwargs)

        class _Agent:
            async def chat_stream(self, *args, **_kw):
                yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}

        return _Agent()

    monkeypatch.setattr("nova.server.chat_service.build_agent", _fake_build_agent)
    service = ChatService(settings=get_settings())

    events = [
        event
        async for event in service._agent_event_stream(
            ChatRequest(session_id="s1", message="hi", agent_key="coder"),
            is_sub_agent=True,
            spawn_depth=3,
        )
    ]

    assert events
    assert seen.get("is_sub_agent") is True
    assert seen.get("depth") == 3


@pytest.mark.asyncio
async def test_agent_event_stream_defaults_are_not_a_sub_agent(monkeypatch) -> None:
    from nova.server.chat_service import ChatService
    from nova.server.schemas import ChatRequest
    from nova.settings import get_settings

    seen: dict = {}

    async def _fake_build_agent(**kwargs):
        seen.update(kwargs)

        class _Agent:
            async def chat_stream(self, *args, **_kw):
                yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}

        return _Agent()

    monkeypatch.setattr("nova.server.chat_service.build_agent", _fake_build_agent)
    service = ChatService(settings=get_settings())

    events = [
        event
        async for event in service._agent_event_stream(
            ChatRequest(session_id="s1", message="hi", agent_key="coder")
        )
    ]

    assert events
    assert seen.get("is_sub_agent") is False
    assert seen.get("depth") == 0
