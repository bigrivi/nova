from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
from novakit.session.models import MessageFilter, NewMessage, Session

from nova.db.config import DatabaseConfig
from nova.db.in_memory.repository import InMemoryRepository
from nova.db.sqlite.repository import SqliteRepository
from nova.memory.models import MemoryRecord, MemorySearchFilters
from nova.project.models import Project
from nova.scheduler.models import ScheduledJob


@pytest_asyncio.fixture(params=["sqlite", "memory"])
async def repository(request: pytest.FixtureRequest, tmp_path: Path):
    if request.param == "sqlite":
        repository = SqliteRepository(
            DatabaseConfig(path=str(tmp_path / "contract.db"))
        )
    else:
        repository = InMemoryRepository()
    await repository.connect()
    yield repository
    await repository.close()


@pytest.mark.asyncio
async def test_session_delete_cascades_messages_and_preserves_missing_result(
    repository,
):
    await repository.save_session(Session(id="session-1"))
    await repository.add_message(NewMessage("session-1", "user", "hello"))

    deleted = await repository.delete_session("session-1")
    missing = await repository.delete_session("session-1")

    assert deleted is True
    assert missing is False
    assert await repository.get_session("session-1") is None
    assert (
        await repository.get_messages(
            "session-1", MessageFilter(include_compacted=True)
        )
        == []
    )


@pytest.mark.asyncio
async def test_get_all_sessions_returns_every_session_unless_limited(repository):
    for index in range(60):
        await repository.save_session(Session(id=f"session-{index}"))

    everything = await repository.get_all_sessions()
    limited = await repository.get_all_sessions(limit=5)

    assert len(everything) == 60
    assert len(limited) == 5


@pytest.mark.asyncio
async def test_get_all_sessions_projects_only_requested_columns(repository):
    await repository.save_session(Session(id="session-projected", title="hi"))

    projected = await repository.get_all_sessions(columns=("id", "title", "agent_key"))

    assert len(projected) == 1
    assert projected[0]["id"] == "session-projected"
    assert projected[0]["title"] == "hi"
    assert "metadata" not in projected[0]
    assert "metadata" in (await repository.get_all_sessions())[0]


@pytest.mark.asyncio
async def test_session_pinned_round_trips_and_updates(repository):
    await repository.save_session(Session(id="session-pinned", pinned=True))

    stored = await repository.get_session("session-pinned")
    assert stored is not None
    assert bool(stored["pinned"]) is True

    updated = await repository.set_session_pinned("session-pinned", False)
    missing = await repository.set_session_pinned("missing", True)
    stored = await repository.get_session("session-pinned")

    assert updated is True
    assert missing is False
    assert stored is not None
    assert bool(stored["pinned"]) is False


@pytest.mark.asyncio
async def test_session_archived_round_trips_and_preserves_on_save(repository):
    await repository.save_session(Session(id="session-archived", title="original"))

    assert await repository.set_session_archived("session-archived", True) is True
    assert await repository.set_session_archived("missing", True) is False
    stored = await repository.get_session("session-archived")
    assert stored is not None
    assert bool(stored["archived"]) is True

    # Re-saving an older Session object must not clear archive state.
    await repository.save_session(Session(id="session-archived", title="renamed"))
    stored = await repository.get_session("session-archived")
    assert stored is not None
    assert bool(stored["archived"]) is True

    assert await repository.set_session_archived("session-archived", False) is True
    stored = await repository.get_session("session-archived")
    assert stored is not None
    assert bool(stored["archived"]) is False


@pytest.mark.asyncio
async def test_projects_round_trip_and_detach_sessions(repository):
    await repository.save_project(
        Project(id="project-1", name="paoku", path="/tmp/paoku")
    )
    await repository.save_project(
        Project(id="project-2", name="paoku-copy", path="/tmp/paoku")
    )
    await repository.save_session(
        Session(id="session-1", project_id="project-1", workspace_dir="/tmp/paoku")
    )

    stored = await repository.get_project("project-1")
    assert stored is not None
    assert stored["name"] == "paoku"
    assert stored["path"] == "/tmp/paoku"

    projects = await repository.list_projects()
    assert {project["id"] for project in projects} == {"project-1", "project-2"}

    # Two projects may share one path, and a miss returns nothing.
    assert len(await repository.find_projects_by_path("/tmp/paoku")) == 2
    assert await repository.find_projects_by_path("/tmp/other") == []

    session = await repository.get_session("session-1")
    assert session is not None
    assert session["project_id"] == "project-1"
    listed = [
        item
        for item in await repository.get_all_sessions()
        if item["id"] == "session-1"
    ]
    assert listed[0]["project_id"] == "project-1"

    assert await repository.delete_project("project-1") is True
    assert await repository.get_project("project-1") is None
    assert await repository.delete_project("project-1") is False
    detached = await repository.get_session("session-1")
    assert detached is not None
    assert detached["project_id"] is None


@pytest.mark.asyncio
async def test_set_session_project_moves_and_clears(repository):
    await repository.save_project(Project(id="project-1", name="one"))
    await repository.save_project(Project(id="project-2", name="two"))
    await repository.save_session(Session(id="session-1"))

    assert await repository.set_session_project("session-1", "project-1") is True
    assert (await repository.get_session("session-1"))["project_id"] == "project-1"

    assert await repository.set_session_project("session-1", "project-2") is True
    assert (await repository.get_session("session-1"))["project_id"] == "project-2"

    assert await repository.set_session_project("session-1", None) is True
    assert (await repository.get_session("session-1"))["project_id"] is None

    assert await repository.set_session_project("missing", "project-1") is False


@pytest.mark.asyncio
async def test_tool_message_error_flag_round_trips(repository):
    await repository.save_session(Session(id="session-error"))
    await repository.add_message(
        NewMessage(
            "session-error",
            "tool",
            "Tool call cancelled by user.",
            tool_call_id="call-1",
            error="Tool call cancelled by user.",
        )
    )
    await repository.add_message(
        NewMessage(
            "session-error",
            "tool",
            "ok",
            tool_call_id="call-2",
        )
    )

    messages = await repository.get_messages("session-error")
    by_call_id = {message.tool_call_id: message for message in messages}

    assert by_call_id["call-1"].error == "Tool call cancelled by user."
    assert by_call_id["call-2"].error is None


@pytest.mark.asyncio
async def test_message_mutation_and_compaction_match_contract(repository):
    await repository.save_session(Session(id="session-2"))
    first = await repository.add_message(NewMessage("session-2", "user", "before"))
    second = await repository.add_message(
        NewMessage("session-2", "assistant", "middle")
    )
    await repository.add_message(NewMessage("session-2", "assistant", "last"))

    await repository.update_message_content(first.id, "after")
    await repository.mark_messages_compacted("session-2")
    await repository.compress_messages("session-2", target_count=2)

    all_messages = await repository.get_messages(
        "session-2", MessageFilter(include_compacted=True)
    )
    visible_messages = await repository.get_messages("session-2")

    assert all_messages[0].content == "after"
    assert len(visible_messages) <= 2
    assert second.id in {message.id for message in all_messages}


@pytest.mark.asyncio
async def test_user_turn_count_counts_user_turns_only(repository):
    """user_turn_count is one per user message; message_count is one per row.

    Pins the approved 0.2 semantic in both stores: non-user writes bump
    only message_count, rolling back non-user rows leaves turns alone, and
    a stale session copy written back cannot reset either counter.
    """
    await repository.save_session(Session(id="session-turns"))
    user_one = await repository.add_message(NewMessage("session-turns", "user", "one"))
    await repository.add_message(NewMessage("session-turns", "assistant", "two"))
    tool_message = await repository.add_message(
        NewMessage("session-turns", "tool", "three", tool_call_id="call-1")
    )
    await repository.add_message(NewMessage("session-turns", "user", "four"))

    stored = await repository.get_session("session-turns")
    assert stored is not None
    assert stored["message_count"] == 4
    assert stored["user_turn_count"] == 2

    await repository.delete_messages("session-turns", [tool_message.id])
    stored = await repository.get_session("session-turns")
    assert stored is not None
    assert stored["message_count"] == 3
    assert stored["user_turn_count"] == 2

    stale = Session(id="session-turns")
    await repository.save_session(stale)
    stored = await repository.get_session("session-turns")
    assert stored is not None
    assert stored["message_count"] == 3
    assert stored["user_turn_count"] == 2

    await repository.delete_messages("session-turns", [user_one.id])
    stored = await repository.get_session("session-turns")
    assert stored is not None
    assert stored["message_count"] == 2
    assert stored["user_turn_count"] == 1


@pytest.mark.asyncio
async def test_delete_messages_returns_count_and_updates_session(repository):
    await repository.save_session(Session(id="session-3"))
    first = await repository.add_message(NewMessage("session-3", "user", "first"))
    second = await repository.add_message(
        NewMessage("session-3", "assistant", "second")
    )

    deleted = await repository.delete_messages(
        "session-3", [first.id, "missing", second.id]
    )
    session = await repository.get_session("session-3")

    assert deleted == 2
    assert session is not None
    assert session["message_count"] == 0


@pytest.mark.asyncio
async def test_parent_sessions_match_contract(repository):
    await repository.save_session(Session(id="parent"))
    await repository.save_session(Session(id="child", parent_id="parent"))

    children = await repository.get_sessions_by_parent_id("parent")

    assert [session["id"] for session in children] == ["child"]


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_memory_filters_and_deletes_match_contract(repository):
    await repository.save_memory(
        MemoryRecord(
            id="memory-user",
            key="user-rule",
            scope="user",
            memory_type="fact",
            content="user",
            summary="user",
            tags=["one"],
        )
    )
    await repository.save_memory(
        MemoryRecord(
            id="memory-session",
            key="session-rule",
            scope="session",
            session_id="session-4",
            memory_type="context",
            content="session",
            summary="session",
        )
    )

    filtered = await repository.list_memories(
        MemorySearchFilters(scope="all", session_id="session-4", limit=1)
    )
    deleted = await repository.delete_memory_by_key(
        "session-rule", "session", "session-4"
    )

    assert len(filtered) == 1
    assert deleted == 1
    assert await repository.list_memories_by_session("session-4") == []


@pytest.mark.asyncio
async def test_provider_meta_and_model_round_trip(repository):
    await repository.save_session(Session(id="session-meta"))
    created = await repository.add_message(
        NewMessage(
            "session-meta",
            "assistant",
            "thinking hello",
            provider_meta={"thinking_signature": "SIG123"},
            model="claude-sonnet-4-5",
        )
    )
    assert created.provider_meta == {"thinking_signature": "SIG123"}
    assert created.model == "claude-sonnet-4-5"

    messages = await repository.get_messages(
        "session-meta", MessageFilter(include_compacted=True)
    )
    assert len(messages) == 1
    stored = messages[0]
    assert stored.provider_meta == {"thinking_signature": "SIG123"}
    assert isinstance(stored.provider_meta, dict)
    assert stored.model == "claude-sonnet-4-5"


@pytest.mark.asyncio
async def test_provider_meta_none_round_trips_as_none(repository):
    await repository.save_session(Session(id="session-meta-none"))
    created = await repository.add_message(
        NewMessage("session-meta-none", "assistant", "no meta")
    )
    assert created.provider_meta is None

    messages = await repository.get_messages(
        "session-meta-none", MessageFilter(include_compacted=True)
    )
    stored = messages[0]
    assert stored.provider_meta is None


@pytest.mark.asyncio
async def test_provider_meta_non_ascii_round_trips(repository):
    await repository.save_session(Session(id="session-meta-unicode"))
    created = await repository.add_message(
        NewMessage(
            "session-meta-unicode",
            "assistant",
            "unicode",
            provider_meta={"thinking_signature": "签名"},
            model="claude-sonnet-4-5",
        )
    )
    messages = await repository.get_messages(
        "session-meta-unicode", MessageFilter(include_compacted=True)
    )
    stored = messages[0]
    assert stored.provider_meta == {"thinking_signature": "签名"}
    assert created.provider_meta == {"thinking_signature": "签名"}


def _job(job_id: str, **overrides) -> ScheduledJob:
    base = {
        "id": job_id,
        "name": job_id,
        "prompt": "do the thing",
        "kind": "interval",
        "session_id": "session-schedule",
        "interval_minutes": 5,
        "agent_key": "main",
    }
    return ScheduledJob(**{**base, **overrides})


@pytest.mark.asyncio
async def test_schedule_round_trips_every_column(repository):
    created = await repository.create_schedule(_job("job-1", next_run_at=2_000))

    assert created.id == "job-1"
    assert created.next_run_at == 2_000
    assert created.created_at > 0
    assert created.updated_at > 0
    assert await repository.get_schedule("job-1") == created


@pytest.mark.asyncio
async def test_create_schedule_fills_id_and_timestamps_from_dict(repository):
    # `ScheduledJob.from_dict` indexes row["id"], so the key must exist even when empty.
    created = await repository.create_schedule(
        {
            "id": "",
            "name": "one shot",
            "prompt": "run once",
            "kind": "once",
            "session_id": "session-schedule",
            "run_at": 9_999,
        }
    )

    assert created.id
    assert created.created_at > 0
    assert created.updated_at > 0
    assert created.session_id == "session-schedule"
    assert created.run_at == 9_999


@pytest.mark.asyncio
async def test_list_schedules_orders_by_updated_at_and_filters_disabled(repository):
    for job_id, enabled, updated_at in (
        ("job-a", True, 100),
        ("job-b", False, 300),
        ("job-c", True, 200),
    ):
        created = await repository.create_schedule(_job(job_id, enabled=enabled))
        assert await repository.update_schedule(replace(created, updated_at=updated_at))

    everything = await repository.list_schedules()
    enabled_only = await repository.list_schedules(enabled_only=True)

    assert [job.id for job in everything] == ["job-b", "job-c", "job-a"]
    assert [job.id for job in enabled_only] == ["job-c", "job-a"]


@pytest.mark.asyncio
async def test_update_and_delete_schedule_report_missing_rows(repository):
    assert await repository.update_schedule(_job("missing")) is False

    await repository.create_schedule(_job("job-del"))
    assert await repository.delete_schedule("job-del") is True
    assert await repository.delete_schedule("job-del") is False
    assert await repository.get_schedule("job-del") is None


@pytest.mark.asyncio
async def test_due_schedules_filters_orders_and_limits(repository):
    for job_id, next_run_at, enabled in (
        ("job-late", 900, True),
        ("job-early", 800, True),
        ("job-future", 1_100, True),
        ("job-off", 700, False),
    ):
        await repository.create_schedule(
            _job(job_id, next_run_at=next_run_at, enabled=enabled)
        )

    due = await repository.due_schedules(1_000)
    limited = await repository.due_schedules(1_000, limit=1)

    assert [job.id for job in due] == ["job-early", "job-late"]
    assert [job.id for job in limited] == ["job-early"]


@pytest.mark.asyncio
async def test_scheduler_lease_takes_renews_expires_and_releases(repository):
    assert await repository.get_scheduler_lease() is None

    assert await repository.acquire_scheduler_lease("primary", "owner-a", 1_000, 0)
    held = await repository.get_scheduler_lease()
    assert held is not None
    assert held["owner"] == "owner-a"
    assert held["expires_at"] == 1_000

    assert await repository.acquire_scheduler_lease("primary", "owner-a", 1_500, 1_000)
    assert not await repository.acquire_scheduler_lease(
        "primary", "owner-b", 2_000, 1_000
    )
    assert await repository.acquire_scheduler_lease("primary", "owner-b", 2_000, 2_000)

    assert not await repository.release_scheduler_lease("primary", "owner-a", 2_100)
    assert await repository.release_scheduler_lease("primary", "owner-b", 2_100)
    released = await repository.get_scheduler_lease()
    assert released is not None
    assert released["expires_at"] == 2_100

    assert await repository.acquire_scheduler_lease("primary", "owner-a", 3_000, 2_100)


@pytest.mark.asyncio
async def test_saving_a_session_again_does_not_reset_the_message_count(repository):
    """Counters belong to the store, not to whichever copy saves last.

    ``save_session`` is called by rename, pin and route changes with a session
    object read earlier. Writing that object's counts back would silently undo
    every message added in between.
    """
    await repository.save_session(Session(id="session-counters"))
    await repository.add_message(NewMessage("session-counters", "user", "one"))
    await repository.add_message(NewMessage("session-counters", "assistant", "two"))

    stale = Session(id="session-counters")  # counts as they were before the messages
    await repository.save_session(stale)

    stored = await repository.get_session("session-counters")
    assert stored["message_count"] == 2
