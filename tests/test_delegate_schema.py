"""The delegation tool's target is a free string, validated against the catalog."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from novakit.tools.registry import ToolRegistry

from nova.agent.toolset import ToolsetBuilder
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager
from nova.tools.delegate import delegate_to_agent


def _builder(
    registry: ToolRegistry, agent_key: str | None, tmp_path: Path
) -> ToolsetBuilder:
    return ToolsetBuilder(
        registry=registry,
        skill_service=SkillService(skills_dir=tmp_path / "skills"),
        approval=get_approval_manager(),
        is_sub_agent=False,
        agent_key=agent_key,
    )


def _target_schema(registry: ToolRegistry) -> dict:
    tool = registry.get("delegate_to_agent")
    assert tool is not None
    return tool.params_schema["properties"]["target"]


@pytest.mark.asyncio
async def test_target_is_a_free_string_without_an_enum(tmp_path) -> None:
    registry = ToolRegistry()
    await _builder(registry, "main", tmp_path)._register_delegation()

    schema = _target_schema(registry)
    assert schema["type"] == "string"
    assert "enum" not in schema


@pytest.mark.asyncio
async def test_description_property_is_optional(tmp_path) -> None:
    registry = ToolRegistry()
    await _builder(registry, "main", tmp_path)._register_delegation()

    tool = registry.get("delegate_to_agent")
    assert tool is not None
    schema = tool.params_schema
    assert schema["properties"]["description"]["type"] == "string"
    assert "description" not in schema["required"]


@pytest.mark.asyncio
async def test_child_session_id_replaces_injected_session_id(tmp_path) -> None:
    # novakit injects any parameter named `session_id` with the parent
    # session, so the model-facing resume parameter must use another name.
    registry = ToolRegistry()
    await _builder(registry, "main", tmp_path)._register_delegation()

    tool = registry.get("delegate_to_agent")
    assert tool is not None
    properties = tool.params_schema["properties"]
    assert properties["child_session_id"]["type"] == "string"
    assert "child_session_id" not in tool.params_schema["required"]
    assert "session_id" not in properties

    parameters = inspect.signature(delegate_to_agent).parameters
    assert "child_session_id" in parameters
    assert "session_id" not in parameters
