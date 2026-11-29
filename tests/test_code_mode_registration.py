"""Code Mode registration: availability, posture, policy, cache identity."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import pytest
from novakit.tools.registry import ToolRegistry

import nova.code_mode as code_mode_pkg
from nova.agent.posture import READ_ONLY_TOOLS
from nova.agent.toolset import ToolsetBuilder
from nova.app.runtime import registry_cache_key
from nova.code_mode.service import CodeModeService
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager
from nova.tools.tool_policy import ToolPolicy


async def _build(
    *,
    is_sub_agent: bool = False,
    allowed_tools: frozenset[str] | None = None,
    tool_policy: ToolPolicy | None = None,
    code_mode_enabled: bool = False,
) -> ToolRegistry:
    registry = ToolRegistry()
    with tempfile.TemporaryDirectory() as tmp:
        builder = ToolsetBuilder(
            registry=registry,
            skill_service=SkillService(skills_dir=Path(tmp) / "skills"),
            approval=get_approval_manager(),
            is_sub_agent=is_sub_agent,
            allowed_tools=allowed_tools,
            tool_policy=tool_policy,
            code_mode_enabled=code_mode_enabled,
        )
        await builder.build()
    return registry


def _enable_code_mode(monkeypatch: Any, enabled: bool) -> None:
    monkeypatch.setattr(code_mode_pkg, "is_available", lambda: enabled)


class TestIsAvailable:
    def test_true_when_runtime_installed(self) -> None:
        pytest.importorskip("quickjs_rs")
        assert code_mode_pkg.is_available() is True

    def test_false_when_runtime_missing(self, monkeypatch: Any) -> None:
        import importlib.util

        real_find_spec = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name: None if name == "quickjs_rs" else real_find_spec(name),
        )
        assert code_mode_pkg.is_available() is False


class TestRegistration:
    @pytest.mark.asyncio
    async def test_unavailable_registers_nothing(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, False)
        registry = await _build()
        assert registry.get("code_mode") is None

    @pytest.mark.asyncio
    async def test_full_primary_registers(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, True)
        registry = await _build(code_mode_enabled=True)
        tool = registry.get("code_mode")
        assert tool is not None
        schema = tool.params_schema
        assert schema["required"] == ["code"]
        assert schema["properties"]["code"] == {"type": "string"}
        assert schema["properties"]["description"] == {"type": "string"}
        timeout = schema["properties"]["timeout_seconds"]
        assert timeout["type"] == "integer"
        assert timeout["minimum"] == 1
        assert timeout["maximum"] == 120
        assert timeout["default"] == 30

    @pytest.mark.asyncio
    async def test_default_disabled_skips_when_available(
        self, monkeypatch: Any
    ) -> None:
        _enable_code_mode(monkeypatch, True)
        registry = await _build()
        assert registry.get("code_mode") is None

    @pytest.mark.asyncio
    async def test_enabled_and_available_registers(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, True)
        registry = await _build(code_mode_enabled=True)
        assert registry.get("code_mode") is not None

    @pytest.mark.asyncio
    async def test_enabled_but_unavailable_skips(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, False)
        registry = await _build(code_mode_enabled=True)
        assert registry.get("code_mode") is None

    @pytest.mark.asyncio
    async def test_read_only_posture_skips(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, True)
        registry = await _build(
            is_sub_agent=True, allowed_tools=READ_ONLY_TOOLS, code_mode_enabled=True
        )
        assert registry.get("code_mode") is None

    @pytest.mark.asyncio
    async def test_sub_agent_skips(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, True)
        registry = await _build(is_sub_agent=True, code_mode_enabled=True)
        assert registry.get("code_mode") is None

    @pytest.mark.asyncio
    async def test_policy_deny_code_mode_unregisters(self, monkeypatch: Any) -> None:
        _enable_code_mode(monkeypatch, True)
        registry = await _build(
            tool_policy=ToolPolicy({"code_mode": "deny"}), code_mode_enabled=True
        )
        assert registry.get("code_mode") is None

    @pytest.mark.asyncio
    async def test_catalog_excludes_policy_denied_tools(self, monkeypatch: Any) -> None:
        """A denied tool is unregistered first, so the guest never sees it."""
        _enable_code_mode(monkeypatch, True)
        registry = await _build(
            tool_policy=ToolPolicy({"read": "deny"}), code_mode_enabled=True
        )
        tool = registry.get("code_mode")
        assert tool is not None
        assert registry.get("read") is None
        assert "read(filePath: string" not in tool.description
        assert "glob(pattern: string" in tool.description


def test_cache_key_covers_code_mode_availability() -> None:
    off = registry_cache_key("main", "m", False, "", "ask", code_mode_enabled=False)
    on = registry_cache_key("main", "m", False, "", "ask", code_mode_enabled=True)

    assert off != on


class FakeTurn:
    tool_call_id = "parent-1"

    async def invoke_nested(self, parent_id: str, call: Any, args: dict) -> Any:
        raise AssertionError("must not be called")


def _service_with_limits_seen() -> tuple[CodeModeService, dict[str, Any]]:
    seen: dict[str, Any] = {}

    async def run(code: str, host_functions: dict, limits: Any) -> str:
        seen["limits"] = limits
        return '"ok"'

    from types import SimpleNamespace

    registry = SimpleNamespace(
        list_tools=lambda: [],
        get=lambda name: None,
    )
    return CodeModeService(registry, runtime=run), seen  # type: ignore[arg-type]


class TestTimeoutClamp:
    @pytest.mark.asyncio
    async def test_zero_clamps_to_one(self) -> None:
        svc, seen = _service_with_limits_seen()
        out = await svc.execute("1", timeout_seconds=0, turn_context=FakeTurn())
        assert out.success
        assert seen["limits"].timeout_seconds == 1

    @pytest.mark.asyncio
    async def test_huge_clamps_to_120(self) -> None:
        svc, seen = _service_with_limits_seen()
        out = await svc.execute("1", timeout_seconds=1000, turn_context=FakeTurn())
        assert out.success
        assert seen["limits"].timeout_seconds == 120

    @pytest.mark.asyncio
    async def test_normal_value_passes_through(self) -> None:
        svc, seen = _service_with_limits_seen()
        out = await svc.execute("1", timeout_seconds=45, turn_context=FakeTurn())
        assert out.success
        assert seen["limits"].timeout_seconds == 45
