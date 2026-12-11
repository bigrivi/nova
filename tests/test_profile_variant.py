"""Orchestration profile per-agent variant (``provider/model@effort``)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from nova.app.runtime import _resolve_effort, profile_route
from nova.settings import _parse_orchestration_profiles


def _settings_with(routes: dict, active: str = "p"):
    parsed = _parse_orchestration_profiles(
        {"active": active, "profiles": {active: routes}}
    )
    return SimpleNamespace(orchestration_profiles=parsed)


def test_variant_parsed():
    settings = _settings_with({"plan": "p/m@high"})
    assert profile_route(settings, "plan") == ("p", "m", "high")


def test_no_variant_gives_none_effort():
    settings = _settings_with({"plan": "p/m"})
    assert profile_route(settings, "plan") == ("p", "m", None)


def test_empty_variant_gives_none_effort():
    settings = _settings_with({"plan": "p/m@"})
    assert profile_route(settings, "plan") == ("p", "m", None)


def test_blank_variant_gives_none_effort():
    settings = _settings_with({"plan": "p/m@   "})
    assert profile_route(settings, "plan") == ("p", "m", None)


def _effort_settings():
    return SimpleNamespace(
        home=Path("/nonexistent"),
        providers={
            "gw": SimpleNamespace(
                type="openai-compatible",
                models={
                    "gpt-5.5": {
                        "reasoning_effort_levels": ["low", "medium", "high"]
                    }
                },
            )
        },
    )


def test_profile_effort_beats_record_default():
    """The profile variant feeds ``agent_effort`` and wins over the record."""
    settings = _effort_settings()
    profile_effort = "high"
    record_effort = "low"
    agent_effort = profile_effort or record_effort
    assert (
        _resolve_effort(
            settings=settings,
            provider="gw",
            model="gpt-5.5",
            requested=None,
            session_effort=None,
            agent_effort=agent_effort,
        )
        == "high"
    )


def test_unsupported_profile_effort_falls_back():
    settings = _effort_settings()
    assert (
        _resolve_effort(
            settings=settings,
            provider="gw",
            model="gpt-5.5",
            requested=None,
            session_effort=None,
            agent_effort="xhigh",
        )
        is None
    )
