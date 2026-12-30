"""Cursor pagination of session messages: stores, alignment, endpoint."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from novakit.session.models import Message, MessageFilter, NewMessage, Session

from nova.db.config import DatabaseConfig
from nova.db.in_memory.repository import InMemoryRepository
from nova.db.sqlite.repository import SqliteRepository
from nova.server.deps import get_session_service
from nova.server.routers.sessions import router
from nova.server.session_service import SessionService
from nova.settings import get_settings

Repository = SqliteRepository | InMemoryRepository

_TWO_TURNS: list[tuple[str, str, int]] = [
    ("user", "u1", 10),
    ("assistant", "a1", 20),
    ("tool", "t1", 30),
    ("assistant", "a2", 40),
    ("user", "u2", 50),
    ("assistant", "a3", 60),
    ("tool", "t2", 70),
    ("assistant", "a4", 80),
]


@pytest_asyncio.fixture(params=["sqlite", "memory"])
async def repository(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[Repository]:
    repo: Repository
    if request.param == "sqlite":
        repo = SqliteRepository(DatabaseConfig(path=str(tmp_path / "page.db")))
    else:
        repo = InMemoryRepository()
    await repo.connect()
    yield repo
    await repo.close()


async def _add_one(
    repository: Repository,
    session_id: str,
    role: str,
    content: str,
    time_created: int,
    *,
    summary: bool = False,
) -> Message:
    return await repository.add_message(
        NewMessage(
            session_id,
            role,
            content,
            summary=summary,
            time_created=time_created,
        )
    )


async def _seed(
    repository: Repository,
    session_id: str,
    rows: Sequence[tuple[str, str, int]],
) -> list[Message]:
    await repository.save_session(Session(id=session_id))
    seeded = []
    for role, content, time_created in rows:
        seeded.append(
            await _add_one(repository, session_id, role, content, time_created)
        )
    return seeded


# --- repository: paging and turn alignment ---------------------------------


@pytest.mark.asyncio
async def test_newest_page_extends_back_to_user_when_limit_lands_mid_turn(
    repository: Repository,
) -> None:
    seeded = await _seed(repository, "s1", _TWO_TURNS)

    page, has_more = await repository.get_messages_page("s1", limit=2)

    # Newest two are tool/assistant rows of u2's turn; the page grows
    # backwards to that turn's user record instead of splitting the turn.
    assert [m.content for m in page] == ["u2", "a3", "t2", "a4"]
    assert page[0].role == "user"
    assert [m.id for m in page] == [m.id for m in seeded[4:]]
    assert has_more is True


@pytest.mark.asyncio
async def test_page_starting_exactly_at_user_is_not_extended(
    repository: Repository,
) -> None:
    seeded = await _seed(repository, "s1", _TWO_TURNS)

    page, has_more = await repository.get_messages_page("s1", limit=4)

    assert [m.content for m in page] == ["u2", "a3", "t2", "a4"]
    assert [m.id for m in page] == [m.id for m in seeded[4:]]
    assert has_more is True


@pytest.mark.asyncio
async def test_before_paging_reassembles_full_history_without_gaps_or_dups(
    repository: Repository,
) -> None:
    seeded = await _seed(repository, "s1", _TWO_TURNS)

    pages: list[list[Message]] = []
    before_id: str | None = None
    for _ in range(10):
        page, has_more = await repository.get_messages_page(
            "s1", before_id=before_id, limit=3
        )
        pages.append(page)
        if not has_more:
            break
        before_id = page[0].id
    else:
        raise AssertionError("paging did not terminate")

    assert len(pages) == 2
    reassembled = [m.id for page in reversed(pages) for m in page]
    assert reassembled == [m.id for m in seeded]
    assert len(set(reassembled)) == len(reassembled)


@pytest.mark.asyncio
async def test_first_page_has_no_more_and_before_first_record_is_empty(
    repository: Repository,
) -> None:
    seeded = await _seed(repository, "s1", _TWO_TURNS)

    page, has_more = await repository.get_messages_page("s1", limit=100)
    assert [m.id for m in page] == [m.id for m in seeded]
    assert has_more is False

    page, has_more = await repository.get_messages_page(
        "s1", before_id=seeded[0].id, limit=5
    )
    assert page == []
    assert has_more is False


@pytest.mark.asyncio
async def test_identical_time_created_tie_break_by_insertion_order(
    repository: Repository,
) -> None:
    seeded = await _seed(
        repository,
        "s1",
        [
            ("user", "u1", 100),
            ("assistant", "a1", 100),
            ("user", "u2", 100),
            ("assistant", "a2", 100),
        ],
    )

    page, has_more = await repository.get_messages_page("s1", limit=2)
    assert [m.content for m in page] == ["u2", "a2"]
    assert has_more is True

    # The cursor resolves by insertion order too: older than u2 are u1, a1.
    page, has_more = await repository.get_messages_page(
        "s1", before_id=seeded[2].id, limit=10
    )
    assert [m.content for m in page] == ["u1", "a1"]
    assert has_more is False

    page, has_more = await repository.get_messages_page("s1", limit=3)
    assert [m.content for m in page] == ["u1", "a1", "u2", "a2"]
    assert has_more is False


@pytest.mark.asyncio
async def test_session_starting_with_assistant_rows_pages_from_beginning(
    repository: Repository,
) -> None:
    seeded = await _seed(
        repository,
        "s1",
        [
            ("assistant", "a0", 10),
            ("assistant", "a1", 20),
            ("user", "u1", 30),
            ("assistant", "a2", 40),
        ],
    )

    page, has_more = await repository.get_messages_page("s1", limit=2)
    assert [m.content for m in page] == ["u1", "a2"]
    assert has_more is True

    # The limit-th row's turn has no user record: the page starts at the
    # very first record of the session and reports no older page.
    page, has_more = await repository.get_messages_page("s1", limit=3)
    assert [m.id for m in page] == [m.id for m in seeded]
    assert page[0].role == "assistant"
    assert has_more is False


@pytest.mark.asyncio
async def test_unknown_or_filtered_out_before_id_raises(
    repository: Repository,
) -> None:
    seeded = await _seed(repository, "s1", _TWO_TURNS)
    other = await _seed(repository, "s2", [("user", "elsewhere", 10)])

    with pytest.raises(ValueError, match="not found"):
        await repository.get_messages_page("s1", before_id="missing", limit=2)
    with pytest.raises(ValueError, match="not found"):
        await repository.get_messages_page("s1", before_id=other[0].id, limit=2)

    # The cursor resolves inside the filtered view: a compacted row is
    # unknown to the default view, known to the visible-history view.
    await repository.mark_messages_compacted_by_ids("s1", [seeded[0].id])
    with pytest.raises(ValueError, match="not found"):
        await repository.get_messages_page("s1", before_id=seeded[0].id, limit=2)
    page, has_more = await repository.get_messages_page(
        "s1",
        before_id=seeded[0].id,
        limit=2,
        msg_filter=MessageFilter(include_compacted=True, only_non_summary=True),
    )
    assert page == []
    assert has_more is False


@pytest.mark.asyncio
async def test_page_respects_the_filter_view(repository: Repository) -> None:
    seeded = await _seed(
        repository,
        "s1",
        [("user", "u1", 10), ("assistant", "a1", 20), ("user", "u2", 30)],
    )
    await _add_one(repository, "s1", "assistant", "summary row", 15, summary=True)
    await repository.mark_messages_compacted_by_ids("s1", [seeded[0].id])

    visible = MessageFilter(include_compacted=True, only_non_summary=True)
    page, has_more = await repository.get_messages_page(
        "s1", limit=10, msg_filter=visible
    )
    # Compacted rows stay in the visible view; summaries leave it.
    assert [m.content for m in page] == ["u1", "a1", "u2"]
    assert has_more is False

    page, has_more = await repository.get_messages_page("s1", limit=10)
    assert [m.content for m in page] == ["summary row", "a1", "u2"]
    assert has_more is False


@pytest.mark.asyncio
async def test_empty_session_and_nonpositive_limit(repository: Repository) -> None:
    await repository.save_session(Session(id="empty"))
    await _seed(repository, "s1", [("user", "u1", 10)])

    assert await repository.get_messages_page("empty", limit=5) == ([], False)
    assert await repository.get_messages_page("s1", limit=0) == ([], False)


# --- endpoint ----------------------------------------------------------------


def _client(
    seeds: dict[str, list[tuple[str, str, int]]],
) -> tuple[TestClient, dict[str, list[str]]]:
    repo = InMemoryRepository()

    async def _load() -> dict[str, list[str]]:
        await repo.connect()
        loaded: dict[str, list[str]] = {}
        for session_id, rows in seeds.items():
            loaded[session_id] = [m.id for m in await _seed(repo, session_id, rows)]
        return loaded

    ids = asyncio.run(_load())
    service = SessionService(settings=get_settings(), data_source=repo)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session_service] = lambda: service
    return TestClient(app), ids


def test_legacy_messages_without_params_is_full_history_with_null_cursor() -> None:
    client, ids = _client({"s1": _TWO_TURNS})

    response = client.get("/api/sessions/s1/messages")

    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == ids["s1"]
    assert body["cursor"] is None


def test_limit_page_is_ascending_with_previous_cursor() -> None:
    client, ids = _client({"s1": _TWO_TURNS})

    response = client.get("/api/sessions/s1/messages", params={"limit": 2})

    assert response.status_code == 200
    body = response.json()
    assert [item["content"] for item in body["items"]] == ["u2", "a3", "t2", "a4"]
    times = [item["time_created"] for item in body["items"]]
    assert times == sorted(times)
    assert body["cursor"] == {"previous": ids["s1"][4], "next": None}


def test_before_paging_via_api_and_final_page_previous_is_null() -> None:
    client, ids = _client({"s1": _TWO_TURNS})

    first = client.get("/api/sessions/s1/messages", params={"limit": 4})
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["cursor"] == {"previous": ids["s1"][4], "next": None}

    second = client.get(
        "/api/sessions/s1/messages",
        params={"limit": 4, "before": first_body["cursor"]["previous"]},
    )
    assert second.status_code == 200
    second_body = second.json()
    assert [item["id"] for item in second_body["items"]] == ids["s1"][:4]
    assert second_body["cursor"] == {"previous": None, "next": None}

    reassembled = [item["id"] for item in second_body["items"]] + [
        item["id"] for item in first_body["items"]
    ]
    assert reassembled == ids["s1"]


def test_before_without_limit_also_pages() -> None:
    client, ids = _client({"s1": _TWO_TURNS})

    response = client.get("/api/sessions/s1/messages", params={"before": ids["s1"][4]})

    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == ids["s1"][:4]
    assert body["cursor"] == {"previous": None, "next": None}


def test_unknown_before_is_a_400() -> None:
    client, ids = _client({"s1": _TWO_TURNS, "s2": [("user", "elsewhere", 10)]})

    missing = client.get(
        "/api/sessions/s1/messages", params={"limit": 2, "before": "missing"}
    )
    assert missing.status_code == 400
    assert "not found" in missing.json()["detail"]

    foreign = client.get(
        "/api/sessions/s1/messages",
        params={"limit": 2, "before": ids["s2"][0]},
    )
    assert foreign.status_code == 400


def test_limit_out_of_bounds_is_a_422() -> None:
    client, _ = _client({"s1": _TWO_TURNS})

    for bad in (0, -1, 201):
        response = client.get("/api/sessions/s1/messages", params={"limit": bad})
        assert response.status_code == 422, bad
