"""Minimal plugin system (v1): agents, skills and prompt sections."""

from nova.plugins.context import (
    AgentSpec,
    HookContext,
    HookSpec,
    PluginContext,
    PromptSection,
    SkillSpec,
    ToolSpec,
    UiPanelSpec,
)
from nova.plugins.manager import (
    ensure_plugins_loaded,
    get_plugin_marker,
    get_shared,
    reload_plugins,
)

__all__ = [
    "AgentSpec",
    "HookContext",
    "HookSpec",
    "PluginContext",
    "PromptSection",
    "SkillSpec",
    "ToolSpec",
    "UiPanelSpec",
    "ensure_plugins_loaded",
    "get_plugin_marker",
    "get_shared",
    "reload_plugins",
]
