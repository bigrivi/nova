"""ACP provider control surface and process-scoped routing tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from acp import RequestError
from acp.schema import ClientCapabilities

from nova.acp.agent import NovaAcpAgent
from nova.app import runtime
from nova.provider_overrides import (
    clear_provider_overrides,
    set_provider_override,
)
from nova.settings import Settings, get_settings


@pytest.fixture(autouse=True)
def _clean_provider_overrides():
    clear_provider_overrides()
    yield
    clear_provider_overrides()


def _write_settings(tmp_path: Path) -> Settings:
    home = tmp_path / ".nova"
    home.mkdir(parents=True, exist_ok=True)
    config = {
        "providers": {
            "primary": {
                "type": "openai-compatible",
                "name": "Primary",
                "options": {
                    "base_url": "https://api.example.test/v1",
                    "api_key": "secret",
                },
                "models": {"m1": {"name": "m1"}},
            },
            "secondary": {
                "type": "anthropic",
                "name": "Secondary",
                "options": {"base_url": "https://anthropic.example.test"},
                "models": {"c1": {"name": "c1"}},
            },
        }
    }
    (home / "config.json").write_text(json.dumps(config), encoding="utf-8")
    get_settings.cache_clear()
    runtime._llm_cache.clear()
    return Settings.load_config()


@pytest.mark.asyncio
async def test_initialize_advertises_auth_providers_and_quota(tmp_path: Path) -> None:
    settings = _write_settings(tmp_path)
    agent = NovaAcpAgent(settings=settings)
    response = await agent.initialize(1, client_capabilities=ClientCapabilities())
    caps = response.agent_capabilities
    assert caps is not None
    assert caps.auth is not None
    assert caps.auth.status is not None
    assert caps.auth.logout is not None
    assert caps.providers is not None
    assert caps.quota is not None
    assert (await agent.auth_status()).state == "not_required"
    assert (await agent.quota_status()).pools == []
    await agent.logout()
    assert (await agent.auth_status()).state == "not_required"
    with pytest.raises(RequestError) as invalid_auth:
        await agent.authenticate("not-advertised")
    assert invalid_auth.value.code == -32602


@pytest.mark.asyncio
async def test_provider_list_set_disable_and_validation(tmp_path: Path) -> None:
    settings = _write_settings(tmp_path)
    agent = NovaAcpAgent(settings=settings)

    listed = await agent.list_providers()
    by_id = {item.provider_id: item for item in listed.providers}
    assert set(by_id) == {"primary", "secondary"}
    assert by_id["primary"].current is not None
    assert by_id["primary"].current.api_type == "openai"
    assert by_id["primary"].current.base_url == "https://api.example.test/v1"
    assert by_id["secondary"].current is not None
    assert by_id["secondary"].current.api_type == "anthropic"
    assert by_id["primary"].required is False
    assert "anthropic" in by_id["primary"].supported

    await agent.set_provider(
        "primary",
        "openai-response",
        "http://127.0.0.1:9999/v1",
        {"X-Route": "test"},
    )
    listed = await agent.list_providers()
    primary = next(item for item in listed.providers if item.provider_id == "primary")
    assert primary.current is not None
    assert primary.current.api_type == "openai-response"
    assert primary.current.base_url == "http://127.0.0.1:9999/v1"
    dumped = json.dumps(primary.model_dump())
    assert "X-Route" not in dumped and "test" not in dumped

    await agent.disable_provider("primary")
    listed = await agent.list_providers()
    primary = next(item for item in listed.providers if item.provider_id == "primary")
    assert primary.current is None
    await agent.disable_provider("does-not-exist")

    await agent.set_provider("primary", "openai", "https://gateway.test/v1")
    listed = await agent.list_providers()
    primary = next(item for item in listed.providers if item.provider_id == "primary")
    assert primary.current is not None
    assert primary.current.api_type == "openai"

    for args in (
        ("missing", "openai", "https://gateway.test/v1", None),
        ("primary", "unsupported", "https://gateway.test/v1", None),
        ("primary", "openai", "ftp://gateway.test/v1", None),
        ("primary", "openai", "https://gateway.test/v1", {"Bad\nName": "v"}),
    ):
        with pytest.raises(RequestError) as invalid:
            await agent.set_provider(*args)
        assert invalid.value.code == -32602


@pytest.mark.asyncio
async def test_build_llm_applies_and_clears_provider_override(
    tmp_path: Path, monkeypatch
) -> None:
    _write_settings(tmp_path)
    created: list[tuple[str, dict[str, object]]] = []

    class FakeOpenAI:
        def __init__(self, **kwargs: object) -> None:
            created.append(("openai", dict(kwargs)))

    class FakeAnthropic:
        def __init__(self, **kwargs: object) -> None:
            created.append(("anthropic", dict(kwargs)))

    monkeypatch.setattr(runtime, "OpenAIProvider", FakeOpenAI)
    monkeypatch.setattr(runtime, "AnthropicProvider", FakeAnthropic)

    base = runtime.build_llm(provider="primary", model="m1")
    assert isinstance(base, FakeOpenAI)
    assert created[-1][0] == "openai"
    assert created[-1][1]["base_url"] == "https://api.example.test/v1"

    set_provider_override(
        "primary",
        "openai",
        "openai-compatible",
        "http://127.0.0.1:9000/v1",
        {"X-Route": "acp"},
    )
    runtime.build_llm(provider="primary", model="m1")
    assert created[-1][0] == "openai"
    assert created[-1][1]["base_url"] == "http://127.0.0.1:9000/v1"
    assert created[-1][1]["extra_headers"] == {"X-Route": "acp"}
    assert created[-1][1]["api_key"] == "secret"

    set_provider_override(
        "primary",
        "anthropic",
        "anthropic",
        "https://claude-gateway.test",
        {},
    )
    runtime.build_llm(provider="primary", model="m1")
    assert created[-1][0] == "anthropic"
    assert created[-1][1]["base_url"] == "https://claude-gateway.test"

    from nova.provider_overrides import disable_provider

    disable_provider("primary")
    with pytest.raises(ValueError, match="disabled"):
        runtime.build_llm(provider="primary", model="m1")
