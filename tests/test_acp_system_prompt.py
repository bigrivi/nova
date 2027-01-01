"""ACP systemPrompt parsing and prompt application tests."""

from __future__ import annotations

import pytest
from acp import RequestError
from acp.schema import ClientCapabilities, SystemPrompt, TextContentBlock

from nova.acp.agent import NovaAcpAgent
from nova.acp.system_prompt import parse_system_prompt
from nova.prompt import builder as prompt_builder
from nova.prompt.session_cache import (
    get_session_prompt,
    prompt_key,
    remember_session_prompt,
    reset,
)
from nova.prompt.session_prompts import (
    clear_session_system_prompt,
    get_session_system_prompt,
    set_session_system_prompt,
)


def test_parse_system_prompt_append_and_override() -> None:
    append = SystemPrompt(
        mode="append",
        content=[TextContentBlock(text="line one"), TextContentBlock(text="line two")],
    )
    assert parse_system_prompt(append) == ("append", "line one\n\nline two")
    assert parse_system_prompt(None) is None
    assert parse_system_prompt(
        {"mode": "override", "content": [{"type": "text", "text": "hi"}]}
    ) == (
        "override",
        "hi",
    )


@pytest.mark.parametrize(
    "raw",
    [
        {"mode": "unknown", "content": [{"type": "text", "text": "hi"}]},
        {"mode": "append", "content": []},
        {"mode": "append", "content": [{"type": "image", "data": "x"}]},
        {"mode": "append", "content": [{"type": "text", "text": "   "}]},
    ],
)
def test_parse_system_prompt_rejects_invalid_input(raw: object) -> None:
    with pytest.raises(RequestError):
        parse_system_prompt(raw)


def test_prompt_builder_appends_and_overrides(monkeypatch) -> None:
    config = prompt_builder.PromptConfig(
        system_prompt_mode="override",
        system_prompt_text="ONLY THIS",
    )
    assert prompt_builder.PromptBuilder(config).build() == "ONLY THIS"

    appended = prompt_builder.PromptConfig(
        system_prompt_mode="append",
        system_prompt_text="APPENDED MARKER",
    )
    rendered = prompt_builder.PromptBuilder(appended).build()
    assert rendered.endswith("APPENDED MARKER")
    assert "Nova" in rendered


def test_session_prompt_registry_invalidates_prompt_cache() -> None:
    reset()
    clear_session_system_prompt("s1")
    key = prompt_key("s1", "main", "/tmp/ws")
    remember_session_prompt(key, "old prompt")
    assert get_session_prompt(key) == "old prompt"

    set_session_system_prompt("s1", "append", "extra")
    assert get_session_system_prompt("s1") == ("append", "extra")
    assert get_session_prompt(key) is None

    clear_session_system_prompt("s1")
    assert get_session_system_prompt("s1") is None


@pytest.mark.asyncio
async def test_initialize_advertises_system_prompt_override() -> None:
    agent = NovaAcpAgent()
    response = await agent.initialize(
        1,
        client_capabilities=ClientCapabilities(),
    )
    caps = response.agent_capabilities.session_capabilities
    assert caps is not None
    assert caps.system_prompt is not None
    assert caps.system_prompt.mode is not None
    assert caps.system_prompt.mode.override is not None
