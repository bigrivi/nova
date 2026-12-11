"""nova profiles CLI: list / use orchestration profiles."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from nova.cli import profiles as profiles_cli
from nova.settings import get_settings


def _write_config(home: Path, payload: dict[str, Any]) -> None:
    (home / "config.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def _profiles_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "profiles-home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    yield home
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_list_empty_reports_none(_profiles_env: Path) -> None:
    _write_config(_profiles_env, {"providers": {}})
    out = io.StringIO()
    code = await profiles_cli.list_profiles(get_settings(), False, out=out)
    assert code == 0
    text = out.getvalue()
    assert "(none)" in text or "no profiles" in text


@pytest.mark.asyncio
async def test_list_json_shape(_profiles_env: Path) -> None:
    _write_config(_profiles_env, {"providers": {}})
    out = io.StringIO()
    code = await profiles_cli.list_profiles(get_settings(), True, out=out)
    assert code == 0
    payload = json.loads(out.getvalue())
    assert payload == {"active": "", "profiles": {}}


@pytest.mark.asyncio
async def test_list_shows_active_and_routes(_profiles_env: Path) -> None:
    _write_config(
        _profiles_env,
        {
            "providers": {},
            "orchestration_profiles": {
                "active": "fast",
                "profiles": {
                    "fast": {"main": "openai/gpt-4o", "plan": "ollama/llama3"},
                    "deep": {"main": "anthropic/claude-sonnet-4-5"},
                },
            },
        },
    )
    out = io.StringIO()
    code = await profiles_cli.list_profiles(get_settings(), False, out=out)
    assert code == 0
    text = out.getvalue()
    assert "fast" in text
    assert "deep" in text
    assert "openai/gpt-4o" in text
    out_json = io.StringIO()
    assert await profiles_cli.list_profiles(get_settings(), True, out=out_json) == 0
    payload = json.loads(out_json.getvalue())
    assert payload["active"] == "fast"
    assert payload["profiles"]["fast"]["main"] == "openai/gpt-4o"


@pytest.mark.asyncio
async def test_use_switches_active_and_keeps_other_keys(
    _profiles_env: Path,
) -> None:
    before = {
        "providers": {},
        "server": {"host": "127.0.0.1", "port": 51789},
        "sentinel": {"keep": True},
        "orchestration_profiles": {
            "active": "",
            "profiles": {
                "fast": {"main": "openai/gpt-4o"},
                "deep": {"main": "anthropic/claude-sonnet-4-5"},
            },
        },
    }
    _write_config(_profiles_env, before)
    out, err = io.StringIO(), io.StringIO()
    code = await profiles_cli.use_profile("deep", get_settings(), out=out, err=err)
    assert code == 0
    assert "active profile set to deep" in out.getvalue()
    after = json.loads((_profiles_env / "config.json").read_text(encoding="utf-8"))
    assert after["orchestration_profiles"]["active"] == "deep"
    assert (
        after["orchestration_profiles"]["profiles"]
        == before["orchestration_profiles"]["profiles"]
    )
    assert after["providers"] == {}
    assert after["server"] == {"host": "127.0.0.1", "port": 51789}
    assert after["sentinel"] == {"keep": True}


@pytest.mark.asyncio
async def test_use_unknown_leaves_config_alone(_profiles_env: Path) -> None:
    _write_config(
        _profiles_env,
        {
            "providers": {},
            "orchestration_profiles": {
                "active": "fast",
                "profiles": {"fast": {"main": "openai/gpt-4o"}},
            },
        },
    )
    raw_before = (_profiles_env / "config.json").read_text(encoding="utf-8")
    err = io.StringIO()
    code = await profiles_cli.use_profile(
        "nope", get_settings(), out=io.StringIO(), err=err
    )
    assert code != 0
    assert "unknown profile" in err.getvalue()
    assert (_profiles_env / "config.json").read_text(encoding="utf-8") == raw_before
