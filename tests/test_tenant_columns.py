from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from novakit.session.models import Session

from nova.db.config import DatabaseConfig
from nova.db.in_memory.repository import InMemoryRepository
from nova.db.sqlite.repository import SqliteRepository
from nova.identity import Identity, reset_identity, use_identity
from nova.memory.models import MemoryRecord
from nova.project.models import Project


@pytest.fixture(autouse=True)
def _reset_identity_after_test():
    token = use_identity(None)
    yield
    reset_identity(token)


def _memory(memory_id: str) -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        key="rule",
        scope="user",
        memory_type="fact",
        content="content",
        summary="summary",
    )


@pytest.mark.asyncio
async def test_sqlite_rows_carry_default_identity(tmp_path: Path):
    repository = SqliteRepository(DatabaseConfig(path=str(tmp_path / "tenant.db")))
    await repository.connect()
    try:
        await repository.save_session(Session(id="session-1"))
        await repository.save_memory(_memory("memory-1"))
        await repository.save_project(
            Project(id="project-1", name="demo", path="/tmp/demo")
        )

        session = await repository.get_session("session-1")
        memory = await repository.get_memory_by_key("rule", "user")
        project = await repository.get_project("project-1")

        assert session is not None
        assert session["tenant_id"] == "default"
        assert session["user_id"] == "local"
        assert memory is not None
        assert memory["tenant_id"] == "default"
        assert memory["user_id"] == "local"
        assert project is not None
        assert project["tenant_id"] == "default"
        assert project["user_id"] == "local"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_rows_carry_current_identity(tmp_path: Path):
    repository = SqliteRepository(DatabaseConfig(path=str(tmp_path / "tenant.db")))
    await repository.connect()
    try:
        token = use_identity(Identity(tenant_id="acme", user_id="alice"))
        try:
            await repository.save_session(Session(id="session-1"))
            await repository.save_memory(_memory("memory-1"))
            await repository.save_project(
                Project(id="project-1", name="demo", path="/tmp/demo")
            )
        finally:
            reset_identity(token)

        session = await repository.get_session("session-1")
        memory = await repository.get_memory_by_key("rule", "user")
        project = await repository.get_project("project-1")

        assert session is not None
        assert session["tenant_id"] == "acme"
        assert session["user_id"] == "alice"
        assert memory is not None
        assert memory["tenant_id"] == "acme"
        assert memory["user_id"] == "alice"
        assert project is not None
        assert project["tenant_id"] == "acme"
        assert project["user_id"] == "alice"

        token = use_identity(Identity(tenant_id="other", user_id="bob"))
        try:
            await repository.save_session(Session(id="session-1"))
        finally:
            reset_identity(token)

        resaved = await repository.get_session("session-1")
        assert resaved is not None
        assert resaved["tenant_id"] == "acme"
        assert resaved["user_id"] == "alice"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_migrates_legacy_sessions_table(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            agent_key TEXT NOT NULL DEFAULT 'main',
            title TEXT,
            parent_id TEXT,
            summary_goal TEXT,
            summary_accomplished TEXT,
            summary_remaining TEXT,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            compacted_at INTEGER,
            message_count INTEGER DEFAULT 0,
            turn_count INTEGER DEFAULT 0,
            metadata TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO sessions (id, agent_key, created_at, updated_at) "
        "VALUES ('old', 'main', 1, 1)"
    )
    conn.commit()
    conn.close()

    repository = SqliteRepository(DatabaseConfig(path=str(db_path)))
    await repository.connect()
    try:
        cursor = await repository._conn.execute("PRAGMA table_info(sessions)")
        columns = {row[1] for row in await cursor.fetchall()}
        assert "tenant_id" in columns
        assert "user_id" in columns

        migrated = await repository.get_session("old")
        assert migrated is not None
        assert migrated["tenant_id"] == "default"
        assert migrated["user_id"] == "local"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_in_memory_rows_carry_identity_keys():
    repository = InMemoryRepository()
    await repository.connect()
    try:
        await repository.save_session(Session(id="session-1"))
        await repository.save_memory(_memory("memory-1"))
        await repository.save_project(
            Project(id="project-1", name="demo", path="/tmp/demo")
        )

        session = await repository.get_session("session-1")
        memory = await repository.get_memory_by_key("rule", "user")
        project = await repository.get_project("project-1")

        assert session is not None
        assert session["tenant_id"] == "default"
        assert session["user_id"] == "local"
        assert memory is not None
        assert memory["tenant_id"] == "default"
        assert memory["user_id"] == "local"
        assert project is not None
        assert project["tenant_id"] == "default"
        assert project["user_id"] == "local"

        token = use_identity(Identity(tenant_id="acme", user_id="alice"))
        try:
            await repository.save_session(Session(id="session-acme"))
            await repository.save_memory(_memory("memory-acme"))
            await repository.save_project(Project(id="project-acme", name="acme"))
            await repository.save_session(Session(id="session-1"))
        finally:
            reset_identity(token)

        acme_session = await repository.get_session("session-acme")
        assert acme_session is not None
        assert acme_session["tenant_id"] == "acme"
        assert acme_session["user_id"] == "alice"

        acme_memory = repository._memories["memory-acme"]
        assert acme_memory["tenant_id"] == "acme"
        assert acme_memory["user_id"] == "alice"

        acme_project = await repository.get_project("project-acme")
        assert acme_project is not None
        assert acme_project["tenant_id"] == "acme"
        assert acme_project["user_id"] == "alice"

        resaved = await repository.get_session("session-1")
        assert resaved is not None
        assert resaved["tenant_id"] == "default"
        assert resaved["user_id"] == "local"
    finally:
        await repository.close()
