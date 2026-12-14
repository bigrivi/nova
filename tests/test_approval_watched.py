"""Watched vs unwatched approval waits for headless turns.

An unattended approval expires only while nobody watches the turn. Each
heartbeat of ``wait_with_heartbeat`` asks APPROVAL_WATCHER whether a client
currently follows the session: an unwatched stretch counts towards
UNATTENDED_APPROVAL_TIMEOUT, a watched stretch clears that countdown, and a
watched wait still ends at WATCHED_APPROVAL_TIMEOUT so an open-but-abandoned
terminal cannot hold the turn forever.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import nova.tools.approval as approval_module
from nova.server.goal_runner import GoalRunner
from nova.server.request_registry import RequestRegistry
from nova.tools.approval import UNATTENDED, ApprovalManager


def _watch(monkeypatch: pytest.MonkeyPatch, seen: dict[str, bool]) -> None:
    """Point the approval wait at a scriptable watched flag."""
    monkeypatch.setattr(
        approval_module, "APPROVAL_WATCHER", lambda sid: seen["watched"]
    )


async def _verdicts(
    manager: ApprovalManager, req_id: str, interval: float = 0.01
) -> list[bool | None]:
    """Drain ``wait_with_heartbeat`` until it yields a verdict."""
    seen: list[bool | None] = []
    async for verdict in manager.wait_with_heartbeat(
        req_id, heartbeat_interval=interval  # type: ignore[arg-type]
    ):
        seen.append(verdict)
    return seen


@pytest.mark.asyncio
async def test_unwatched_headless_approval_expires(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody watching: the 60s rule still refuses, just on a short clock."""
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.05)
    _watch(monkeypatch, {"watched": False})
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("rm -rf /", "", session_id="s1", rule="r")

        verdicts = await _verdicts(manager, req_id)

        assert verdicts and verdicts[-1] is False
        assert manager.get_pending() == []
        assert manager.resolve(req_id, approved=True) is False
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_watched_headless_approval_outlives_unwatched_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Someone watching: the wait rides past the unwatched deadline."""
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.05)
    monkeypatch.setattr(approval_module, "WATCHED_APPROVAL_TIMEOUT", 10.0)
    _watch(monkeypatch, {"watched": True})
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("git push", "", session_id="s1", rule="r")

        async def answer_later() -> None:
            await asyncio.sleep(0.15)
            assert manager.resolve(req_id, approved=True)

        waiter = asyncio.create_task(_verdicts(manager, req_id))
        answer = asyncio.create_task(answer_later())
        verdicts = await asyncio.wait_for(waiter, timeout=5)
        await asyncio.wait_for(answer, timeout=5)

        assert verdicts and verdicts[-1] is True
        assert any(tick is None for tick in verdicts)
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_watched_headless_approval_expires_at_watched_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Watched forever is still not forever: the watched cap refuses."""
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 10.0)
    monkeypatch.setattr(approval_module, "WATCHED_APPROVAL_TIMEOUT", 0.05)
    _watch(monkeypatch, {"watched": True})
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("git push", "", session_id="s1", rule="r")

        verdicts = await _verdicts(manager, req_id)

        assert verdicts and verdicts[-1] is False
        assert manager.get_pending() == []
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_look_away_then_look_back_resets_the_countdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unwatched for a while, then watched: the countdown starts over."""
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.3)
    monkeypatch.setattr(approval_module, "WATCHED_APPROVAL_TIMEOUT", 10.0)
    seen = {"watched": False}
    _watch(monkeypatch, seen)
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("git push", "", session_id="s1", rule="r")
        waiter = asyncio.create_task(_verdicts(manager, req_id))

        await asyncio.sleep(0.1)
        seen["watched"] = True
        # Past the 0.3s mark in total, but only 0.1s of it was unwatched.
        await asyncio.sleep(0.25)
        assert manager.get_pending() != [], "being watched must clear the timer"
        assert manager.resolve(req_id, approved=True)

        verdicts = await asyncio.wait_for(waiter, timeout=5)
        assert verdicts and verdicts[-1] is True
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_look_back_then_look_away_starts_the_countdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Watched for a while, then abandoned: the countdown starts and fires."""
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.15)
    monkeypatch.setattr(approval_module, "WATCHED_APPROVAL_TIMEOUT", 10.0)
    seen = {"watched": True}
    _watch(monkeypatch, seen)
    token = UNATTENDED.set(True)
    try:
        manager = ApprovalManager()
        req_id = manager.pre_request("git push", "", session_id="s1", rule="r")
        waiter = asyncio.create_task(_verdicts(manager, req_id))

        await asyncio.sleep(0.1)
        assert manager.get_pending() != []
        seen["watched"] = False

        verdicts = await asyncio.wait_for(waiter, timeout=5)
        assert verdicts and verdicts[-1] is False
        assert manager.get_pending() == []
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_attended_approval_ignores_the_watcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attended turns wait forever no matter what the watcher reports."""
    monkeypatch.setattr(approval_module, "UNATTENDED_APPROVAL_TIMEOUT", 0.05)
    _watch(monkeypatch, {"watched": False})
    manager = ApprovalManager()
    req_id = manager.pre_request("rm -rf /", "", session_id="s1", rule="r")
    abort = asyncio.Event()

    async def consume() -> list[bool | None]:
        seen: list[bool | None] = []
        async for tick in manager.wait_with_heartbeat(
            req_id, heartbeat_interval=0.01, abort_event=abort  # type: ignore[arg-type]
        ):
            seen.append(tick)
        return seen

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.12)
    assert manager.get_pending() != [], "no timeout may refuse an attended prompt"
    abort.set()
    seen_ticks = await asyncio.wait_for(task, timeout=2)

    assert all(tick is None for tick in seen_ticks)
    assert manager.get_pending() == []


@pytest.mark.asyncio
async def test_is_watched_only_counts_active_headless_slots() -> None:
    """User slots, detached slots and done slots are all "not watched"."""
    registry = RequestRegistry()
    assert registry.is_watched("missing") is False

    await registry.try_register("u1", object(), origin="user")
    assert registry.is_watched("u1") is False

    await registry.try_register("h1", object(), origin="headless")
    assert registry.is_watched("h1") is True

    assert await registry.detach("h1") is True
    assert registry.is_watched("h1") is False

    assert await registry.reattach("h1", object()) is True
    assert registry.is_watched("h1") is True

    assert await registry.mark_done("h1") is True
    assert registry.is_watched("h1") is False


@pytest.mark.asyncio
async def test_goal_continuation_permits_approval_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Goal turns must ask (not dontAsk) so a watcher can approve them."""
    seen: dict[str, object] = {}

    async def fake_start(
        chat_service: object,
        session_id: str,
        text: str,
        metadata: dict[str, str],
        *,
        permission_mode: object = "sentinel",
    ) -> bool:
        seen["permission_mode"] = permission_mode
        return True

    monkeypatch.setattr(
        "nova.server.headless_turn.start_headless_turn", fake_start
    )
    runner = GoalRunner(SimpleNamespace(), data_source=SimpleNamespace())

    assert await runner._default_start_turn("s1", "go", {"source": "goal"}) is True
    assert seen["permission_mode"] is None
