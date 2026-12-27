"""Learning loop storage behind ``LearningStore`` (sqlite and in-memory)."""

from __future__ import annotations

import pytest

from nova.db.config import DatabaseConfig
from nova.db.in_memory.repository import InMemoryRepository
from nova.db.repository import NovaRepository
from nova.db.sqlite.repository import SqliteRepository
from nova.learning.loop import LearningLoop, get_learning_loop
from nova.learning.session_search import SessionSearch
from nova.learning.user_model import UserModel
from nova.settings import LearningSettings


@pytest.fixture(autouse=True)
def _clear_loops():
    import nova.learning.loop as loop_module

    loop_module._loops.clear()
    yield
    loop_module._loops.clear()


@pytest.mark.asyncio
async def test_sqlite_learning_store_profile_and_session_text(tmp_path):
    repository = SqliteRepository(DatabaseConfig(path=str(tmp_path / "learning.db")))
    await repository.connect()
    try:
        assert await repository.get_user_profile("u1") is None
        await repository.save_user_profile("u1", '{"v": 1}', "2026-01-01T00:00:00")
        await repository.save_user_profile("u1", '{"v": 2}', "2026-01-02T00:00:00")
        assert await repository.get_user_profile("u1") == '{"v": 2}'

        await repository.index_session_text("s1", "the CSV sales report")
        await repository.index_session_text("s2", "unrelated content here")
        hits = await repository.search_session_text("CSV")
        assert [hit["session_id"] for hit in hits] == ["s1"]
        assert "CSV" in hits[0]["snippet"]
        assert isinstance(hits[0]["rank"], float)
        limited = await repository.search_session_text("CSV", limit=1)
        assert len(limited) == 1
        assert await repository.search_session_text("   ") == []
        assert await repository.search_session_text('"') == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_in_memory_learning_store_profile_and_session_text():
    repository = InMemoryRepository()
    await repository.connect()
    try:
        assert await repository.get_user_profile("u1") is None
        await repository.save_user_profile("u1", '{"v": 1}', "2026-01-01T00:00:00")
        await repository.save_user_profile("u1", '{"v": 2}', "2026-01-02T00:00:00")
        assert await repository.get_user_profile("u1") == '{"v": 2}'

        await repository.index_session_text("s1", "the CSV sales report")
        await repository.index_session_text("s2", "unrelated content here")
        hits = await repository.search_session_text("csv")
        assert [hit["session_id"] for hit in hits] == ["s1"]
        assert "CSV" in hits[0]["snippet"]
        assert isinstance(hits[0]["rank"], float)
        assert await repository.search_session_text("missing") == []
        assert await repository.search_session_text("   ") == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_implementations_satisfy_nova_repository_protocol(tmp_path):
    sqlite_repository = SqliteRepository(
        DatabaseConfig(path=str(tmp_path / "protocol.db"))
    )
    await sqlite_repository.connect()
    try:
        assert isinstance(sqlite_repository, NovaRepository)
        assert isinstance(InMemoryRepository(), NovaRepository)
    finally:
        await sqlite_repository.close()


@pytest.mark.asyncio
async def test_user_model_and_session_search_use_data_source(tmp_path):
    repository = InMemoryRepository()
    await repository.connect()
    no_file = tmp_path / "must-not-exist.db"
    user_model = UserModel(str(no_file), data_source=repository)
    session_search = SessionSearch(str(no_file), data_source=repository)
    await user_model.connect()
    await session_search.connect()
    try:
        await user_model.record_preference("u1", "prefers terse answers")
        profile = await user_model.load("u1")
        assert [p.text for p in profile.preferences] == ["prefers terse answers"]
        assert await repository.get_user_profile("u1") is not None

        await session_search.index_turn(
            "s1", [{"role": "user", "content": "CSV sales report"}]
        )
        await session_search.index_turn("s2", [{"role": "user", "content": ""}])
        hits = await session_search.search("CSV")
        assert [hit.session_id for hit in hits] == ["s1"]
        assert isinstance(hits[0].rank, float)
        assert await session_search.search("  ") == []
    finally:
        await user_model.close()
        await session_search.close()
        await repository.close()
    assert not no_file.exists()


@pytest.mark.asyncio
async def test_session_search_swallows_data_source_errors():
    class _BrokenStore:
        async def get_user_profile(self, user_id: str) -> str | None:
            return None

        async def save_user_profile(
            self, user_id: str, profile_json: str, updated_at: str
        ) -> None:
            return None

        async def index_session_text(self, session_id: str, content: str) -> None:
            return None

        async def search_session_text(self, query: str, limit: int = 5):
            raise RuntimeError("boom")

    session_search = SessionSearch(data_source=_BrokenStore())  # type: ignore[arg-type]
    assert await session_search.search("CSV") == []


@pytest.mark.asyncio
async def test_db_path_constructors_still_work(tmp_path):
    user_model = UserModel(str(tmp_path / "profiles.db"))
    await user_model.record_preference("u1", "prefers terse answers")
    profile = await user_model.load("u1")
    assert [p.text for p in profile.preferences] == ["prefers terse answers"]
    await user_model.close()

    session_search = SessionSearch(str(tmp_path / "search.db"))
    await session_search.index_turn(
        "s1", [{"role": "user", "content": "CSV sales report"}]
    )
    hits = await session_search.search("CSV")
    assert [hit.session_id for hit in hits] == ["s1"]
    await session_search.close()


@pytest.mark.asyncio
async def test_learning_loop_uses_data_source(tmp_path):
    repository = InMemoryRepository()
    await repository.connect()
    no_file = tmp_path / "must-not-exist.db"
    loop = LearningLoop(
        LearningSettings(enabled=True),
        tmp_path / "skills",
        str(no_file),
        data_source=repository,
    )
    await loop.start()
    try:
        await loop._user_model.record_preference("u1", "prefers terse answers")
        assert await repository.get_user_profile("u1") is not None
        await loop._session_search.index_turn(
            "s1", [{"role": "user", "content": "CSV sales report"}]
        )
        result = await loop.search_sessions("CSV")
        assert "s1" in result
    finally:
        await loop.stop()
        await repository.close()
    assert not no_file.exists()


@pytest.mark.asyncio
async def test_learning_loop_rebind_and_get_learning_loop(tmp_path):
    repository = InMemoryRepository()
    await repository.connect()
    settings = LearningSettings(enabled=True)
    loop = LearningLoop(settings, tmp_path / "skills", str(tmp_path / "x.db"))
    loop.bind_data_source(repository)
    await loop._user_model.record_preference("u1", "prefers terse answers")
    assert await repository.get_user_profile("u1") is not None

    first = get_learning_loop(
        "agent-a", settings, tmp_path / "skills", str(tmp_path / "y.db")
    )
    second = get_learning_loop(
        "agent-a",
        settings,
        tmp_path / "skills",
        str(tmp_path / "y.db"),
        data_source=repository,
    )
    assert first is second
    assert second._user_model.data_source is repository
    assert second._session_search.data_source is repository
    await second._user_model.record_preference("u2", "likes fast tests")
    assert await repository.get_user_profile("u2") is not None
    # A later call without a data source keeps the rebound store.
    third = get_learning_loop(
        "agent-a", settings, tmp_path / "skills", str(tmp_path / "y.db")
    )
    assert third is first
    assert third._user_model.data_source is repository
    await repository.close()
