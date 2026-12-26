"""INSERT OR REPLACE used to DELETE rows and fire ON DELETE CASCADE.

Re-saving a session wiped its messages. The save is now an upsert; this test
locks that in.
"""

from __future__ import annotations

import pytest
from novakit.session.models import NewMessage

from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.session.manager import SessionContext


async def _db() -> SqliteRepository:
    database = SqliteRepository(DatabaseConfig(path=":memory:"))
    await database.connect()
    return database


@pytest.mark.asyncio
async def test_resaving_session_keeps_messages() -> None:
    database = await _db()
    try:
        session = SessionContext.create(agent_key="main")
        await database.save_session(session)
        await database.add_message(
            NewMessage(session_id=session.id, role="user", content="hi")
        )
        await database.add_message(
            NewMessage(session_id=session.id, role="assistant", content="hello")
        )

        # Re-saving the session (e.g. title update) must not wipe messages.
        session.title = "renamed"
        await database.save_session(session)

        messages = await database.get_messages(session.id)
        assert [m.content for m in messages] == ["hi", "hello"]
    finally:
        await database.close()
