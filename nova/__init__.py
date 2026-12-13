"""
Nova - General-purpose agent system.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from nova.version import __version__

if TYPE_CHECKING:
    from novakit.llm import LLMProvider, Message
    from novakit.tools import ToolRegistry, tool

    from nova.agent import Agent, AgentConfig, AgentEvent
    from nova.session import SessionManager, get_session_manager
    from nova.settings import Settings, get_settings

__all__ = [
    "Agent",
    "AgentConfig",
    "AgentEvent",
    "LLMProvider",
    "Message",
    "SessionManager",
    "Settings",
    "ToolRegistry",
    "__version__",
    "get_session_manager",
    "get_settings",
    "tool",
]

_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "LLMProvider": ("novakit.llm", "LLMProvider"),
    "Message": ("novakit.llm", "Message"),
    "ToolRegistry": ("novakit.tools", "ToolRegistry"),
    "tool": ("novakit.tools", "tool"),
    "Agent": ("nova.agent", "Agent"),
    "AgentConfig": ("nova.agent", "AgentConfig"),
    "AgentEvent": ("nova.agent", "AgentEvent"),
    "SessionManager": ("nova.session", "SessionManager"),
    "get_session_manager": ("nova.session", "get_session_manager"),
    "Settings": ("nova.settings", "Settings"),
    "get_settings": ("nova.settings", "get_settings"),
}


def __getattr__(name: str) -> Any:
    """Import heavy names on first use so ``import nova`` stays cheap."""
    if name in _LAZY_IMPORTS:
        module_name, attr = _LAZY_IMPORTS[name]
        module = importlib.import_module(module_name)
        value = getattr(module, attr)
        globals()[name] = value
        return value
    # Submodule fallback: ``from nova import checkpoints`` and friends must
    # keep working. Only a missing ``nova.<name>`` becomes AttributeError; a
    # submodule that exists but fails on its own imports keeps its real error.
    try:
        return importlib.import_module(f".{name}", __package__)
    except ModuleNotFoundError as exc:
        if exc.name is not None and exc.name != f"{__name__}.{name}":
            raise
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None


def __dir__() -> list[str]:
    return list(__all__)
