"""Orchestration profiles: batch-switch agent models via config."""

from __future__ import annotations

import dataclasses
import json

import pytest

from nova.app.runtime import profile_route, resolve_route
from nova.settings import (
    OrchestrationProfiles,
    Settings,
    _parse_orchestration_profiles,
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


def _with_profiles(
    settings: Settings, active: str, profiles: dict
) -> Settings:
    return dataclasses.replace(
        settings,
        orchestration_profiles=OrchestrationProfiles(
            active=active, profiles=profiles
        ),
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
    settings = _with_profiles(
        settings_factory("first"), "p", {"p": {"*": "noslash"}}
    )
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
