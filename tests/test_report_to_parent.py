"""report_to_parent delivers a sub-agent milestone to the parent session."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from novakit.tools.registry import ToolRegistry

from nova.agent.posture import READ_ONLY_TOOLS
from nova.agent.toolset import ToolsetBuilder
from nova.server.steer_inbox import SteerInboxFull
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager
from nova.tools.report_to_parent import report_to_parent


def _session(
    session_id: str, parent_id: str | None, agent_key: str | None = None
) -> SimpleNamespace:
    return SimpleNamespace(id=session_id, parent_id=parent_id, agent_key=agent_key)


def _patch_tasks(monkeypatch: pytest.MonkeyPatch, records: list[object]) -> None:
    manager = SimpleNamespace(list_all=lambda: records)
    monkeypatch.setattr(
        "nova.tasks.manager.get_background_task_manager", lambda: manager
    )


def _patch_current(monkeypatch: pytest.MonkeyPatch, session: object | None) -> None:
    manager = SimpleNamespace(get_current_session=lambda: session)
    monkeypatch.setattr(
        "nova.session.manager.get_session_manager", lambda: manager
    )


class _FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    async def steer(self, session_id: str, item: object) -> None:
        self.calls.append((session_id, item))


@pytest.mark.asyncio
async def test_reports_to_parent_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, _session("child-12345678", "parent-1"))
    service = _FakeService()
    monkeypatch.setattr(
        "nova.server.service_ref.get_chat_service", lambda: service
    )
    result = await report_to_parent("milestone: step 2 done")
    assert result.success is True
    assert result.content == "reported to parent"
    assert len(service.calls) == 1
    target, item = service.calls[0]
    assert target == "parent-1"
    assert "milestone: step 2 done" in item.message  # type: ignore[attr-defined]
    assert "child-12" in item.message  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_report_prefix_includes_target_and_task_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(
        monkeypatch, _session("child-12345678", "parent-1", agent_key="fixer")
    )
    record = SimpleNamespace(
        metadata={
            "child_session_id": "child-12345678",
            "task_title": "  Fix   the\n thing  ",
        }
    )
    _patch_tasks(monkeypatch, [record])
    service = _FakeService()
    monkeypatch.setattr(
        "nova.server.service_ref.get_chat_service", lambda: service
    )
    result = await report_to_parent("milestone: step 2 done")
    assert result.success is True
    _, item = service.calls[0]
    expected = "[subagent-report fixer child-12] Fix the thing\nmilestone: step 2 done"
    assert item.message == expected  # type: ignore[attr-defined]
    assert item.display_text == expected  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_report_prefix_without_task_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(
        monkeypatch, _session("child-12345678", "parent-1", agent_key="fixer")
    )
    other = SimpleNamespace(
        metadata={"child_session_id": "other-session", "task_title": "nope"}
    )
    _patch_tasks(monkeypatch, [other])
    service = _FakeService()
    monkeypatch.setattr(
        "nova.server.service_ref.get_chat_service", lambda: service
    )
    result = await report_to_parent("hello")
    assert result.success is True
    _, item = service.calls[0]
    assert item.message == "[subagent-report fixer child-12]\nhello"  # type: ignore[attr-defined]
    assert item.display_text == item.message  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_report_prefix_without_agent_key_omits_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, _session("child-12345678", "parent-1"))
    _patch_tasks(monkeypatch, [])
    service = _FakeService()
    monkeypatch.setattr(
        "nova.server.service_ref.get_chat_service", lambda: service
    )
    result = await report_to_parent("hello")
    assert result.success is True
    _, item = service.calls[0]
    assert item.message == "[subagent-report child-12]\nhello"  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_empty_message_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_current(monkeypatch, _session("child-12345678", "parent-1"))
    result = await report_to_parent("   ")
    assert result.success is False


@pytest.mark.asyncio
async def test_no_parent_session_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, _session("child-12345678", None))
    result = await report_to_parent("hello")
    assert result.success is False


@pytest.mark.asyncio
async def test_no_current_session_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, None)
    result = await report_to_parent("hello")
    assert result.success is False


@pytest.mark.asyncio
async def test_no_chat_service_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, _session("child-12345678", "parent-1"))
    monkeypatch.setattr("nova.server.service_ref.get_chat_service", lambda: None)
    result = await report_to_parent("hello")
    assert result.success is False


@pytest.mark.asyncio
async def test_full_inbox_fails_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, _session("child-12345678", "parent-1"))

    class _FullService:
        async def steer(self, session_id: str, item: object) -> None:
            raise SteerInboxFull("full")

    monkeypatch.setattr(
        "nova.server.service_ref.get_chat_service", lambda: _FullService()
    )
    result = await report_to_parent("hello")
    assert result.success is False
    assert "full" in result.content


@pytest.mark.asyncio
async def test_steer_error_fails_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_current(monkeypatch, _session("child-12345678", "parent-1"))

    class _BrokenService:
        async def steer(self, session_id: str, item: object) -> None:
            raise RuntimeError("boom")

    monkeypatch.setattr(
        "nova.server.service_ref.get_chat_service", lambda: _BrokenService()
    )
    result = await report_to_parent("hello")
    assert result.success is False
    assert "boom" in result.content


async def _build(allowed_tools) -> ToolRegistry:
    registry = ToolRegistry()
    with tempfile.TemporaryDirectory() as tmp:
        skill_service = SkillService(skills_dir=Path(tmp) / "skills")
        builder = ToolsetBuilder(
            registry=registry,
            skill_service=skill_service,
            approval=get_approval_manager(),
            is_sub_agent=True,
            allowed_tools=allowed_tools,
        )
        await builder.build()
    return registry


@pytest.mark.asyncio
async def test_full_sub_agent_registers_report_to_parent() -> None:
    registry = await _build(None)
    assert "report_to_parent" in set(registry.tools)


@pytest.mark.asyncio
async def test_read_only_sub_agent_registers_report_to_parent() -> None:
    assert "report_to_parent" in READ_ONLY_TOOLS
    registry = await _build(READ_ONLY_TOOLS)
    assert "report_to_parent" in set(registry.tools)
