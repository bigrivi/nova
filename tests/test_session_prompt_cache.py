"""The system prompt is built once per session and reused byte-for-byte.

Nova builds a fresh ``Agent`` per request, so the prompt used to be re-rendered
every turn. The rendered text is the cached prefix every provider matches
against: a memory write, a new sub-agent, or a re-read of the project files
rewrote it mid-conversation and re-billed everything behind it.

The freeze is the trade-off the CLI agents make too: what is learned mid-session
appears in the *next* session's prompt. These tests pin both halves of that --
one build per session, and the same bytes a fresh build would produce.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest
from novakit.llm.provider import Done, LLMProvider, TextDelta

from nova import Agent, AgentConfig
from nova.db import database as db_module
from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.prompt import session_cache
from nova.prompt.builder import PromptBuilder
from nova.session import manager as session_manager_module


class _Provider(LLMProvider):
    async def chat(self, messages, model="m", stream=False, tools=None, **kwargs):
        return Done(content="ok")

    async def chat_stream(self, messages, model="m", tools=None, **kwargs):
        await asyncio.sleep(0)
        yield TextDelta(content="ok")
        yield Done(content="ok", tool_calls=[])

    async def count_tokens(self, text: str, model: str | None = None) -> int:
        return len(text)

    def get_max_tokens(self, model: str) -> int:
        return 128000


@contextlib.asynccontextmanager
async def _catalog():
    database = SqliteRepository(DatabaseConfig(path=":memory:"))
    await database.connect()
    previous_db = db_module._db
    previous_manager = session_manager_module._manager
    db_module._db = database
    session_manager_module._manager = None
    try:
        yield database
    finally:
        await database.close()
        db_module._db = previous_db
        session_manager_module._manager = previous_manager


def _agent() -> Agent:
    return Agent.create(
        config=AgentConfig(model="test-model", provider="test-provider"),
        llm_provider=_Provider(),
    )


async def _prompt_for(agent: Agent, session_id: str) -> str:
    """One request: a fresh Agent resolving its session, then building messages."""
    session = await agent.session_service.resolve_session(session_id, "hello", None)
    agent.messaging.apply_active_workspace(session)
    messages = await agent.messaging.build_messages([])
    return messages[0].content or ""


@pytest.fixture(autouse=True)
def _fresh_cache():
    session_cache.reset()
    yield
    session_cache.reset()


@pytest.mark.asyncio
async def test_one_build_per_session() -> None:
    async with _catalog():
        first_agent, second_agent = _agent(), _agent()
        session_id = await _session_id(first_agent)

        first = await _prompt_for(first_agent, session_id)
        builds = 0
        original = PromptBuilder.refresh_indexes

        async def counting_refresh(self) -> None:
            nonlocal builds
            builds += 1
            await original(self)

        PromptBuilder.refresh_indexes = counting_refresh  # type: ignore[method-assign]
        try:
            second = await _prompt_for(second_agent, session_id)
        finally:
            PromptBuilder.refresh_indexes = original  # type: ignore[method-assign]

        assert second == first, "the second request must reuse the same text"
        assert builds == 0, "the second request must not re-render the prompt"


@pytest.mark.asyncio
async def test_a_new_session_builds_its_own_prompt() -> None:
    async with _catalog():
        first_agent, second_agent = _agent(), _agent()
        first_session = await _session_id(first_agent)
        second_session = await _session_id(second_agent, prompt="other")

        await _prompt_for(first_agent, first_session)
        await _prompt_for(second_agent, second_session)

        assert (
            session_cache.get_session_prompt(
                session_cache.prompt_key(
                    first_session,
                    first_agent.agent_key,
                    first_agent.state.workspace or "",
                    session_cache.identity_fingerprint(
                        first_agent._prompt_builder.config.identity_content
                    ),
                )
            )
            is not None
        )
        assert first_session != second_session


@pytest.mark.asyncio
async def test_the_cached_prompt_matches_a_fresh_build() -> None:
    """Caching must not change the text, only when it is produced."""
    async with _catalog():
        agent = _agent()
        session_id = await _session_id(agent)

        cached = await _prompt_for(agent, session_id)

        fresh_agent = _agent()
        await fresh_agent.session_service.resolve_session(session_id, "hello", None)
        fresh_agent.messaging.apply_active_workspace(
            fresh_agent.session.get_current_session()
        )
        await fresh_agent._prompt_builder.refresh_indexes()
        fresh = fresh_agent.messaging.build_system_prompt(
            fresh_agent.session.get_current_session()
        )

        assert cached == fresh


@pytest.mark.asyncio
async def test_a_workspace_change_is_a_new_key() -> None:
    async with _catalog():
        agent = _agent()
        session_id = await _session_id(agent)
        first = await _prompt_for(agent, session_id)

        other_agent = _agent()
        session = await other_agent.session_service.resolve_session(
            session_id, "hello", None
        )
        session.workspace_dir = "/tmp"
        other_agent.messaging.apply_active_workspace(session)
        second = await other_agent.messaging.build_messages([])

        assert first != (second[0].content or "")


@pytest.mark.asyncio
async def test_a_deleted_session_forgets_its_prompt() -> None:
    async with _catalog():
        agent = _agent()
        session_id = await _session_id(agent)
        await _prompt_for(agent, session_id)

        session_cache.forget_session(session_id)

        key = session_cache.prompt_key(
            session_id,
            agent.agent_key,
            agent.state.workspace or "",
            session_cache.identity_fingerprint(
                agent._prompt_builder.config.identity_content
            ),
        )
        assert session_cache.get_session_prompt(key) is None


async def _session_id(agent: Agent, prompt: str = "hello") -> str:
    session = await agent.session_service.resolve_session(None, prompt, None)
    assert session is not None and session.id
    return session.id


@pytest.mark.asyncio
async def test_a_restart_rebuilds_the_same_text() -> None:
    """The cache is an optimisation: losing it must not change what is sent.

    A process restart empties the cache, so the next request re-renders. As long
    as the inputs (identity, memory index, roster, workspace, date) are the same,
    the bytes are the same -- which is what keeps the provider's own prefix cache
    warm across our restart.
    """
    async with _catalog():
        agent = _agent()
        session_id = await _session_id(agent)
        before = await _prompt_for(agent, session_id)

        session_cache.reset()  # what a process restart does to this module

        restarted = _agent()
        after = await _prompt_for(restarted, session_id)

        assert after == before


def test_memory_agent_prompt_config_and_cache_key() -> None:
    """Memory persona comes from the spec; overlay files still apply."""
    from nova.agent.catalog import load_catalog
    from nova.app.runtime import _prompt_config
    from nova.settings import get_settings

    def _spec(body: str, fingerprint: str) -> dict[str, object]:
        return {
            "key": "mem-cache-bot",
            "name": "Mem Cache",
            "description": "",
            "posture": "read_only",
            "tools": None,
            "mode": "subagent",
            "identity_md": body,
            "model": "",
            "provider": "",
            "reasoning_effort": None,
            "hidden": False,
            "plugin": "demoplug",
            "fingerprint": fingerprint,
            "loaded_at_ms": 999,
        }

    first = load_catalog(memory_agents=[_spec("BODY ONE", "fp-1")])["mem-cache-bot"]
    settings = get_settings()
    overlay = settings.home / "agents" / "mem-cache-bot"
    overlay.mkdir(parents=True, exist_ok=True)
    (overlay / "SOUL.md").write_text("overlay soul", encoding="utf-8")

    config = _prompt_config(first, overlay, None)
    assert config.identity_content == "BODY ONE"
    assert config.soul_content == "overlay soul"

    changed = load_catalog(memory_agents=[_spec("BODY TWO", "fp-2")])["mem-cache-bot"]
    changed_config = _prompt_config(changed, overlay, None)
    first_key = session_cache.prompt_key(
        "s1",
        "mem-cache-bot",
        "",
        session_cache.identity_fingerprint(config.identity_content),
    )
    changed_key = session_cache.prompt_key(
        "s1",
        "mem-cache-bot",
        "",
        session_cache.identity_fingerprint(changed_config.identity_content),
    )
    assert first_key != changed_key


def test_plugin_pin_not_overridden_on_reload_with_same_fingerprint() -> None:
    """Same spec fingerprint never overrides; a change overrides once."""
    from nova.agent.catalog import load_catalog
    from nova.app.runtime import _plugin_pin_override
    from nova.plugins import manager as plugin_manager

    previous = plugin_manager.PluginManager._instance
    manager = plugin_manager.PluginManager()
    plugin_manager.PluginManager._instance = manager
    try:
        spec = {
            "key": "mem-pin-bot",
            "name": "Pin Bot",
            "description": "",
            "posture": "full",
            "tools": None,
            "mode": "subagent",
            "identity_md": "body",
            "model": "p/m",
            "provider": "p",
            "reasoning_effort": None,
            "hidden": False,
            "plugin": "demoplug",
            "fingerprint": "fp-same",
            "loaded_at_ms": 5000,
        }
        definition = load_catalog(memory_agents=[spec])["mem-pin-bot"]
        assert _plugin_pin_override(definition) is False
        reloaded = load_catalog(memory_agents=[{**spec, "loaded_at_ms": 9000}])[
            "mem-pin-bot"
        ]
        assert _plugin_pin_override(reloaded) is False
        changed = load_catalog(memory_agents=[{**spec, "fingerprint": "fp-new"}])[
            "mem-pin-bot"
        ]
        assert _plugin_pin_override(changed) is True
        assert _plugin_pin_override(changed) is False
    finally:
        plugin_manager.PluginManager._instance = previous


@pytest.mark.asyncio
async def test_identity_change_rebuilds_the_session_prompt() -> None:
    """Editing IDENTITY (its persona body) takes effect on the next turn."""
    async with _catalog():
        agent = _agent()
        session_id = await _session_id(agent)
        first = await _prompt_for(agent, session_id)

        changed = _agent()
        changed._prompt_builder.config.identity_content = "NEW IDENTITY BODY"
        second = await _prompt_for(changed, session_id)

        assert second != first
        assert "NEW IDENTITY BODY" in second
