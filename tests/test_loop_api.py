"""Loop routes: set/pause/resume/stop, validation, and the loops overview."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from nova.db import get_default_data_source
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.scheduler.models import ScheduledJob
from nova.server import create_app
from nova.settings import Settings, get_settings


@pytest_asyncio.fixture
async def repository(tmp_path):  # type: ignore[no-untyped-def]
    """Scratch sqlite DB backing the routes."""
    await init_db(DatabaseConfig(path=str(tmp_path / "loops.db")))
    yield await get_default_data_source()
    await close_db()


@pytest_asyncio.fixture
async def app_client(monkeypatch, tmp_path, repository):  # type: ignore[no-untyped-def]
    """Real app + TestClient (no lifespan: routes use the lazy handler)."""
    home = tmp_path / "loop-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    settings = Settings.load_config()
    app = create_app(settings=settings)
    yield app, TestClient(app)
    get_settings.cache_clear()


async def _make_session(repository, session_id: str) -> None:
    from nova.session.manager import SessionContext

    now = int(time.time() * 1000)
    await repository.save_session(
        SessionContext(id=session_id, agent_key="main", created_at=now, updated_at=now)
    )


def _set_body(**overrides):  # type: ignore[no-untyped-def]
    body = {
        "action": "set",
        "prompt": "check the build",
        "interval_seconds": 120,
        "times_limit": None,
    }
    body.update(overrides)
    return body


@pytest.mark.asyncio
async def test_get_loop_null_and_missing_session_404(app_client, repository):  # type: ignore[no-untyped-def]
    _, client = app_client
    assert client.get("/api/sessions/nope/loop").status_code == 404
    assert (
        client.post("/api/sessions/nope/loop", json={"action": "pause"}).status_code
        == 404
    )
    await _make_session(repository, "s1")
    response = client.get("/api/sessions/s1/loop")
    assert response.status_code == 200
    assert response.json() == {"loop": None}


@pytest.mark.asyncio
async def test_set_returns_loop_shape_and_replaces(app_client, repository):  # type: ignore[no-untyped-def]
    _, client = app_client
    await _make_session(repository, "s1")

    before = int(time.time() * 1000)
    response = client.post("/api/sessions/s1/loop", json=_set_body())
    assert response.status_code == 200, response.text
    loop = response.json()["loop"]
    assert set(loop) == {
        "id",
        "session_id",
        "prompt",
        "mode",
        "interval_seconds",
        "ticks",
        "max_ticks",
        "times_limit",
        "until_condition",
        "until_command",
        "forever",
        "status",
        "next_run_at",
        "last_run_at",
        "last_status",
        "last_error",
        "quiet_streak",
        "created_at",
        "updated_at",
        "expires_at",
    }
    assert loop["session_id"] == "s1"
    assert loop["prompt"] == "check the build"
    assert loop["mode"] == "fixed"
    assert loop["interval_seconds"] == 120
    assert loop["ticks"] == 0
    assert loop["max_ticks"] == 100
    assert loop["times_limit"] is None
    assert loop["until_condition"] == ""
    assert loop["until_command"] == ""
    assert loop["forever"] is False
    assert loop["status"] == "active"
    assert loop["next_run_at"] is not None and loop["next_run_at"] >= before
    assert loop["last_run_at"] is None
    assert loop["last_status"] == ""
    assert loop["last_error"] == ""
    assert loop["quiet_streak"] == 0
    assert loop["expires_at"] is not None

    replaced = client.post(
        "/api/sessions/s1/loop", json=_set_body(prompt="other", interval_seconds=None)
    )
    assert replaced.status_code == 200
    new_loop = replaced.json()["loop"]
    assert new_loop["id"] != loop["id"]
    assert new_loop["mode"] == "selfpace"
    assert new_loop["interval_seconds"] is None
    assert client.get("/api/sessions/s1/loop").json()["loop"]["id"] == new_loop["id"]
    assert len(client.get("/api/loops").json()["loops"]) == 1


@pytest.mark.asyncio
async def test_set_validation_rejects_bad_bodies(app_client, repository):  # type: ignore[no-untyped-def]
    _, client = app_client
    await _make_session(repository, "s1")
    bad_bodies = [
        _set_body(prompt=123),
        _set_body(prompt="x" * 4001),
        _set_body(interval_seconds=10),  # below the 30s minimum
        _set_body(interval_seconds=120.5),
        _set_body(interval_seconds=True),
        _set_body(times_limit=0),
        _set_body(times_limit=-3),
        _set_body(times_limit="3"),
        _set_body(until_condition=42),
        _set_body(until_condition="x" * 2001),
        _set_body(until_command=42),
        _set_body(until_command="x" * 2001),
        _set_body(forever="yes"),
        _set_body(later=1),
        {"action": "bogus"},
        {},
    ]
    for body in bad_bodies:
        response = client.post("/api/sessions/s1/loop", json=body)
        assert response.status_code == 400, (body, response.text)
    assert client.get("/api/sessions/s1/loop").json() == {"loop": None}


@pytest.mark.asyncio
async def test_set_forever_and_later(app_client, repository):  # type: ignore[no-untyped-def]
    _, client = app_client
    await _make_session(repository, "s1")
    response = client.post(
        "/api/sessions/s1/loop",
        json=_set_body(forever=True, later=True, times_limit=5),
    )
    loop = response.json()["loop"]
    assert loop["forever"] is True
    assert loop["max_ticks"] == 0
    assert loop["expires_at"] is None
    assert loop["times_limit"] == 5
    assert loop["next_run_at"] >= int(time.time() * 1000) + 120_000 - 5_000


@pytest.mark.asyncio
async def test_pause_resume_stop_status_codes(app_client, repository):  # type: ignore[no-untyped-def]
    _, client = app_client
    await _make_session(repository, "s1")

    for action in ("pause", "resume", "stop"):
        response = client.post("/api/sessions/s1/loop", json={"action": action})
        assert response.status_code == 409, (action, response.text)

    client.post("/api/sessions/s1/loop", json=_set_body())
    assert (
        client.post("/api/sessions/s1/loop", json={"action": "resume"}).status_code
        == 409
    )

    paused = client.post("/api/sessions/s1/loop", json={"action": "pause"})
    assert paused.status_code == 200
    assert paused.json()["loop"]["status"] == "paused"
    assert paused.json()["loop"]["next_run_at"] is None
    assert (
        client.post("/api/sessions/s1/loop", json={"action": "pause"}).status_code
        == 409
    )

    resumed = client.post("/api/sessions/s1/loop", json={"action": "resume"})
    assert resumed.status_code == 200
    assert resumed.json()["loop"]["status"] == "active"
    assert resumed.json()["loop"]["next_run_at"] is not None

    stopped = client.post("/api/sessions/s1/loop", json={"action": "stop"})
    assert stopped.status_code == 200
    assert stopped.json() == {"loop": None}
    assert client.get("/api/sessions/s1/loop").json() == {"loop": None}
    assert (
        client.post("/api/sessions/s1/loop", json={"action": "stop"}).status_code
        == 409
    )


@pytest.mark.asyncio
async def test_loops_overview_sorted_and_schedules_exclude_loops(  # type: ignore[no-untyped-def]
    app_client, repository
):
    _, client = app_client
    await _make_session(repository, "s1")
    await _make_session(repository, "s2")
    first = client.post("/api/sessions/s1/loop", json=_set_body()).json()["loop"]
    await asyncio.sleep(0.002)
    second = client.post("/api/sessions/s2/loop", json=_set_body()).json()["loop"]

    loops = client.get("/api/loops").json()["loops"]
    assert [loop["id"] for loop in loops] == [second["id"], first["id"]]

    # The schedules surface keeps its old behavior: loop rows are invisible.
    assert client.get("/api/schedules").json() == {"schedules": []}
    assert (
        client.request(
            "PATCH", f"/api/schedules/{first['id']}", json={"enabled": False}
        ).status_code
        == 404
    )
    assert client.delete(f"/api/schedules/{first['id']}").status_code == 404
    assert (
        client.post(f"/api/schedules/{first['id']}/run").status_code == 404
    )
    assert (
        client.post(
            "/api/schedules",
            json={
                "name": "x",
                "prompt": "y",
                "kind": "loop",
                "session_id": "s1",
            },
        ).status_code
        == 400
    )
    # None of the 404s above touched the loop row.
    assert client.get("/api/sessions/s1/loop").json()["loop"]["id"] == first["id"]


@pytest.mark.asyncio
async def test_loop_row_round_trips_through_sqlite(repository):  # type: ignore[no-untyped-def]
    """The widened scheduled_jobs columns survive a sqlite round-trip."""
    job = ScheduledJob(
        id="loop-1",
        name="loop",
        prompt="check",
        kind="loop",
        session_id="s1",
        next_run_at=1000,
        loop_mode="fixed",
        interval_seconds=120,
        ticks=3,
        max_ticks=100,
        times_limit=10,
        until_condition="green",
        until_command="pytest -q",
        last_reply_digest="abc",
        quiet_streak=2,
        loop_status="active",
        judge_failures=1,
        expires_at=9999,
        loop_forever=1,
    )
    await repository.create_schedule(job)
    stored = await repository.get_schedule("loop-1")
    assert stored is not None
    assert stored.loop_mode == "fixed"
    assert stored.interval_seconds == 120
    assert stored.ticks == 3
    assert stored.max_ticks == 100
    assert stored.times_limit == 10
    assert stored.until_condition == "green"
    assert stored.until_command == "pytest -q"
    assert stored.last_reply_digest == "abc"
    assert stored.quiet_streak == 2
    assert stored.loop_status == "active"
    assert stored.judge_failures == 1
    assert stored.expires_at == 9999
    assert stored.loop_forever == 1

    stored.ticks = 4
    stored.until_command = "make check"
    assert await repository.update_schedule(stored) is True
    updated = await repository.get_schedule("loop-1")
    assert updated is not None
    assert updated.ticks == 4
    assert updated.until_command == "make check"


@pytest.mark.asyncio
async def test_set_empty_prompt_and_until_command_passthrough(app_client, repository):  # type: ignore[no-untyped-def]
    _, client = app_client
    await _make_session(repository, "s1")

    for prompt in ("", None, "   "):
        response = client.post(
            "/api/sessions/s1/loop",
            json=_set_body(prompt=prompt, until_command="  pytest -q  "),
        )
        assert response.status_code == 200, response.text
        loop = response.json()["loop"]
        assert loop["prompt"] == ""
        assert loop["until_command"] == "pytest -q"

    fetched = client.get("/api/sessions/s1/loop").json()["loop"]
    assert fetched["prompt"] == ""
    assert fetched["until_command"] == "pytest -q"
