"""Explicit plan: storage round-trip, validation, root sharing, visibility."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from novakit.tools.registry import ToolRegistry

from nova.agent.posture import READ_ONLY_TOOLS
from nova.agent.toolset import ToolsetBuilder
from nova.db import get_default_data_source
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.db.in_memory.repository import InMemoryRepository
from nova.session.manager import get_session_manager
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager
from nova.tools.plan import plan_read, plan_update, plan_write


@pytest_asyncio.fixture(params=["sqlite", "memory"])
async def repository(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    """Both stores behind the same contract: tmp sqlite file or memory."""
    if request.param == "sqlite":
        await init_db(DatabaseConfig(path=str(tmp_path / "plan.db")))
        yield await get_default_data_source()
        await close_db()
    else:
        repository = InMemoryRepository()
        await repository.connect()
        yield repository
        await repository.close()


@pytest_asyncio.fixture
async def db(tmp_path: Path):  # type: ignore[no-untyped-def]
    """Scratch sqlite DB behind the tools' process-global data source."""
    await init_db(DatabaseConfig(path=str(tmp_path / "plan-tools.db")))
    yield await get_default_data_source()
    await close_db()


def _steps() -> list[dict[str, Any]]:
    return [
        {
            "id": "s1",
            "content": "Explore the codebase",
            "status": "done",
            "deps": [],
            "owner": "main",
            "write_scope": ["nova/**"],
            "verify": "pytest",
            "note": "finished first",
        },
        {
            "id": "s2",
            "content": "Implement the plan store",
            "status": "in_progress",
            "deps": ["s1"],
            "owner": "worker",
            "write_scope": ["nova/db/**"],
            "verify": "pytest tests/test_plan.py",
            "note": "",
        },
    ]


async def _primary_session():  # type: ignore[no-untyped-def]
    """Create a root session and leave it current; returns the manager."""
    manager = get_session_manager()
    await manager.create_session(first_message="plan root")
    return manager


# ── storage ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_save_get_plan_round_trip(repository) -> None:  # type: ignore[no-untyped-def]
    await repository.save_plan("root-1", "Ship it", _steps())

    plan = await repository.get_plan("root-1")

    assert plan["goal"] == "Ship it"
    assert [step["id"] for step in plan["steps"]] == ["s1", "s2"]
    first, second = plan["steps"]
    assert first["content"] == "Explore the codebase"
    assert first["status"] == "done"
    assert first["deps"] == []
    assert first["owner"] == "main"
    assert first["write_scope"] == ["nova/**"]
    assert first["verify"] == "pytest"
    assert first["note"] == "finished first"
    assert isinstance(first["updated_at"], int)
    assert second["deps"] == ["s1"]
    assert second["status"] == "in_progress"


@pytest.mark.asyncio
async def test_save_plan_replaces_steps(repository) -> None:  # type: ignore[no-untyped-def]
    await repository.save_plan("root-1", "Old goal", _steps())
    await repository.save_plan(
        "root-1", "New goal", [{"id": "only", "content": "Fresh start"}]
    )

    plan = await repository.get_plan("root-1")

    assert plan["goal"] == "New goal"
    assert [step["id"] for step in plan["steps"]] == ["only"]
    assert plan["steps"][0]["status"] == "pending"


@pytest.mark.asyncio
async def test_get_plan_unknown_root_is_empty(repository) -> None:  # type: ignore[no-untyped-def]
    assert await repository.get_plan("missing") == {"goal": "", "steps": []}


def _replan_steps() -> list[dict[str, Any]]:
    return [
        {"id": "T1", "content": "First"},
        {"id": "T2", "content": "Second"},
        {"id": "T3", "content": "Third"},
    ]


@pytest.mark.asyncio
async def test_save_plan_merges_progress(repository) -> None:  # type: ignore[no-untyped-def]
    await repository.save_plan("root-1", "Goal", _replan_steps())
    assert {
        s["id"]: s["status"] for s in (await repository.get_plan("root-1"))["steps"]
    } == {
        "T1": "pending",
        "T2": "pending",
        "T3": "pending",
    }

    await repository.update_plan_step("root-1", "T1", status="done", note="x")
    await repository.save_plan("root-1", "Goal", _replan_steps())

    by_id = {s["id"]: s for s in (await repository.get_plan("root-1"))["steps"]}
    assert by_id["T1"]["status"] == "done"
    assert by_id["T1"]["note"] == "x"
    assert by_id["T2"]["status"] == "pending"
    assert by_id["T3"]["status"] == "pending"


@pytest.mark.asyncio
async def test_save_plan_add_remove_and_explicit_status(repository) -> None:  # type: ignore[no-untyped-def]
    await repository.save_plan("root-1", "Goal", _replan_steps())
    await repository.update_plan_step("root-1", "T1", status="done", note="x")

    await repository.save_plan(
        "root-1",
        "Goal",
        [
            {"id": "T1", "content": "First"},
            {"id": "T2", "content": "Second v2", "status": "blocked"},
            {"id": "T4", "content": "Fourth"},
        ],
    )

    plan = await repository.get_plan("root-1")
    by_id = {s["id"]: s for s in plan["steps"]}
    assert sorted(by_id) == ["T1", "T2", "T4"]
    assert by_id["T1"]["status"] == "done"
    assert by_id["T1"]["note"] == "x"
    assert by_id["T2"]["status"] == "blocked"
    assert by_id["T2"]["content"] == "Second v2"
    assert by_id["T4"]["status"] == "pending"


@pytest.mark.asyncio
async def test_update_plan_step_touches_one_row(repository) -> None:  # type: ignore[no-untyped-def]
    await repository.save_plan("root-1", "Ship it", _steps())

    assert (
        await repository.update_plan_step(
            "root-1", "s2", status="done", note="landed", owner="main"
        )
        is True
    )
    assert await repository.update_plan_step("root-1", "nope", status="done") is False
    assert await repository.update_plan_step("missing", "s1", status="done") is False

    plan = await repository.get_plan("root-1")
    by_id = {step["id"]: step for step in plan["steps"]}
    assert by_id["s2"]["status"] == "done"
    assert by_id["s2"]["note"] == "landed"
    assert by_id["s2"]["owner"] == "main"
    assert by_id["s1"]["status"] == "done"


@pytest.mark.asyncio
async def test_concurrent_updates_on_different_steps(repository) -> None:  # type: ignore[no-untyped-def]
    await repository.save_plan("root-1", "Ship it", _steps())

    first, second = await asyncio.gather(
        repository.update_plan_step("root-1", "s1", status="cancelled"),
        repository.update_plan_step("root-1", "s2", status="done"),
    )

    assert first is True and second is True
    plan = await repository.get_plan("root-1")
    assert {step["id"]: step["status"] for step in plan["steps"]} == {
        "s1": "cancelled",
        "s2": "done",
    }


# ── tools ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_plan_write_and_read_round_trip(db) -> None:  # type: ignore[no-untyped-def]
    await _primary_session()

    written = await plan_write("Ship it", _steps())

    assert written.success is True
    assert "## Plan: Ship it" in written.content
    assert "s1" in written.content and "s2" in written.content

    read = await plan_read()

    assert read.success is True
    assert "## Plan: Ship it" in read.content
    assert "[✓]" in read.content
    assert "[•]" in read.content
    assert "deps: s1" in read.content
    assert "owner: worker" in read.content
    assert "scope: nova/db/**" in read.content
    assert "note: finished first" in read.content


@pytest.mark.asyncio
async def test_plan_read_without_plan(db) -> None:  # type: ignore[no-untyped-def]
    await _primary_session()

    read = await plan_read()

    assert read.success is True
    assert read.content == "(no plan)"


@pytest.mark.asyncio
async def test_plan_write_rejects_bad_graphs(db) -> None:  # type: ignore[no-untyped-def]
    await _primary_session()

    assert (await plan_write("goal", [])).success is False
    assert (
        await plan_write(
            "goal",
            [
                {"id": "a", "content": "A", "deps": ["b"]},
                {"id": "b", "content": "B", "deps": ["a"]},
            ],
        )
    ).success is False
    assert (
        await plan_write("goal", [{"id": "a", "content": "A", "deps": ["ghost"]}])
    ).success is False
    assert (
        await plan_write(
            "goal",
            [
                {"id": "a", "content": "A"},
                {"id": "a", "content": "A again"},
            ],
        )
    ).success is False

    assert (await plan_read()).content == "(no plan)"


@pytest.mark.asyncio
async def test_plan_write_is_primary_only(db) -> None:  # type: ignore[no-untyped-def]
    manager = await _primary_session()
    parent_id = manager.get_current_session().id  # type: ignore[union-attr]
    await manager.create_child_session(parent_id)

    refused = await plan_write("goal", _steps())

    assert refused.success is False
    assert refused.content == (
        "plan_write is a primary-agent tool; children only update steps"
    )


@pytest.mark.asyncio
async def test_child_reads_and_updates_root_plan(db) -> None:  # type: ignore[no-untyped-def]
    manager = await _primary_session()
    parent = manager.get_current_session()
    assert parent is not None
    assert (await plan_write("Ship it", _steps())).success is True
    await manager.create_child_session(parent.id)

    read = await plan_read()
    assert read.success is True
    assert "## Plan: Ship it" in read.content

    updated = await plan_update("s2", "done", note="landed by child")
    assert updated.success is True
    assert updated.content == "s2 -> done"

    assert (await plan_update("nope", "done")).success is False
    assert (await plan_update("s1", "bogus")).success is False

    manager.set_current_session(parent)
    read = await plan_read()
    assert "[✓]" in read.content
    assert "landed by child" in read.content


# ── visibility ───────────────────────────────────────────────────────


async def _build_registry(
    is_sub_agent: bool, allowed_tools: frozenset[str] | None
) -> ToolRegistry:
    registry = ToolRegistry()
    with tempfile.TemporaryDirectory() as tmp:
        skill_service = SkillService(skills_dir=Path(tmp) / "skills")
        builder = ToolsetBuilder(
            registry=registry,
            skill_service=skill_service,
            approval=get_approval_manager(),
            is_sub_agent=is_sub_agent,
            allowed_tools=allowed_tools,
        )
        await builder.build()
    return registry


@pytest.mark.asyncio
async def test_primary_registry_has_all_plan_tools() -> None:
    names = set((await _build_registry(False, None)).tools)

    assert {"plan_write", "plan_read", "plan_update"} <= names


@pytest.mark.asyncio
async def test_full_sub_agent_cannot_write_plan() -> None:
    names = set((await _build_registry(True, None)).tools)

    assert "plan_read" in names
    assert "plan_update" in names
    assert "plan_write" not in names


@pytest.mark.asyncio
async def test_read_only_sub_agent_keeps_plan_tools() -> None:
    assert {"plan_read", "plan_update"} <= READ_ONLY_TOOLS
    assert "plan_write" not in READ_ONLY_TOOLS

    names = set((await _build_registry(True, READ_ONLY_TOOLS)).tools)

    assert "plan_read" in names
    assert "plan_update" in names
    assert "plan_write" not in names
