"""Parallel lane orchestration: conflicts, fan-out, and the delegate tool."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from nova.agent.spawn import SPAWN_DEPTH
from nova.tasks.executors.orchestration import (
    OrchestrationExecutor,
    find_write_conflict,
)
from nova.tasks.models import TaskExecutionResult


class _RecordingContext:
    def __init__(self) -> None:
        self.metadata: dict[str, object] = {}

    def write_output(self, text: str) -> None:
        pass

    def update_progress(
        self, progress: float | None, message: str | None = None
    ) -> None:
        pass

    def set_metadata(self, key: str, value: object) -> None:
        self.metadata[key] = value


def _lane(target: str, scope: list[str] | None = None) -> dict[str, Any]:
    lane: dict[str, Any] = {"target": target, "task_message": f"do {target}"}
    if scope is not None:
        lane["write_scope"] = scope
    return lane


def test_no_overlap_returns_none() -> None:
    assert find_write_conflict([_lane("a", ["a/b"]), _lane("b", ["a/c"])]) is None


def test_disjoint_without_scopes_returns_none() -> None:
    assert find_write_conflict([_lane("a"), _lane("b")]) is None


def test_same_path_conflicts() -> None:
    conflict = find_write_conflict([_lane("a", ["src/x"]), _lane("b", ["src/x"])])
    assert conflict is not None
    assert "a" in conflict and "b" in conflict


def test_nested_path_conflicts() -> None:
    conflict = find_write_conflict([_lane("a", ["a/b"]), _lane("b", ["a/b/c"])])
    assert conflict is not None
    assert "a/b" in conflict


def test_sibling_paths_do_not_conflict() -> None:
    assert find_write_conflict([_lane("a", ["a/b"]), _lane("b", ["a/c"])]) is None


def _args(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "lanes": [_lane("coder", ["src/a"]), _lane("writer", ["src/b"])],
        "depth": 1,
        "workspace": None,
        "parent_session_id": "parent-1",
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_execute_aggregates_all_lanes(monkeypatch: pytest.MonkeyPatch) -> None:
    import nova.tasks.executors.orchestration as orch_mod

    seen: list[str] = []

    async def _fake_run(**kwargs: Any) -> tuple[TaskExecutionResult, str | None]:
        seen.append(str(kwargs["target"]))
        await asyncio.sleep(0.01)
        return TaskExecutionResult(
            success=True, result=f"done by {kwargs['target']}"
        ), "sid"

    monkeypatch.setattr(orch_mod, "run_child_agent", _fake_run)

    result = await OrchestrationExecutor().execute(_args(), _RecordingContext())

    assert result.success is True
    assert "## Lane 1: coder - ok" in result.result
    assert "## Lane 2: writer - ok" in result.result
    assert "done by coder" in result.result
    assert "done by writer" in result.result
    assert sorted(seen) == ["coder", "writer"]


@pytest.mark.asyncio
async def test_execute_partial_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    import nova.tasks.executors.orchestration as orch_mod

    async def _fake_run(**kwargs: Any) -> tuple[TaskExecutionResult, str | None]:
        if kwargs["target"] == "coder":
            return TaskExecutionResult(success=True, result="fine"), "sid-1"
        return TaskExecutionResult(success=False, error="boom"), "sid-2"

    monkeypatch.setattr(orch_mod, "run_child_agent", _fake_run)

    result = await OrchestrationExecutor().execute(_args(), _RecordingContext())

    assert result.success is False
    assert result.error == "1 lane(s) failed"
    assert "## Lane 2: writer - failed" in result.result
    assert "ERROR: boom" in result.result


@pytest.mark.asyncio
async def test_execute_exception_becomes_failed_lane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nova.tasks.executors.orchestration as orch_mod

    async def _fake_run(**kwargs: Any) -> tuple[TaskExecutionResult, str | None]:
        if kwargs["target"] == "coder":
            return TaskExecutionResult(success=True, result="fine"), "sid-1"
        raise RuntimeError("lane exploded")

    monkeypatch.setattr(orch_mod, "run_child_agent", _fake_run)

    result = await OrchestrationExecutor().execute(_args(), _RecordingContext())

    assert result.success is False
    assert "failed" in result.result


@pytest.mark.asyncio
async def test_execute_empty_lanes_fails() -> None:
    result = await OrchestrationExecutor().execute(_args(lanes=[]), _RecordingContext())

    assert result.success is False
    assert result.error == "no lanes"


@pytest.mark.asyncio
async def test_execute_conflict_dispatches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nova.tasks.executors.orchestration as orch_mod

    calls: list[Any] = []

    async def _fake_run(**kwargs: Any) -> tuple[TaskExecutionResult, str | None]:
        calls.append(kwargs)
        return TaskExecutionResult(success=True, result="x"), "sid"  # pragma: no cover

    monkeypatch.setattr(orch_mod, "run_child_agent", _fake_run)

    result = await OrchestrationExecutor().execute(
        _args(lanes=[_lane("coder", ["src/same"]), _lane("writer", ["src/same"])]),
        _RecordingContext(),
    )

    assert result.success is False
    assert calls == []


class _FakeDataSource:
    def __init__(self, children: set[str]) -> None:
        self._children = children

    async def get_agent(self, key: str) -> dict[str, Any] | None:
        if key in self._children:
            return {"key": key}
        return None

    async def get_child_agents(self, parent_key: str) -> list[dict[str, Any]]:
        assert parent_key == "main"
        return [{"key": key} for key in sorted(self._children)]


class _FakeSession:
    def __init__(self) -> None:
        self.id = "parent-1"
        self.agent_key = "main"
        self.workspace_dir = "/tmp/ws"


class _FakeSessionManager:
    def get_current_session(self) -> _FakeSession:
        return _FakeSession()


class _FakeTaskManager:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def submit(
        self,
        kind: str,
        arguments: Any,
        *,
        session_id: str,
        label: str,
        timeout_seconds: int | None,
        background: bool,
    ) -> Any:
        self.calls.append(
            {
                "kind": kind,
                "arguments": arguments,
                "session_id": session_id,
                "label": label,
                "timeout_seconds": timeout_seconds,
                "background": background,
            }
        )

        class _Record:
            task_id = "task-1"

        return _Record()


def _wire_tool(
    monkeypatch: pytest.MonkeyPatch, children: set[str] | None = None
) -> _FakeTaskManager:
    import nova.db as db_mod
    import nova.session.manager as session_mod
    import nova.tasks.manager as tasks_mod

    tasks = _FakeTaskManager()
    lane_children = children if children is not None else {"coder", "writer"}

    async def _data_source() -> _FakeDataSource:
        return _FakeDataSource(lane_children)

    monkeypatch.setattr(db_mod, "get_default_data_source", _data_source)
    monkeypatch.setattr(
        session_mod, "get_session_manager", lambda: _FakeSessionManager()
    )
    monkeypatch.setattr(tasks_mod, "get_background_task_manager", lambda: tasks)
    SPAWN_DEPTH.set(0)
    return tasks


@pytest.mark.asyncio
async def test_delegate_lanes_submits_orchestration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nova.tools.delegate_lanes import delegate_lanes

    tasks = _wire_tool(monkeypatch)

    result = await delegate_lanes(
        [
            {"target": "coder", "task": "write code", "write_scope": ["src/a"]},
            {"target": "writer", "task": "write docs", "write_scope": ["src/b"]},
        ]
    )

    assert result.success is True
    assert len(tasks.calls) == 1
    call = tasks.calls[0]
    assert call["kind"] == "orchestration"
    assert call["label"] == "lanes:2"
    assert call["background"] is True
    lanes = call["arguments"]["lanes"]
    assert lanes[0] == {
        "target": "coder",
        "task_message": "write code",
        "write_scope": ["src/a"],
    }
    assert call["arguments"]["depth"] == 1
    assert call["arguments"]["parent_session_id"] == "parent-1"


@pytest.mark.asyncio
async def test_delegate_lanes_overlapping_scopes_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nova.tools.delegate_lanes import delegate_lanes

    tasks = _wire_tool(monkeypatch)

    result = await delegate_lanes(
        [
            {"target": "coder", "task": "a", "write_scope": ["src/same"]},
            {"target": "writer", "task": "b", "write_scope": ["src/same"]},
        ]
    )

    assert result.success is False
    assert tasks.calls == []


@pytest.mark.asyncio
async def test_delegate_lanes_unknown_target_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nova.tools.delegate_lanes import delegate_lanes

    tasks = _wire_tool(monkeypatch)

    result = await delegate_lanes([{"target": "ghost", "task": "haunt"}])

    assert result.success is False
    assert tasks.calls == []


@pytest.mark.asyncio
async def test_delegate_lanes_depth_ceiling_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nova.agent.spawn import MAX_SPAWN_DEPTH
    from nova.tools.delegate_lanes import delegate_lanes

    tasks = _wire_tool(monkeypatch)
    token = SPAWN_DEPTH.set(MAX_SPAWN_DEPTH)
    try:
        result = await delegate_lanes([{"target": "coder", "task": "x"}])
    finally:
        SPAWN_DEPTH.reset(token)

    assert result.success is False
    assert tasks.calls == []
