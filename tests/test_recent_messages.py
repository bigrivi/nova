"""``get_recent_messages`` on both repositories, plus the session_message probe."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from novakit.session.models import NewMessage, Session

from nova.db.config import DatabaseConfig
from nova.db.in_memory.repository import InMemoryRepository
from nova.db.repository import MAX_RECENT_MESSAGES
from nova.db.sqlite.repository import SqliteRepository
from nova.tools.session_message import _last_user_message


@pytest_asyncio.fixture(params=["sqlite", "memory"])
async def repository(request: pytest.FixtureRequest, tmp_path: Path):
    if request.param == "sqlite":
        repo: SqliteRepository | InMemoryRepository = SqliteRepository(
            DatabaseConfig(path=str(tmp_path / "recent.db"))
        )
    else:
        repo = InMemoryRepository()
    await repo.connect()
    yield repo
    await repo.close()


async def _seed(
    repository: Any, session_id: str, rows: list[tuple[str, str, int]]
) -> None:
    await repository.save_session(Session(id=session_id))
    for role, content, time_created in rows:
        await repository.add_message(
            NewMessage(session_id, role, content, time_created=time_created)
        )


@pytest.mark.asyncio
async def test_recent_n_ascending_mixed_roles(repository: Any) -> None:
    await _seed(
        repository,
        "s1",
        [
            ("user", "m1", 10),
            ("assistant", "m2", 20),
            ("user", "m3", 30),
            ("assistant", "m4", 40),
            ("user", "m5", 50),
        ],
    )

    recent = await repository.get_recent_messages("s1", limit=2)
    assert [m.content for m in recent] == ["m4", "m5"]

    everything = await repository.get_recent_messages("s1")
    assert [m.content for m in everything] == ["m1", "m2", "m3", "m4", "m5"]
    # Same ascending order as get_messages on the same rows.
    assert [m.id for m in everything] == [
        m.id for m in await repository.get_messages("s1")
    ]


@pytest.mark.asyncio
async def test_recent_role_filter(repository: Any) -> None:
    await _seed(
        repository,
        "s1",
        [
            ("user", "u1", 10),
            ("assistant", "a1", 20),
            ("user", "u2", 30),
            ("assistant", "a2", 40),
        ],
    )

    latest_user = await repository.get_recent_messages("s1", limit=1, role="user")
    assert [m.content for m in latest_user] == ["u2"]

    users = await repository.get_recent_messages("s1", limit=50, role="user")
    assert [m.content for m in users] == ["u1", "u2"]
    assert all(m.role == "user" for m in users)


@pytest.mark.asyncio
async def test_recent_same_timestamp_keeps_insertion_order(repository: Any) -> None:
    await _seed(
        repository,
        "s1",
        [
            ("user", "first", 100),
            ("assistant", "second", 100),
            ("user", "third", 100),
        ],
    )

    recent = await repository.get_recent_messages("s1", limit=2)
    assert [m.content for m in recent] == ["second", "third"]

    latest_user = await repository.get_recent_messages("s1", limit=1, role="user")
    assert [m.content for m in latest_user] == ["third"]


@pytest.mark.asyncio
async def test_recent_nonpositive_limit_and_empty_session(repository: Any) -> None:
    await _seed(repository, "s1", [("user", "u1", 10)])
    await repository.save_session(Session(id="empty"))

    assert await repository.get_recent_messages("s1", limit=0) == []
    assert await repository.get_recent_messages("s1", limit=-3) == []
    assert await repository.get_recent_messages("empty") == []
    assert await repository.get_recent_messages("missing") == []


@pytest.mark.asyncio
async def test_recent_limit_clamped_to_max(repository: Any) -> None:
    total = MAX_RECENT_MESSAGES + 5
    await repository.save_session(Session(id="s1"))
    for index in range(total):
        await repository.add_message(
            NewMessage("s1", "user", f"m{index}", time_created=index)
        )

    recent = await repository.get_recent_messages("s1", limit=10_000)
    assert len(recent) == MAX_RECENT_MESSAGES
    assert recent[0].content == "m5"
    assert recent[-1].content == f"m{total - 1}"


@pytest.mark.asyncio
async def test_recent_excludes_compacted_like_default_get_messages(
    repository: Any,
) -> None:
    await _seed(
        repository,
        "s1",
        [("user", "old ask", 10), ("user", "compacted ask", 20)],
    )
    compacted = (await repository.get_recent_messages("s1", limit=1, role="user"))[0]
    await repository.mark_messages_compacted_by_ids("s1", [compacted.id])

    recent = await repository.get_recent_messages("s1", limit=1, role="user")
    assert [m.content for m in recent] == ["old ask"]


class _RecentOnlySource:
    """Only the new bounded probe; the full scan explodes if touched."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, str | None]] = []

    async def get_recent_messages(
        self, session_id: str, limit: int = 50, *, role: str | None = None
    ) -> list[Any]:
        self.calls.append((session_id, limit, role))
        return [SimpleNamespace(role="user", content="  via   recent ")]

    async def get_messages(self, session_id: str) -> list[Any]:
        raise AssertionError("full scan must not run")


class _LegacySource:
    """No ``get_recent_messages`` attribute at all."""

    async def get_messages(self, session_id: str) -> list[Any]:
        return [
            SimpleNamespace(role="user", content="legacy ask"),
            SimpleNamespace(role="assistant", content="working"),
        ]


class _NoRoleFilterSource:
    """New method present, but its signature rejects the ``role`` kwarg."""

    async def get_recent_messages(self, session_id: str, limit: int = 1) -> list[Any]:
        raise TypeError("unexpected keyword argument 'role'")

    async def get_messages(self, session_id: str) -> list[Any]:
        return [SimpleNamespace(role="user", content="fallback ask")]


class _EmptyRecentSource:
    async def get_recent_messages(
        self, session_id: str, limit: int = 50, *, role: str | None = None
    ) -> list[Any]:
        return []

    async def get_messages(self, session_id: str) -> list[Any]:
        return [SimpleNamespace(role="user", content="from full scan")]


@pytest.mark.asyncio
async def test_latest_by_session_picks_newest_per_session(
    repository: Any,
) -> None:
    await _seed(
        repository,
        "s1",
        [
            ("user", "s1 old", 10),
            ("assistant", "s1 reply", 20),
            ("user", "s1 new", 30),
        ],
    )
    await _seed(
        repository,
        "s2",
        [("user", "s2 first", 100), ("user", "s2 second", 100)],
    )
    await _seed(repository, "s3", [("assistant", "no user here", 10)])

    latest = await repository.get_latest_messages_by_session(["s1", "s2", "s3"])
    assert {sid: m.content for sid, m in latest.items()} == {
        "s1": "s1 new",
        "s2": "s2 second",
    }
    # Consistent with the per-session limit=1 probe.
    for sid in ("s1", "s2"):
        probe = await repository.get_recent_messages(sid, limit=1, role="user")
        assert latest[sid].id == probe[0].id
    assert await repository.get_latest_messages_by_session([]) == {}


@pytest.mark.asyncio
async def test_latest_by_session_excludes_compacted(repository: Any) -> None:
    await _seed(
        repository,
        "s1",
        [("user", "kept", 10), ("user", "compacted newest", 20)],
    )
    newest = (await repository.get_recent_messages("s1", limit=1, role="user"))[0]
    await repository.mark_messages_compacted_by_ids("s1", [newest.id])

    latest = await repository.get_latest_messages_by_session(["s1"])
    assert latest["s1"].content == "kept"

    assistants = await repository.get_latest_messages_by_session(
        ["s1"], role="assistant"
    )
    assert assistants == {}


@pytest.mark.asyncio
async def test_messages_since_boundaries_and_order(repository: Any) -> None:
    await _seed(
        repository,
        "s1",
        [
            ("user", "at-30", 30),
            ("user", "at-10", 10),
            ("assistant", "at-20", 20),
        ],
    )
    compacted = await repository.get_recent_messages("s1", limit=1)
    await repository.mark_messages_compacted_by_ids("s1", [compacted[0].id])

    # Strictly greater than the bound, ascending, compacted excluded.
    since_10 = await repository.get_messages_since("s1", 10)
    assert [m.content for m in since_10] == ["at-20"]
    assert [m.content for m in await repository.get_messages_since("s1", 0)] == [
        "at-10",
        "at-20",
    ]
    assert [m.content for m in await repository.get_messages_since("s1", -5)] == [
        "at-10",
        "at-20",
    ]
    with_compacted = await repository.get_messages_since(
        "s1", 0, include_compacted=True
    )
    assert [m.content for m in with_compacted] == ["at-10", "at-20", "at-30"]


@pytest.mark.asyncio
async def test_last_user_message_prefers_recent_probe() -> None:
    source = _RecentOnlySource()
    assert await _last_user_message(source, "peer-1") == "via recent"
    assert source.calls == [("peer-1", 1, "user")]


@pytest.mark.asyncio
async def test_last_user_message_falls_back_without_recent_method() -> None:
    assert await _last_user_message(_LegacySource(), "peer-1") == "legacy ask"


@pytest.mark.asyncio
async def test_last_user_message_falls_back_when_role_filter_unavailable() -> None:
    assert await _last_user_message(_NoRoleFilterSource(), "peer-1") == "fallback ask"


@pytest.mark.asyncio
async def test_last_user_message_falls_back_when_recent_empty() -> None:
    assert await _last_user_message(_EmptyRecentSource(), "peer-1") == "from full scan"
