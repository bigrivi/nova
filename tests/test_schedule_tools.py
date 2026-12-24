"""Tests for the session-scoped cron_create/cron_list/cron_delete tools."""

from __future__ import annotations

import json
import time

import pytest

import nova.tools.schedule_tools as schedule_tools
from nova.db.in_memory.repository import InMemoryRepository
from nova.scheduler.models import ScheduledJob
from nova.tools.schedule_tools import cron_create, cron_delete, cron_list

SID = "session-1"


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch):
    """Point the tools at a fresh in-memory repository."""
    repository = InMemoryRepository()

    async def _repository():
        return repository

    monkeypatch.setattr(schedule_tools, "_repository", _repository)
    return repository


def _payload(result) -> dict:
    return json.loads(result.content)


async def _seed(repo: InMemoryRepository, **overrides) -> ScheduledJob:
    fields = {
        "id": "seed-1",
        "name": "seed",
        "prompt": "seed prompt",
        "kind": "interval",
        "session_id": SID,
        "interval_minutes": 30,
        "enabled": True,
    }
    fields.update(overrides)
    return await repo.create_schedule(ScheduledJob(**fields))


# -- cron_create -------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_cron_expression_builds_row(repo: InMemoryRepository) -> None:
    before_ms = int(time.time() * 1000)
    result = await cron_create(
        "check the build", cron_expr="*/15 * * * *", session_id=SID
    )

    assert result.success
    payload = _payload(result)
    assert payload["kind"] == "cron"
    assert payload["next_run_at"] > before_ms
    assert payload["prompt_preview"] == "check the build"
    stored = await repo.get_schedule(payload["id"])
    assert stored is not None
    assert stored.kind == "cron"
    assert stored.cron_expr == "*/15 * * * *"
    assert stored.session_id == SID
    assert stored.agent_key == "main"
    assert stored.next_run_at == payload["next_run_at"]


@pytest.mark.asyncio
async def test_create_interval_builds_row(repo: InMemoryRepository) -> None:
    result = await cron_create(
        "ping", interval_minutes=45, agent_key="worker", session_id=SID
    )

    assert result.success
    stored = await repo.get_schedule(_payload(result)["id"])
    assert stored is not None
    assert stored.kind == "interval"
    assert stored.interval_minutes == 45
    assert stored.agent_key == "worker"


@pytest.mark.asyncio
async def test_create_delay_builds_once(repo: InMemoryRepository) -> None:
    before_ms = int(time.time() * 1000)
    result = await cron_create("soon", delay_seconds=120, session_id=SID)

    assert result.success
    payload = _payload(result)
    assert payload["kind"] == "once"
    stored = await repo.get_schedule(payload["id"])
    assert stored is not None
    assert stored.run_at is not None
    assert before_ms + 120_000 <= stored.run_at <= int(time.time() * 1000) + 120_000
    assert stored.next_run_at == stored.run_at


@pytest.mark.asyncio
async def test_create_rejects_bad_cron(repo: InMemoryRepository) -> None:
    result = await cron_create("x", cron_expr="not a cron expr", session_id=SID)

    assert not result.success
    assert "invalid schedule" in result.content
    assert await repo.list_schedules() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [
        {"prompt": "   "},
        {"prompt": "x" * 4001, "cron_expr": "* * * * *"},
        {"prompt": "x"},
        {
            "prompt": "x",
            "cron_expr": "* * * * *",
            "interval_minutes": 5,
        },
        {"prompt": "x", "interval_minutes": 0},
        {"prompt": "x", "interval_minutes": -3},
        {"prompt": "x", "delay_seconds": 0},
        {"prompt": "x", "delay_seconds": -1.5},
    ],
)
async def test_create_rejects_invalid_arguments(
    repo: InMemoryRepository, kwargs: dict
) -> None:
    result = await cron_create(session_id=SID, **kwargs)

    assert not result.success
    assert await repo.list_schedules() == []


@pytest.mark.asyncio
async def test_create_requires_session(repo: InMemoryRepository) -> None:
    result = await cron_create("x", cron_expr="* * * * *")

    assert not result.success
    assert "session" in result.content


# -- cron_list ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_returns_only_own_non_loop_tasks(
    repo: InMemoryRepository,
) -> None:
    await _seed(repo)
    await _seed(repo, id="other", session_id="session-2")
    await _seed(
        repo,
        id="loop-1",
        kind="loop",
        interval_minutes=None,
        interval_seconds=60,
    )

    result = await cron_list(session_id=SID)

    assert result.success
    items = json.loads(result.content)
    assert [item["id"] for item in items] == ["seed-1"]
    item = items[0]
    assert item["kind"] == "interval"
    assert item["interval_minutes"] == 30
    assert item["enabled"] is True
    assert item["prompt_preview"] == "seed prompt"


@pytest.mark.asyncio
async def test_list_requires_session(repo: InMemoryRepository) -> None:
    result = await cron_list()

    assert not result.success


# -- cron_delete -------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_own_task(repo: InMemoryRepository) -> None:
    await _seed(repo)

    result = await cron_delete("seed-1", session_id=SID)

    assert result.success
    assert _payload(result) == {"id": "seed-1", "deleted": True}
    assert await repo.get_schedule("seed-1") is None


@pytest.mark.asyncio
async def test_delete_other_sessions_task_fails(
    repo: InMemoryRepository,
) -> None:
    await _seed(repo, session_id="session-2")

    result = await cron_delete("seed-1", session_id=SID)

    assert not result.success
    assert "not found" in result.content
    assert await repo.get_schedule("seed-1") is not None


@pytest.mark.asyncio
async def test_delete_loop_task_fails(repo: InMemoryRepository) -> None:
    await _seed(
        repo,
        kind="loop",
        interval_minutes=None,
        interval_seconds=60,
    )

    result = await cron_delete("seed-1", session_id=SID)

    assert not result.success
    assert "/loop stop" in result.content
    assert await repo.get_schedule("seed-1") is not None


@pytest.mark.asyncio
async def test_delete_unknown_id_fails(repo: InMemoryRepository) -> None:
    result = await cron_delete("nope", session_id=SID)

    assert not result.success
    assert "not found" in result.content


# -- registration ------------------------------------------------------------


def test_tools_exported_from_nova_tools() -> None:
    import nova.tools as tools_module

    for name in ("cron_create", "cron_list", "cron_delete"):
        func = getattr(tools_module, name)
        assert func is not None
        assert getattr(func, "__novakit_tool__", None) is not None
