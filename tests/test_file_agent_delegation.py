"""File-based delegation: catalog roster, target validation, sub-agent stripping."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from nova.agent.catalog import write_agent_definition
from nova.agent.hierarchy import AgentHierarchy
from nova.agent.spawn import MAX_SPAWN_DEPTH, SPAWN_DEPTH
from nova.session.manager import SessionContext, get_session_manager
from nova.tools.delegate import delegate_to_agent


class _StubTasks:
    """Stands in for the background manager so a permitted call can complete."""

    def __init__(self) -> None:
        self.submitted: list[dict] = []

    def submit(self, kind: str, payload: dict, **kwargs: object):
        self.submitted.append({"kind": kind, **payload, **kwargs})
        return SimpleNamespace(task_id="task-1")


@pytest.fixture(autouse=True)
def _session_and_tasks(monkeypatch: pytest.MonkeyPatch):
    manager = get_session_manager()
    previous = manager.get_current_session()
    stub = _StubTasks()
    monkeypatch.setattr("nova.tasks.manager.get_background_task_manager", lambda: stub)
    yield stub
    manager.set_current_session(previous)


def _subagent(key: str, *, posture: str = "read_only") -> None:
    write_agent_definition(
        key, name=key.title(), mode="subagent", posture=posture, body="You help."
    )


@pytest.mark.asyncio
async def test_roster_lists_catalog_subagents() -> None:
    _subagent("roster-bot", posture="read_only")
    _subagent("full-bot", posture="full")
    write_agent_definition(
        "hidden-bot", name="Hidden", mode="subagent", hidden=True, body="Secret."
    )

    hierarchy = AgentHierarchy(agent_key="main")
    records = await hierarchy.child_agent_records()

    keys = {record["key"] for record in records}
    assert {"roster-bot", "full-bot"} <= keys
    assert "hidden-bot" not in keys
    by_key = {record["key"]: record for record in records}
    assert by_key["roster-bot"]["posture"] == "read_only"
    assert by_key["full-bot"]["posture"] == "full"
    assert by_key["roster-bot"]["parents"] == []


@pytest.mark.asyncio
async def test_delegate_accepts_any_visible_subagent(_session_and_tasks) -> None:
    _subagent("target-bot")
    get_session_manager().set_current_session(SessionContext.create("anything"))

    result = await delegate_to_agent(target="target-bot", task="do it")

    assert result.success is True, result.content
    assert _session_and_tasks.submitted[0]["target"] == "target-bot"
    assert _session_and_tasks.submitted[0]["depth"] == 1


@pytest.mark.asyncio
async def test_delegate_refuses_unknown_and_primary_targets() -> None:
    get_session_manager().set_current_session(SessionContext.create("main"))

    unknown = await delegate_to_agent(target="ghost-bot", task="do it")
    primary = await delegate_to_agent(target="plan", task="do it")

    assert unknown.success is False
    assert "Unknown sub-agent" in unknown.content
    assert primary.success is False
    assert "Unknown sub-agent" in primary.content


@pytest.mark.asyncio
async def test_delegate_refuses_past_the_depth_ceiling() -> None:
    _subagent("deep-target")
    get_session_manager().set_current_session(SessionContext.create("main"))
    token = SPAWN_DEPTH.set(MAX_SPAWN_DEPTH)
    try:
        result = await delegate_to_agent(target="deep-target", task="do it")
    finally:
        SPAWN_DEPTH.reset(token)

    assert result.success is False
    assert "depth" in result.content.lower()


@pytest.mark.asyncio
async def test_project_subagent_is_delegable_from_its_workspace(
    _session_and_tasks, tmp_path
) -> None:
    workspace = tmp_path / "repo"
    directory = workspace / ".nova" / "agents" / "proj-bot"
    directory.mkdir(parents=True)
    (directory / "IDENTITY.md").write_text(
        "---\nname: Proj Bot\nmode: subagent\n---\n\nProject helper.\n",
        encoding="utf-8",
    )
    session = SessionContext.create("main")
    session.workspace_dir = str(workspace)
    get_session_manager().set_current_session(session)

    result = await delegate_to_agent(target="proj-bot", task="do it")

    assert result.success is True, result.content
    assert _session_and_tasks.submitted[0]["workspace"] == str(workspace)


@pytest.mark.asyncio
async def test_deleted_subagent_child_session_stays_hidden_from_session_list() -> None:
    from nova.server.session_service import SessionService

    class _Sessions:
        async def get_all_sessions(
            self,
            agent_key: str | None = None,
            columns: tuple[str, ...] | None = None,
        ) -> list[dict]:
            return [
                {
                    "id": "child-1",
                    "agent_key": "deleted-bot",
                    "parent_id": "parent-1",
                    "title": "child",
                    "updated_at": 2,
                    "workspace_dir": None,
                },
                {
                    "id": "root-1",
                    "agent_key": "deleted-bot",
                    "parent_id": None,
                    "title": "root",
                    "updated_at": 1,
                    "workspace_dir": None,
                },
            ]

    from nova.settings import get_settings

    service = SessionService(settings=get_settings(), data_source=_Sessions())  # type: ignore[arg-type]
    listed = await service.list_sessions()

    assert [item.id for item in listed.items] == ["root-1"]


class _FakeSessionSource:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    async def get_all_sessions(
        self,
        agent_key: str | None = None,
        columns: tuple[str, ...] | None = None,
    ) -> list[dict]:
        if columns:
            return [
                {name: row[name] for name in columns if name in row}
                for row in self._rows
            ]
        return list(self._rows)


def _row(row_id: str, agent_key: str, workspace: str, parent_id=None) -> dict:
    return {
        "id": row_id,
        "agent_key": agent_key,
        "parent_id": parent_id,
        "title": row_id,
        "updated_at": 1,
        "workspace_dir": workspace,
    }


@pytest.mark.asyncio
async def test_list_sessions_root_only_ignores_agent_mode(monkeypatch) -> None:
    """Root-only listing: parent_id alone decides; mode never consulted."""
    from nova.server.session_service import SessionService
    from nova.settings import get_settings

    _subagent("root-worker-bot")
    calls: list[tuple] = []

    def spy_definition(key, workspace_dir=None):
        calls.append((key, workspace_dir))
        if key in ("root-worker-bot", "general"):
            return SimpleNamespace(mode="subagent")
        if key == "primary-bot":
            return SimpleNamespace(mode="primary")
        return None

    monkeypatch.setattr("nova.agent.catalog.get_agent_definition", spy_definition)

    rows = [
        _row("root-worker-1", "root-worker-bot", "/ws-a"),
        _row("root-general-1", "general", "/ws-a"),
        _row("root-primary-1", "primary-bot", "/ws-a"),
        _row("child-primary-1", "primary-bot", "/ws-a", parent_id="parent-1"),
        _row("child-worker-1", "root-worker-bot", "/ws-a", parent_id="parent-1"),
    ]

    service = SessionService(
        settings=get_settings(), data_source=_FakeSessionSource(rows)  # type: ignore[arg-type]
    )
    listed = await service.list_sessions()

    assert {item.id for item in listed.items} == {
        "root-worker-1",
        "root-general-1",
        "root-primary-1",
    }
    assert calls == []


@pytest.mark.asyncio
async def test_list_sessions_caches_workspace_normalization(monkeypatch) -> None:
    import nova.server.session_service as session_service
    from nova.server.session_service import SessionService
    from nova.settings import get_settings

    monkeypatch.setattr(
        "nova.agent.catalog.get_agent_definition",
        lambda key, workspace_dir=None: SimpleNamespace(mode="primary"),
    )
    real_normalize = session_service.normalize_workspace_dir
    calls: list = []

    def spy_normalize(value):
        calls.append(value)
        return real_normalize(value)

    monkeypatch.setattr(session_service, "normalize_workspace_dir", spy_normalize)

    rows = (
        [_row(f"tmp-{rep}", "main", "/tmp") for rep in range(6)]
        + [_row(f"tmp-slash-{rep}", "main", "/tmp/") for rep in range(3)]
        + [_row(f"other-{rep}", "main", "/other") for rep in range(3)]
    )
    service = SessionService(
        settings=get_settings(), data_source=_FakeSessionSource(rows)  # type: ignore[arg-type]
    )
    listed = await service.list_sessions(workspace_dir="/tmp")

    assert {item.id for item in listed.items} == {
        row["id"] for row in rows if row["workspace_dir"].startswith("/tmp")
    }
    # One call for the query plus one per distinct raw row value (3),
    # not one per row (12).
    assert len(calls) <= 4
