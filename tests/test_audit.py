"""Audit seam: events, JSONL sink, approval and budget wiring."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from nova.audit import (
    AuditEvent,
    JsonlAuditSink,
    record_audit,
    set_audit_sink,
)
from nova.identity import Identity, reset_identity, use_identity
from nova.tools.approval import ApprovalManager


class _CaptureSink:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def write(self, event: AuditEvent) -> None:
        self.events.append(event)


@pytest.fixture(autouse=True)
def _reset_audit_state():
    set_audit_sink(None)
    token = use_identity(None)
    yield
    reset_identity(token)
    set_audit_sink(None)


def _event(event: str = "test.event") -> AuditEvent:
    return AuditEvent(
        event=event,
        tenant_id="acme",
        user_id="alice",
        action="turn.start",
        resource="chat",
        outcome="denied",
        metadata={"k": 1},
        created_at=123,
    )


def test_audit_event_to_dict_contains_all_fields() -> None:
    assert _event().to_dict() == {
        "event": "test.event",
        "tenant_id": "acme",
        "user_id": "alice",
        "action": "turn.start",
        "resource": "chat",
        "outcome": "denied",
        "metadata": {"k": 1},
        "created_at": 123,
    }


def test_jsonl_sink_appends_one_line_per_event(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "audit.jsonl"
    sink = JsonlAuditSink(path)
    sink.write(_event("one"))
    sink.write(_event("two"))

    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["event"] for line in lines] == ["one", "two"]


def test_jsonl_sink_swallows_write_failure(tmp_path: Path) -> None:
    # Sink path is an existing directory: open() fails with OSError.
    JsonlAuditSink(tmp_path).write(_event())


def test_record_audit_uses_current_identity_and_installed_sink() -> None:
    capture = _CaptureSink()
    set_audit_sink(capture)
    token = use_identity(Identity(user_id="alice", tenant_id="acme"))
    try:
        record_audit("approval.resolved", action="rule", outcome="allowed")
    finally:
        reset_identity(token)

    assert len(capture.events) == 1
    event = capture.events[0]
    assert event.user_id == "alice"
    assert event.tenant_id == "acme"


def test_default_sink_writes_under_nova_home(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "nova-home"
    monkeypatch.setenv("NOVA_HOME", str(home))
    set_audit_sink(None)

    record_audit("budget.exceeded", action="turn.start", outcome="denied")

    path = home / "logs" / "audit.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["event"] == "budget.exceeded"


def test_approval_request_and_resolve_emit_audit_events() -> None:
    capture = _CaptureSink()
    set_audit_sink(capture)
    manager = ApprovalManager()

    req_id = manager.pre_request(
        "rm -rf /tmp/x SECRET-COMMAND",
        session_id="s1",
        rule="destructive",
        tool_name="bash",
        dangerous=True,
    )
    assert req_id
    assert manager.resolve(req_id, approved=True, remember=True) is True
    assert manager.resolve("missing", approved=True) is False

    assert [e.event for e in capture.events] == [
        "approval.requested",
        "approval.resolved",
    ]
    requested, resolved = capture.events
    assert requested.action == "destructive"
    assert requested.resource == "bash"
    assert requested.outcome == "pending"
    assert requested.metadata == {
        "request_id": req_id,
        "session_id": "s1",
        "dangerous": True,
    }
    assert "SECRET-COMMAND" not in json.dumps(requested.to_dict())
    assert resolved.action == "destructive"
    assert resolved.resource == "bash"
    assert resolved.outcome == "allowed"
    assert resolved.metadata == {
        "request_id": req_id,
        "session_id": "s1",
        "remember": True,
        "dangerous": True,
    }


def test_approval_denied_and_granted_suppression_emit_correctly() -> None:
    capture = _CaptureSink()
    set_audit_sink(capture)
    manager = ApprovalManager()

    req_id = manager.pre_request(
        "git push --force", session_id="s1", rule="git-path", dangerous=False
    )
    assert manager.resolve(req_id, approved=False) is True
    assert capture.events[-1].outcome == "denied"
    assert capture.events[-1].metadata["remember"] is False
    # Fallback resource/action naming when tool_name is empty.
    assert capture.events[-1].resource == "git-path"

    # A granted re-request creates no pending request and emits nothing.
    granted_id = manager.pre_request(
        "git push --force origin main", session_id="s1", rule="r2"
    )
    manager.resolve(granted_id, approved=True, remember=True)
    count = len(capture.events)
    assert (
        manager.pre_request("git push --force origin other", session_id="s1", rule="r2")
        == ""
    )
    assert len(capture.events) == count


class _FakeUsageSource:
    def __init__(self, rows) -> None:
        self.rows = rows

    async def usage_by_model(self, session_id=None, since=None):
        return [dict(row) for row in self.rows]


def _budget_settings(
    tmp_path, monkeypatch, *, token_limit=0, cost_limit=0.0, models=None
):
    from nova.settings import BudgetSettings, Settings

    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    if models is not None:
        (home / "models.json").write_text(
            json.dumps({"catalogue": {"models": models}}), encoding="utf-8"
        )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    return replace(
        settings,
        budget=BudgetSettings(daily_token_limit=token_limit, daily_cost_usd=cost_limit),
        logs_dir=tmp_path / "logs",
    )


@pytest.mark.asyncio
async def test_budget_token_rejection_emits_audit(monkeypatch, tmp_path: Path) -> None:
    from nova.server.budget_guard import BudgetExceeded, check_daily_budget

    capture = _CaptureSink()
    set_audit_sink(capture)
    settings = _budget_settings(tmp_path, monkeypatch, token_limit=10)
    source = _FakeUsageSource([{"model": "m", "input": 20, "output": 0}])

    with pytest.raises(BudgetExceeded):
        await check_daily_budget(settings, source, entry="cron")

    assert len(capture.events) == 1
    event = capture.events[0]
    assert event.event == "budget.exceeded"
    assert event.action == "turn.start"
    assert event.resource == "cron"
    assert event.outcome == "denied"
    assert event.metadata["tokens_used"] == 20
    assert event.metadata["token_limit"] == 10
    assert event.metadata["cost_limit"] == 0.0
    assert "tokens" in event.metadata["reason"]


@pytest.mark.asyncio
async def test_budget_cost_rejection_emits_audit(monkeypatch, tmp_path: Path) -> None:
    from nova.server.budget_guard import BudgetExceeded, check_daily_budget

    capture = _CaptureSink()
    set_audit_sink(capture)
    models = {"priced": {"cost": {"input": 10.0, "output": 20.0}}}
    settings = _budget_settings(tmp_path, monkeypatch, cost_limit=1.0, models=models)
    source = _FakeUsageSource(
        [{"model": "priced", "input": 1_000_000, "output": 0, "cache_read": 0}]
    )

    with pytest.raises(BudgetExceeded):
        await check_daily_budget(settings, source, entry="chat")

    assert len(capture.events) == 1
    event = capture.events[0]
    assert event.event == "budget.exceeded"
    assert event.resource == "chat"
    assert event.metadata["cost_used"] == pytest.approx(10.0)
    assert event.metadata["cost_limit"] == 1.0
    assert "cost" in event.metadata["reason"]
