"""list_sessions / send_message: peer-session discovery and delivery."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, ClassVar

import pytest
from novakit.tools.registry import ToolRegistry

from nova.agent.toolset import ToolsetBuilder
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager
from nova.tools.session_message import list_sessions, send_message

WS = "/repo/ws"
OTHER_WS = "/repo/other"


def _row(
    session_id: str,
    *,
    workspace_dir: str | None = WS,
    updated_at: int = 100,
    parent_id: str | None = None,
    title: str | None = None,
    agent_key: str = "main",
) -> dict[str, Any]:
    return {
        "id": session_id,
        "title": title or f"title-{session_id}",
        "workspace_dir": workspace_dir,
        "agent_key": agent_key,
        "updated_at": updated_at,
        "parent_id": parent_id,
    }


class _FakeDataSource:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = {row["id"]: row for row in rows}
        self._order = rows

    async def get_all_sessions(
        self, agent_key: str | None = None, limit: int | None = None
    ) -> list[dict[str, Any]]:
        return list(self._order)

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        return self._rows.get(session_id)


class _FakeRegistry:
    def __init__(self, running: set[str] | None = None) -> None:
        self._running = running or set()
        self.waited: list[str] = []

    async def active_stream_states(self) -> dict[str, str]:
        return {sid: "active" for sid in self._running}

    async def wait_free(self, session_id: str) -> None:
        self.waited.append(session_id)


class _FakeWakeScheduler:
    instances: ClassVar[list[_FakeWakeScheduler]] = []

    def __init__(self, start_turn: Any = None, wait_free: Any = None) -> None:
        self.start_turn = start_turn
        self.wait_free = wait_free
        self.enqueued: list[tuple[str, str, str]] = []
        _FakeWakeScheduler.instances.append(self)

    def enqueue(self, parent_id: str, job_id: str, text: str) -> None:
        self.enqueued.append((parent_id, job_id, text))


class _FakeChatService:
    def __init__(
        self,
        data_source: _FakeDataSource,
        registry: _FakeRegistry | None = None,
    ) -> None:
        self._data_source = data_source
        self.request_registry = registry or _FakeRegistry()

    async def _get_data_source(self) -> _FakeDataSource:
        return self._data_source


def _install(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
    *,
    running: set[str] | None = None,
    background: set[str] | None = None,
    service: Any = ...,
) -> _FakeChatService:
    _FakeWakeScheduler.instances.clear()
    ds = _FakeDataSource(rows)
    svc = _FakeChatService(ds, _FakeRegistry(running)) if service is ... else service
    monkeypatch.setattr("nova.server.service_ref.get_chat_service", lambda: svc)
    bg = background or set()
    monkeypatch.setattr("nova.tasks.manager.has_running", lambda sid: sid in bg)
    return svc


def _sender_row() -> dict[str, Any]:
    return _row("sender-1", title="Sender Title", updated_at=10)


@pytest.mark.asyncio
async def test_list_repo_only_same_workspace_excludes_self(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(
        monkeypatch,
        [
            _sender_row(),
            _row("peer-same", updated_at=300),
            _row("peer-other", workspace_dir=OTHER_WS, updated_at=400),
            _row("peer-child", parent_id="sender-1", updated_at=500),
        ],
        running={"peer-same"},
    )
    result = await list_sessions(session_id="sender-1")
    assert result.success is True
    items = json.loads(result.content)
    assert [item["session_id"] for item in items] == ["peer-same"]


@pytest.mark.asyncio
async def test_list_statuses_and_all_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(
        monkeypatch,
        [
            _sender_row(),
            _row("peer-running", updated_at=300),
            _row("peer-bg", updated_at=200),
            _row("peer-idle", updated_at=100),
            _row("peer-other", workspace_dir=OTHER_WS, updated_at=400),
        ],
        running={"peer-running"},
        background={"peer-bg"},
    )
    result = await list_sessions(scope="all", session_id="sender-1")
    assert result.success is True
    items = json.loads(result.content)
    by_id = {item["session_id"]: item["status"] for item in items}
    assert by_id == {
        "peer-running": "running",
        "peer-bg": "background",
        "peer-idle": "idle",
        "peer-other": "idle",
    }
    # updated_at descending
    assert next(item["session_id"] for item in items) == "peer-other"
    sample = items[0]
    assert set(sample) == {
        "session_id",
        "title",
        "workspace_dir",
        "agent_key",
        "status",
    }


@pytest.mark.asyncio
async def test_list_caps_at_50(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_sender_row()] + [
        _row(f"peer-{i:02d}", updated_at=1000 + i) for i in range(60)
    ]
    _install(monkeypatch, rows)
    result = await list_sessions(session_id="sender-1")
    assert result.success is True
    items = json.loads(result.content)
    assert len(items) == 50
    assert items[0]["session_id"] == "peer-59"


@pytest.mark.asyncio
async def test_list_empty_and_bad_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, [_sender_row()])
    result = await list_sessions(session_id="sender-1")
    assert result.success is True
    assert json.loads(result.content) == []
    bad = await list_sessions(scope="nope", session_id="sender-1")  # type: ignore[arg-type]
    assert bad.success is False


@pytest.mark.asyncio
async def test_send_idle_delivers_wrapped_with_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_start(
        chat_service: Any,
        parent_id: str,
        text: str,
        metadata: dict,
        permission_mode: str | None = None,
    ) -> bool:
        calls.append(
            {
                "parent_id": parent_id,
                "text": text,
                "metadata": metadata,
                "permission_mode": permission_mode,
            }
        )
        return True

    _install(monkeypatch, [_sender_row(), _row("target-1")])
    monkeypatch.setattr("nova.server.headless_turn.start_headless_turn", fake_start)
    result = await send_message(
        target_session_id="target-1",
        message="  hello peer  ",
        session_id="sender-1",
    )
    assert result.success is True
    assert json.loads(result.content) == {
        "delivered": True,
        "session_id": "target-1",
    }
    assert len(calls) == 1
    call = calls[0]
    assert call["parent_id"] == "target-1"
    assert call["permission_mode"] is None
    assert call["metadata"] == {
        "source": "session-message",
        "from_session_id": "sender-1",
    }
    assert "Message from another Nova session (Sender Title)" in call["text"]
    assert "this is not from the user" in call["text"]
    assert call["text"].endswith("hello peer")


@pytest.mark.asyncio
async def test_send_busy_queues_via_wake_scheduler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_start(*args: Any, **kwargs: Any) -> bool:
        return False

    _install(monkeypatch, [_sender_row(), _row("target-1")])
    monkeypatch.setattr("nova.server.headless_turn.start_headless_turn", fake_start)
    monkeypatch.setattr("nova.server.wake_scheduler.WakeScheduler", _FakeWakeScheduler)
    result = await send_message(
        target_session_id="target-1",
        message="queued hello",
        session_id="sender-1",
    )
    assert result.success is True
    payload = json.loads(result.content)
    assert payload["delivered"] is False
    assert payload["queued"] is True
    assert len(_FakeWakeScheduler.instances) == 1
    scheduler = _FakeWakeScheduler.instances[0]
    assert scheduler.start_turn is not None
    assert scheduler.wait_free is not None
    assert len(scheduler.enqueued) == 1
    parent_id, job_id, text = scheduler.enqueued[0]
    assert parent_id == "target-1"
    assert job_id.startswith("session-message:sender-1:")
    assert "queued hello" in text
    assert "this is not from the user" in text


@pytest.mark.asyncio
async def test_send_queue_failure_is_honest_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ExplodingScheduler(_FakeWakeScheduler):
        def enqueue(self, parent_id: str, job_id: str, text: str) -> None:
            raise RuntimeError("no loop")

    async def fake_start(*args: Any, **kwargs: Any) -> bool:
        return False

    _install(monkeypatch, [_sender_row(), _row("target-1")])
    monkeypatch.setattr("nova.server.headless_turn.start_headless_turn", fake_start)
    monkeypatch.setattr("nova.server.wake_scheduler.WakeScheduler", _ExplodingScheduler)
    result = await send_message(
        target_session_id="target-1",
        message="hi",
        session_id="sender-1",
    )
    assert result.success is False
    assert "busy" in result.content


@pytest.mark.asyncio
async def test_send_rejections_deliver_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []

    async def fake_start(*args: Any, **kwargs: Any) -> bool:
        calls.append(args)
        return True

    rows = [
        _sender_row(),
        _row("peer-same"),
        _row("peer-other", workspace_dir=OTHER_WS),
    ]
    _install(monkeypatch, rows)
    monkeypatch.setattr("nova.server.headless_turn.start_headless_turn", fake_start)

    cases = [
        (("sender-1", "hi"), "own session"),
        (("peer-other", "hi"), "same workspace"),
        (("peer-same", "   "), "empty"),
        (("peer-same", "x" * 4001), "4000"),
        (("missing-id", "hi"), "does not exist"),
    ]
    for (target, message), needle in cases:
        result = await send_message(
            target_session_id=target, message=message, session_id="sender-1"
        )
        assert result.success is False, (target, result.content)
        assert needle in result.content
    assert calls == []


@pytest.mark.asyncio
async def test_send_without_chat_service_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, [_sender_row(), _row("target-1")], service=None)
    result = await send_message(
        target_session_id="target-1", message="hi", session_id="sender-1"
    )
    assert result.success is False
    assert "unavailable" in result.content


@pytest.mark.asyncio
async def test_send_allows_when_workspace_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_start(*args: Any, **kwargs: Any) -> bool:
        return True

    _install(
        monkeypatch,
        [
            _row("sender-1", workspace_dir=None),
            _row("target-1", workspace_dir=OTHER_WS),
        ],
    )
    monkeypatch.setattr("nova.server.headless_turn.start_headless_turn", fake_start)
    result = await send_message(
        target_session_id="target-1", message="hi", session_id="sender-1"
    )
    assert result.success is True


async def _build_registry(is_sub_agent: bool, tmp: str) -> ToolRegistry:
    registry = ToolRegistry()
    builder = ToolsetBuilder(
        registry=registry,
        skill_service=SkillService(skills_dir=Path(tmp) / "skills"),
        approval=get_approval_manager(),
        is_sub_agent=is_sub_agent,
    )
    await builder.build()
    return registry


@pytest.mark.asyncio
async def test_primary_only_and_serial_policy() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        primary = await _build_registry(False, tmp)
        assert "list_sessions" in set(primary.tools)
        assert "send_message" in set(primary.tools)
        send_tool = primary.get("send_message")
        assert send_tool is not None
        assert send_tool.concurrent_safe is False
        list_tool = primary.get("list_sessions")
        assert list_tool is not None
        assert list_tool.concurrent_safe is True

        sub = await _build_registry(True, tmp)
        assert "list_sessions" not in set(sub.tools)
        assert "send_message" not in set(sub.tools)


def test_target_param_is_not_the_injected_session_id() -> None:
    import inspect

    params = inspect.signature(send_message).parameters
    # novakit injects `session_id` with the caller, so the target must use
    # another name (delegate_to_agent's child_session_id precedent).
    assert "target_session_id" in params
    assert "session_id" in params  # the injected caller id
    schema = send_message.__novakit_tool__["parameters"]  # type: ignore[attr-defined]
    assert "target_session_id" in schema["required"]
    assert "session_id" not in schema["properties"]
    assert "NOT user input" in send_message.__novakit_tool__["description"]  # type: ignore[attr-defined]
    assert "other Nova sessions" in list_sessions.__novakit_tool__["description"]  # type: ignore[attr-defined]
