"""Minimal plugin system (v1): agents, skills and prompt sections."""

from nova.plugins.context import AgentSpec, PluginContext, PromptSection, SkillSpec
from nova.plugins.manager import (
    ensure_plugins_loaded,
    get_plugin_marker,
    get_shared,
    reload_plugins,
)

__all__ = [
    "AgentSpec",
    "PluginContext",
    "PromptSection",
    "SkillSpec",
    "ensure_plugins_loaded",
    "get_plugin_marker",
    "get_shared",
    "reload_plugins",
]
