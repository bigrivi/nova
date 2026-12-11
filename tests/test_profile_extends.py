"""Orchestration profile inheritance via ``extends``."""

from __future__ import annotations

from nova.app.runtime import profile_route
from nova.settings import _parse_orchestration_profiles


def test_single_level_inheritance():
    parsed = _parse_orchestration_profiles(
        {
            "active": "fast",
            "extends": {"fast": "base"},
            "profiles": {
                "base": {"*": "openai/gpt-4o", "fixer": "openai/gpt-4o"},
                "fast": {"fixer": "anthropic/claude"},
            },
        }
    )
    assert parsed.profiles["fast"] == {
        "*": "openai/gpt-4o",
        "fixer": "anthropic/claude",
    }
    assert parsed.profiles["base"] == {
        "*": "openai/gpt-4o",
        "fixer": "openai/gpt-4o",
    }
    assert parsed.extends == {"fast": "base"}


def test_multi_level_chain():
    parsed = _parse_orchestration_profiles(
        {
            "extends": {"a": "b", "b": "c"},
            "profiles": {
                "c": {"*": "p/m0", "plan": "p/m1"},
                "b": {"plan": "p/m2"},
                "a": {"fixer": "p/m3"},
            },
        }
    )
    assert parsed.profiles["a"] == {"*": "p/m0", "plan": "p/m2", "fixer": "p/m3"}
    assert parsed.profiles["b"] == {"*": "p/m0", "plan": "p/m2"}


def test_child_overrides_base():
    parsed = _parse_orchestration_profiles(
        {
            "extends": {"child": "base"},
            "profiles": {"base": {"plan": "a/m1"}, "child": {"plan": "b/m2"}},
        }
    )
    assert parsed.profiles["child"] == {"plan": "b/m2"}


def test_cycle_falls_back_to_own_routes():
    parsed = _parse_orchestration_profiles(
        {
            "extends": {"a": "b", "b": "a"},
            "profiles": {"a": {"plan": "x/m1"}, "b": {"fixer": "y/m2"}},
        }
    )
    assert parsed.profiles["a"] == {"plan": "x/m1"}
    assert parsed.profiles["b"] == {"fixer": "y/m2"}


def test_self_cycle_falls_back_to_own_routes():
    parsed = _parse_orchestration_profiles(
        {"extends": {"a": "a"}, "profiles": {"a": {"plan": "x/m1"}}}
    )
    assert parsed.profiles["a"] == {"plan": "x/m1"}


def test_missing_base_uses_own_routes():
    parsed = _parse_orchestration_profiles(
        {"extends": {"a": "ghost"}, "profiles": {"a": {"plan": "x/m1"}}}
    )
    assert parsed.profiles["a"] == {"plan": "x/m1"}


def test_extends_tolerates_bad_shapes():
    assert _parse_orchestration_profiles(
        {"extends": "x", "profiles": {"a": {"plan": "x/m1"}}}
    ).profiles == {"a": {"plan": "x/m1"}}
    assert _parse_orchestration_profiles(
        {"extends": {"a": 1, "b": None}, "profiles": {"a": {"plan": "x/m1"}}}
    ).profiles == {"a": {"plan": "x/m1"}}
    assert (
        _parse_orchestration_profiles(
            {"extends": ["a"], "profiles": {"a": {"plan": "x/m1"}}}
        ).extends
        == {}
    )


def test_profile_route_sees_inherited_routes():
    from types import SimpleNamespace

    parsed = _parse_orchestration_profiles(
        {
            "active": "fast",
            "extends": {"fast": "base"},
            "profiles": {
                "base": {"*": "openai/gpt-4o", "fixer": "openai/gpt-4o"},
                "fast": {"fixer": "anthropic/claude"},
            },
        }
    )
    settings = SimpleNamespace(orchestration_profiles=parsed)
    assert profile_route(settings, "fixer") == ("anthropic", "claude", None)
    assert profile_route(settings, "plan") == ("openai", "gpt-4o", None)
