"""ACP session/status, archive and unarchive lifecycle tests."""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from acp import RequestError
from acp.schema import ClientCapabilities

from nova.acp.agent import NovaAcpAgent
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.prompt.session_prompts import get_session_system_prompt
from nova.session.additional_dirs import get_session_additional_directories


class _Chat:
    def __init__(self) -> None:
        self.interrupted: list[str] = []

    async def chat_stream_ai_sdk(self, request: object, **kwargs: object):
        del request, kwargs
        if False:
            yield {}

    async def interrupt(self, session_id: str) -> bool:
        self.interrupted.append(session_id)
        return True


class _Connection:
    def __init__(self) -> None:
        self.updates: list[object] = []

    async def session_update(self, session_id: str, update: object) -> None:
        del session_id
        self.updates.append(update)


@pytest_asyncio.fixture
async def session_db(tmp_path: Path):
    await init_db(DatabaseConfig(path=str(tmp_path / "session-management.db")))
    try:
        yield tmp_path
    finally:
        await close_db()


@pytest.mark.asyncio
async def test_initialize_advertises_status_and_archive() -> None:
    agent = NovaAcpAgent()
    response = await agent.initialize(1, client_capabilities=ClientCapabilities())
    caps = response.agent_capabilities.session_capabilities
    assert caps is not None
    assert caps.list is not None
    assert caps.status is not None
    assert caps.archive is not None


@pytest.mark.asyncio
async def test_session_status_archive_unarchive_and_list_filters(
    session_db: Path,
) -> None:
    chat = _Chat()
    agent = NovaAcpAgent(chat_service=chat)
    conn = _Connection()
    agent.on_connect(conn)
    created = await agent.new_session(
        str(session_db),
        additional_directories=[str(session_db / "extra")],
        system_prompt={"mode": "append", "content": [{"type": "text", "text": "x"}]},
    )
    session_id = created.session_id

    assert (await agent.session_status(session_id)).status == "open"
    listed = await agent.list_sessions(cwd=str(session_db))
    assert [item.session_id for item in listed.sessions] == [session_id]
    assert listed.sessions[0].archived is False

    # Archiving an active session closes runtime state first.
    await agent.archive_session(session_id)
    assert chat.interrupted == [session_id]
    assert session_id not in agent._sessions
    assert get_session_additional_directories(session_id) == ()
    assert get_session_system_prompt(session_id) is None
    assert (await agent.session_status(session_id)).status == "saved"

    assert (await agent.list_sessions(cwd=str(session_db))).sessions == []
    only = await agent.list_sessions(cwd=str(session_db), archived="only")
    assert [item.session_id for item in only.sessions] == [session_id]
    assert only.sessions[0].archived is True
    included = await agent.list_sessions(cwd=str(session_db), archived="include")
    assert [item.session_id for item in included.sessions] == [session_id]
    assert included.sessions[0].archived is True

    with pytest.raises(RequestError) as bad_filter:
        await agent.list_sessions(cwd=str(session_db), archived="future")
    assert bad_filter.value.code == -32602

    with pytest.raises(RequestError) as archived_load:
        await agent.load_session(str(session_db), session_id)
    assert archived_load.value.code == -32602

    await agent.unarchive_session(session_id)
    assert (await agent.session_status(session_id)).status == "saved"
    relisted = await agent.list_sessions(cwd=str(session_db))
    assert relisted.sessions[0].archived is False

    # Idempotent unarchive, then load reopens the same session.
    await agent.unarchive_session(session_id)
    await agent.load_session(str(session_db), session_id)
    assert (await agent.session_status(session_id)).status == "open"

    # Idempotent archive on a non-active session keeps it archived.
    await agent.archive_session(session_id)
    await agent.archive_session(session_id)
    assert (await agent.session_status(session_id)).status == "saved"
    await agent.delete_session(session_id)

    for call in (
        lambda: agent.session_status(session_id),
        lambda: agent.archive_session(session_id),
        lambda: agent.unarchive_session(session_id),
    ):
        with pytest.raises(RequestError) as missing:
            await call()
        assert missing.value.code == -32002
