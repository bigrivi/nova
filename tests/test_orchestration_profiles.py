"""Orchestration profiles: batch-switch agent models via config."""

from __future__ import annotations

import dataclasses
import json

import pytest

from nova.app.runtime import build_agent, profile_route, resolve_route
from nova.settings import (
    OrchestrationProfiles,
    Settings,
    _parse_orchestration_profiles,
    get_settings,
)


@pytest.fixture
def settings_factory(monkeypatch, tmp_path):
    """Settings with the given providers, each serving a model of its own."""

    def build(*keys: str) -> Settings:
        home = tmp_path / "home"
        home.mkdir(parents=True, exist_ok=True)
        payload = {
            "providers": {
                key: {
                    "type": "openai-compatible",
                    "name": key,
                    "options": {"base_url": "http://127.0.0.1:1/v1", "api_key": "k"},
                    "models": {f"{key}-model": {"name": f"{key}-model"}},
                }
                for key in keys
            }
        }
        (home / "config.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        monkeypatch.setenv("NOVA_HOME", str(home))
        return Settings.load_config()

    return build


def _with_profiles(settings: Settings, active: str, profiles: dict) -> Settings:
    return dataclasses.replace(
        settings,
        orchestration_profiles=OrchestrationProfiles(active=active, profiles=profiles),
    )


def test_parse_non_dict_gives_empty():
    assert _parse_orchestration_profiles(None) == OrchestrationProfiles()
    assert _parse_orchestration_profiles("x") == OrchestrationProfiles()
    assert _parse_orchestration_profiles([]) == OrchestrationProfiles()


def test_parse_normal_and_missing_fields():
    parsed = _parse_orchestration_profiles(
        {"active": "fast", "profiles": {"fast": {"plan": "a/ma"}}}
    )
    assert parsed.active == "fast"
    assert parsed.profiles == {"fast": {"plan": "a/ma"}}
    assert _parse_orchestration_profiles({}) == OrchestrationProfiles()
    assert _parse_orchestration_profiles({"active": "  fast  "}).active == "fast"


def test_parse_drops_non_str_routes():
    parsed = _parse_orchestration_profiles(
        {
            "active": "p",
            "profiles": {"p": {"plan": "a/m", "bad": 1, "worse": None}},
        }
    )
    assert parsed.profiles == {"p": {"plan": "a/m"}}


def test_profile_route_empty_active(settings_factory):
    settings = _with_profiles(
        settings_factory("first"), "", {"p": {"plan": "first/first-model"}}
    )
    assert profile_route(settings, "plan") == (None, None, None)


def test_profile_route_exact_and_wildcard(settings_factory):
    base = settings_factory("first")
    settings = _with_profiles(
        base,
        "p",
        {"p": {"plan": "first/plan-model", "*": "first/wild-model"}},
    )
    assert profile_route(settings, "plan") == ("first", "plan-model", None)
    assert profile_route(settings, "other") == ("first", "wild-model", None)


def test_profile_route_missing_slash(settings_factory):
    settings = _with_profiles(settings_factory("first"), "p", {"p": {"*": "noslash"}})
    assert profile_route(settings, "plan") == (None, None, None)


def test_profile_beats_record_but_loses_to_request(settings_factory):
    settings = _with_profiles(
        settings_factory("first", "second"),
        "p",
        {"p": {"*": "second/second-model"}},
    )
    # Profile wins over the record tier when the request is absent.
    provider, model = resolve_route(
        settings,
        (
            (None, None),
            ("second", "second-model"),  # profile
            ("first", "first-model"),  # record
        ),
    )
    assert (provider, model) == ("second", "second-model")

    # An explicit request still wins over the profile.
    provider, model = resolve_route(
        settings,
        (
            ("first", "first-model"),  # request
            ("second", "second-model"),  # profile
            ("first", "first-model"),  # record
        ),
    )
    assert (provider, model) == ("first", "first-model")


class _SessionSource:
    """A data source serving one canned session row."""

    def __init__(self, row: dict) -> None:
        self._row = row

    async def get_session(self, session_id: str) -> dict:
        return dict(self._row)


def _prepare_main_profile(settings_factory, *, with_profile: bool) -> None:
    settings_factory("first", "second", "third")
    settings = get_settings()
    object.__setattr__(
        settings,
        "orchestration_profiles",
        OrchestrationProfiles(
            active="p" if with_profile else "",
            profiles={"p": {"main": "second/second-model"}} if with_profile else {},
        ),
    )


@pytest.mark.asyncio
async def test_main_profile_beats_echoed_session_route(settings_factory):
    _prepare_main_profile(settings_factory, with_profile=True)
    agent = await build_agent(
        agent_key="main",
        provider="first",
        model="first-model",
        session_id="s1",
        data_source=_SessionSource({"provider": "first", "model": "first-model"}),
    )
    assert (agent.config.provider, agent.config.model) == (
        "second",
        "second-model",
    )


@pytest.mark.asyncio
async def test_main_explicit_request_beats_profile_and_session(
    settings_factory,
):
    _prepare_main_profile(settings_factory, with_profile=True)
    agent = await build_agent(
        agent_key="main",
        provider="third",
        model="third-model",
        session_id="s1",
        data_source=_SessionSource({"provider": "first", "model": "first-model"}),
    )
    assert (agent.config.provider, agent.config.model) == (
        "third",
        "third-model",
    )


@pytest.mark.asyncio
async def test_main_echoed_session_wins_without_profile(settings_factory):
    _prepare_main_profile(settings_factory, with_profile=False)
    agent = await build_agent(
        agent_key="main",
        provider="first",
        model="first-model",
        session_id="s1",
        data_source=_SessionSource({"provider": "first", "model": "first-model"}),
    )
    assert (agent.config.provider, agent.config.model) == (
        "first",
        "first-model",
    )


@pytest.mark.asyncio
async def test_main_empty_request_lets_profile_beat_session(settings_factory):
    _prepare_main_profile(settings_factory, with_profile=True)
    agent = await build_agent(
        agent_key="main",
        provider=None,
        model=None,
        session_id="s1",
        data_source=_SessionSource({"provider": "first", "model": "first-model"}),
    )
    assert (agent.config.provider, agent.config.model) == (
        "second",
        "second-model",
    )


@pytest.mark.asyncio
async def test_sub_agent_profile_precedence_unchanged(settings_factory):
    _prepare_main_profile(settings_factory, with_profile=True)
    agent = await build_agent(
        agent_key="main",
        is_sub_agent=True,
        provider="third",
        model="third-model",
    )
    assert (agent.config.provider, agent.config.model) == (
        "second",
        "second-model",
    )


@pytest.mark.asyncio
async def test_sub_agent_effort_inherits_parent_unless_defined(
    settings_factory,
):
    from nova.agent.catalog import invalidate_catalog, write_agent_definition

    _prepare_main_profile(settings_factory, with_profile=False)
    settings = get_settings()
    settings.providers["first"].models["first-model"]["reasoning_effort_levels"] = [
        "low",
        "high",
    ]
    write_agent_definition(
        "effort-bot",
        name="Effort Bot",
        mode="subagent",
        provider="first",
        model="first-model",
        reasoning_effort="low",
        body="Help.",
    )
    invalidate_catalog()

    inherited = await build_agent(
        agent_key="main",
        is_sub_agent=True,
        provider="first",
        model="first-model",
        reasoning_effort="high",
    )
    defined = await build_agent(
        agent_key="effort-bot",
        is_sub_agent=True,
        provider="first",
        model="first-model",
        reasoning_effort="high",
    )

    assert inherited.config.reasoning_effort == "high"
    assert defined.config.reasoning_effort == "low"


@pytest.mark.asyncio
async def test_main_definition_edit_beats_older_session_route(settings_factory):
    from nova.agent.catalog import (
        get_agent_definition,
        invalidate_catalog,
        write_agent_definition,
    )

    _prepare_main_profile(settings_factory, with_profile=False)
    write_agent_definition(
        "edited-agent",
        name="Edited Agent",
        mode="primary",
        provider="second",
        model="second-model",
        body="Edited identity.",
    )
    invalidate_catalog()
    definition = get_agent_definition("edited-agent")
    assert definition is not None

    agent = await build_agent(
        agent_key="edited-agent",
        provider="first",
        model="first-model",
        session_id="s1",
        data_source=_SessionSource(
            {
                "provider": "first",
                "model": "first-model",
                "updated_at": definition.updated_at - 1000,
            }
        ),
    )
    assert (agent.config.provider, agent.config.model) == (
        "second",
        "second-model",
    )


@pytest.mark.asyncio
async def test_main_session_route_still_wins_when_definition_is_older(
    settings_factory,
):
    from nova.agent.catalog import (
        get_agent_definition,
        invalidate_catalog,
        write_agent_definition,
    )

    _prepare_main_profile(settings_factory, with_profile=False)
    write_agent_definition(
        "older-agent",
        name="Older Agent",
        mode="primary",
        provider="second",
        model="second-model",
        body="Older identity.",
    )
    invalidate_catalog()
    definition = get_agent_definition("older-agent")
    assert definition is not None

    agent = await build_agent(
        agent_key="older-agent",
        provider="first",
        model="first-model",
        session_id="s1",
        data_source=_SessionSource(
            {
                "provider": "first",
                "model": "first-model",
                "updated_at": definition.updated_at + 5_000,
            }
        ),
    )
    assert (agent.config.provider, agent.config.model) == (
        "first",
        "first-model",
    )
