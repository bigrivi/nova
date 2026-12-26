"""Who may delegate to whom, under the file catalog.

The roster in the system prompt is the offer; the hard checks at call time
are only depth and that the target exists in the catalog as a sub-agent.
There is no parent/child ownership: any visible sub-agent may be called.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from nova.agent.catalog import write_agent_definition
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
def _clear_session():
    """The current session is a process-global ContextVar; leave it as found."""
    manager = get_session_manager()
    previous = manager.get_current_session()
    yield
    manager.set_current_session(previous)


@pytest.fixture(autouse=True)
def _stub_tasks(monkeypatch: pytest.MonkeyPatch):
    stub = _StubTasks()
    monkeypatch.setattr("nova.tasks.manager.get_background_task_manager", lambda: stub)
    return stub


def _subagent(key: str) -> None:
    write_agent_definition(key, name=key, mode="subagent", body="You help.")


@pytest.mark.asyncio
async def test_any_catalog_subagent_may_be_called(_stub_tasks) -> None:
    _subagent("foreign-child")
    get_session_manager().set_current_session(SessionContext.create("mine"))

    result = await delegate_to_agent(target="foreign-child", task="do it")

    assert result.success is True, result.content
    assert _stub_tasks.submitted and _stub_tasks.submitted[0]["kind"] == "subagent"
    assert _stub_tasks.submitted[0]["target"] == "foreign-child"


@pytest.mark.asyncio
async def test_an_unknown_target_is_refused() -> None:
    get_session_manager().set_current_session(SessionContext.create("mine"))

    result = await delegate_to_agent(target="no-such-agent", task="do it")

    assert result.success is False
    assert "Unknown sub-agent" in result.content
    assert "no-such-agent" in result.content


@pytest.mark.asyncio
async def test_a_primary_agent_is_not_a_delegation_target() -> None:
    get_session_manager().set_current_session(SessionContext.create("mine"))

    result = await delegate_to_agent(target="plan", task="do it")

    assert result.success is False
    assert "Unknown sub-agent" in result.content
