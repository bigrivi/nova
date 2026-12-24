"""Frozen public-API contract for the standalone novakit package.

Each row pins one symbol at two import paths: the frozen path users
may rely on, and the alias path (top-level re-export or defining
module) it must stay identical to. Renaming or dropping either side
fails here with the offending paths in the message. ``ToolInvoker``
is deliberately absent: only its behaviour is frozen, not its path.
"""

import importlib

import pytest

# (frozen path, alias path that must resolve to the identical object)
FROZEN_API: list[tuple[str, str]] = [
    # Top-level novakit exports, aliased from their subpackages.
    ("novakit.Agent", "novakit.agent.Agent"),
    ("novakit.AgentConfig", "novakit.agent.AgentConfig"),
    ("novakit.AgentOptions", "novakit.agent.AgentOptions"),
    ("novakit.Conversation", "novakit.agent.Conversation"),
    ("novakit.CoreAgentConfig", "novakit.agent.CoreAgentConfig"),
    ("novakit.CoreConfig", "novakit.agent.CoreConfig"),
    ("novakit.RunResult", "novakit.agent.RunResult"),
    ("novakit.AgentEvent", "novakit.events.AgentEvent"),
    ("novakit.AgentEventFrame", "novakit.events.AgentEventFrame"),
    ("novakit.EventBus", "novakit.events.EventBus"),
    ("novakit.LLMProvider", "novakit.llm.LLMProvider"),
    ("novakit.Message", "novakit.llm.Message"),
    ("novakit.SessionMessage", "novakit.session.Message"),
    ("novakit.SessionProtocol", "novakit.session.SessionProtocol"),
    ("novakit.ToolContext", "novakit.tools.ToolContext"),
    ("novakit.ToolRegistry", "novakit.tools.ToolRegistry"),
    ("novakit.ToolResult", "novakit.llm.ToolResult"),
    ("novakit.create_provider", "novakit.llm.create_provider"),
    ("novakit.tool", "novakit.tools.tool"),
    ("novakit.__version__", "novakit.version.__version__"),
    # Subpackage exports, aliased from their defining modules.
    ("novakit.session.InMemorySession", "novakit.session.memory.InMemorySession"),
    ("novakit.agent.AgentPorts", "novakit.agent.ports.AgentPorts"),
    ("novakit.agent.ToolGuardrails", "novakit.agent.tool_guardrails.ToolGuardrails"),
    ("novakit.mcp.McpClient", "novakit.mcp.client.McpClient"),
    ("novakit.mcp.register_mcp_tools", "novakit.mcp.bridge.register_mcp_tools"),
    ("novakit.mcp.create_transport", "novakit.mcp.transport.create_transport"),
    (
        "novakit.compaction.DefaultCompactor",
        "novakit.compaction.compactor.DefaultCompactor",
    ),
    (
        "novakit.compaction.MemoryCompactionStore",
        "novakit.compaction.store.MemoryCompactionStore",
    ),
    (
        "novakit.compaction.CompactionConfig",
        "novakit.compaction.config.CompactionConfig",
    ),
    (
        "novakit.tools.approval.ApprovalManager",
        "novakit.tools.ApprovalManager",
    ),
    (
        "novakit.tools.approval.InMemoryApprovalManager",
        "novakit.tools.InMemoryApprovalManager",
    ),
    ("novakit.llm.FakerLLMProvider", "novakit.llm.faker.FakerLLMProvider"),
    # Defined in novakit.llm.policy itself, so both sides are that path;
    # the freeze here is that the import keeps working at all.
    ("novakit.llm.policy.TransportPolicy", "novakit.llm.policy.TransportPolicy"),
    ("novakit.llm.policy.StreamPolicy", "novakit.llm.policy.StreamPolicy"),
    ("novakit.llm.policy.RetryBudget", "novakit.llm.policy.RetryBudget"),
]


def _resolve(path: str) -> object:
    """Import ``path`` (``module.attr``) and return the attribute.

    Args:
        path: Dotted path such as ``"novakit.llm.FakerLLMProvider"``.

    Returns:
        The attribute object exported at ``path``.

    Raises:
        AssertionError: If the module or attribute no longer exists,
            naming the missing path.
    """
    module_name, _, attr = path.rpartition(".")
    try:
        module = importlib.import_module(module_name)
    except ImportError as error:
        raise AssertionError(
            f"frozen API module missing for {path!r}: {error}"
        ) from error
    try:
        return getattr(module, attr)
    except AttributeError as error:
        raise AssertionError(f"frozen API symbol missing: {path!r}") from error


@pytest.mark.parametrize(("frozen_path", "alias_path"), FROZEN_API)
def test_frozen_api_paths_are_identical(frozen_path: str, alias_path: str) -> None:
    """Each frozen symbol imports from both paths as one object.

    Args:
        frozen_path: Frozen import path under test.
        alias_path: Alias path the frozen path must stay identical to.

    Returns:
        None; raises AssertionError naming the path on any drift.
    """
    frozen = _resolve(frozen_path)
    alias = _resolve(alias_path)
    assert frozen is alias, (
        f"{frozen_path!r} is not the same object as {alias_path!r}: "
        f"{frozen!r} is not {alias!r}"
    )
