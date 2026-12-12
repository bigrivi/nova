"""SubagentExecutor resume: continuing a task on an existing child session."""

from __future__ import annotations

import pytest
from novakit.events import AgentEvent

from nova.tasks.executors import SubagentExecutor


class _FakeSession:
    def __init__(
        self,
        sid: str,
        *,
        agent_key: str = "coder",
        parent_id: str | None = "parent-1",
        workspace_dir: str | None = "/tmp/ws",
    ) -> None:
        self.id = sid
        self.agent_key = agent_key
        self.parent_id = parent_id
        self.workspace_dir = workspace_dir


class _FakeSessionManager:
    def __init__(self, existing: dict[str, _FakeSession] | None = None) -> None:
        self.existing = existing or {}
        self.created: list[dict] = []
        self.loaded: list[str] = []

    async def load_session(self, session_id: str):
        self.loaded.append(session_id)
        return self.existing.get(session_id)

    async def create_session(self, **kwargs):
        self.created.append(kwargs)
        return _FakeSession("child-from-manager")


class _FakeAgent:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def chat_stream(self, **kwargs):
        self.calls.append(kwargs)
        yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}


class _RecordingContext:
    def __init__(self) -> None:
        self.metadata: dict[str, object] = {}

    def write_output(self, text: str) -> None:
        pass

    def update_progress(self, progress, message=None) -> None:
        pass

    def set_metadata(self, key: str, value: object) -> None:
        self.metadata[key] = value


def _wire(monkeypatch, agent, session_manager):
    import nova.app.runtime as runtime_mod
    import nova.server.service_ref as service_ref_mod
    import nova.session.manager as session_mod

    async def _build_agent(**kwargs):
        return agent

    monkeypatch.setattr(runtime_mod, "build_agent", _build_agent)
    monkeypatch.setattr(session_mod, "get_session_manager", lambda: session_manager)
    monkeypatch.setattr(service_ref_mod, "_provider", None)


def _args(**overrides):
    base = {
        "target": "coder",
        "task_message": "follow up",
        "depth": 2,
        "workspace": "/tmp/ws",
        "parent_session_id": "parent-1",
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_resume_uses_existing_session(monkeypatch) -> None:
    sessions = _FakeSessionManager({"child-9": _FakeSession("child-9")})
    _wire(monkeypatch, _FakeAgent(), sessions)
    context = _RecordingContext()

    result = await SubagentExecutor().execute(
        _args(resume_session_id="child-9"), context
    )

    assert result.success is True
    assert sessions.created == []
    assert sessions.loaded == ["child-9"]
    assert context.metadata["child_session_id"] == "child-9"


@pytest.mark.asyncio
async def test_resume_unknown_session_fails_without_creating(monkeypatch) -> None:
    sessions = _FakeSessionManager({})
    _wire(monkeypatch, _FakeAgent(), sessions)

    result = await SubagentExecutor().execute(
        _args(resume_session_id="missing"), _RecordingContext()
    )

    assert result.success is False
    assert sessions.created == []


@pytest.mark.asyncio
async def test_resume_wrong_parent_fails_without_creating(monkeypatch) -> None:
    sessions = _FakeSessionManager(
        {"child-9": _FakeSession("child-9", parent_id="other-parent")}
    )
    _wire(monkeypatch, _FakeAgent(), sessions)

    result = await SubagentExecutor().execute(
        _args(resume_session_id="child-9"), _RecordingContext()
    )

    assert result.success is False
    assert sessions.created == []


@pytest.mark.asyncio
async def test_resume_wrong_agent_fails_without_creating(monkeypatch) -> None:
    sessions = _FakeSessionManager(
        {"child-9": _FakeSession("child-9", agent_key="explorer")}
    )
    _wire(monkeypatch, _FakeAgent(), sessions)

    result = await SubagentExecutor().execute(
        _args(resume_session_id="child-9"), _RecordingContext()
    )

    assert result.success is False
    assert sessions.created == []


@pytest.mark.asyncio
async def test_resume_wrong_workspace_fails_without_creating(monkeypatch) -> None:
    sessions = _FakeSessionManager(
        {"child-9": _FakeSession("child-9", workspace_dir="/other/ws")}
    )
    _wire(monkeypatch, _FakeAgent(), sessions)

    result = await SubagentExecutor().execute(
        _args(resume_session_id="child-9"), _RecordingContext()
    )

    assert result.success is False
    assert sessions.created == []


@pytest.mark.asyncio
async def test_no_resume_still_creates_session(monkeypatch) -> None:
    sessions = _FakeSessionManager({"child-9": _FakeSession("child-9")})
    _wire(monkeypatch, _FakeAgent(), sessions)
    context = _RecordingContext()

    result = await SubagentExecutor().execute(_args(), context)

    assert result.success is True
    assert len(sessions.created) == 1
    assert sessions.loaded == []
    assert context.metadata["child_session_id"] == "child-from-manager"
