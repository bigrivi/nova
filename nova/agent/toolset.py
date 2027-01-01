"""Population of an agent's tool registry.

Assembling the toolset pulls in built-in tools, skill tools, delegation, MCP
servers and per-tool behaviours. None of it is needed to run a turn once the
registry is populated, so it is kept out of the agent runtime.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from novakit.llm import ToolResult
from novakit.mcp.naming import MAX_TOOL_NAME_LENGTH, sanitize
from novakit.tools.registry import Tool, ToolRegistry

from nova.mcp.manager import MCPManager
from nova.tools.approval import ApprovalManager
from nova.tools.repair import RepairToolBehavior, wrap_tool_func

# Types only. `ToolPolicy` and `PolicyToolBehavior` are deliberately imported
# inside the methods that use them, so this block must not pull them in eagerly
# and undo that.
if TYPE_CHECKING:
    from nova.learning.loop import LearningLoop
    from nova.learning.tools import LearningTools
    from nova.memory.tools import MemoryTools
    from nova.plugins.context import HookSpec
    from nova.skills.service import SkillService
    from nova.skills.tools import SkillTools
    from nova.tools.approval_review import Reviewer
    from nova.tools.tool_policy import ToolPolicy

log = logging.getLogger(__name__)

# Structured memory is a primary-agent capability. Sub-agents run scoped,
# throwaway tasks and never persist or recall structured memory, so these
# tools are withheld from them entirely.
_MEMORY_TOOL_NAMES = frozenset(
    {"save_memory", "search_memory", "delete_memory", "list_memories"}
)

# Dispatch and messaging are primary-agent capabilities too: a sub-agent that
# held them could spawn further children. Withholding these at registration is
# what makes "no nested dispatch" a guarantee rather than a prompt convention.
_DISPATCH_TOOL_NAMES = frozenset({"delegate_to_agent", "message_subagent"})

# plan_write replaces the whole shared plan; only the primary agent may do
# that. Children tick their own steps off with plan_update instead.
# enter/exit_worktree rewrite the owning session's workspace; a sub-agent
# must never move its parent's session.
# list_sessions/send_message address peer conversations; a sub-agent must
# never message a session it does not own.
_PRIMARY_ONLY_TOOL_NAMES = frozenset(
    {
        "plan_write",
        "enter_worktree",
        "exit_worktree",
        "list_sessions",
        "send_message",
    }
)

# Tools that must never overlap another call in the same response: they run
# arbitrary code, mutate shared session state (plan, memory, sub-agent
# routing), or pause the turn for the user (ask_user). Stamped onto the
# registry at build end, so no registration path (register_direct
# re-registration, Code Mode, delegation) can lose the decision.
_SERIAL_TOOL_NAMES = frozenset(
    {
        "ask_user",
        "browser_use",
        "code_mode",
        "code_run",
        "delegate_to_agent",
        "delete_memory",
        "enter_worktree",
        "exit_worktree",
        "install_skill",
        "kill_process",
        "message_subagent",
        "monitor_command",
        "plan_update",
        "plan_write",
        "save_memory",
        "send_message",
        "shell",
        "sleep",
    }
)


# Tool execution timeouts, enforced by novakit's ToolCallExecutor via
# ``asyncio.wait_for`` around the tool function (approval waiting happens
# earlier, in ToolInvoker, and is not counted). Without a bound, a tool
# stuck in unbounded traversal/IO hangs the turn -- and the event loop --
# forever. Tools that wait for the user have no bound by definition;
# long-running tools that already cap themselves internally (shell/code_run
# deadlines, sleep durations, background-task waits) get headroom above
# their own 600s ceiling, and network/image tools get room for slow
# upstreams. Everything else runs under the default.
_DEFAULT_TOOL_TIMEOUT_SECONDS = 120.0

_TOOL_TIMEOUT_OVERRIDES: dict[str, float] = {
    "background_task_output": 620.0,
    "browser_use": 360.0,
    "code_run": 620.0,
    "describe_image": 180.0,
    "shell": 620.0,
    "sleep": 620.0,
    "web_fetch": 180.0,
}

_NO_TIMEOUT_TOOL_NAMES = frozenset({"ask_user"})


def apply_tool_timeouts(registry: ToolRegistry) -> None:
    """Stamp a default execution timeout on every tool that lacks one.

    Runs at the end of toolset assembly alongside
    :func:`apply_concurrency_policy`, so registration paths that already
    set their own timeout (MCP, plugin tools) keep theirs.

    Args:
        registry: Fully populated tool registry to stamp.
    """
    for tool in registry.list_tools():
        if tool.timeout_seconds is not None or tool.name in _NO_TIMEOUT_TOOL_NAMES:
            continue
        tool.timeout_seconds = _TOOL_TIMEOUT_OVERRIDES.get(
            tool.name, _DEFAULT_TOOL_TIMEOUT_SECONDS
        )


def apply_concurrency_policy(registry: ToolRegistry) -> None:
    """Force serial execution for Nova's serial tools and all MCP tools.

    Runs at the end of toolset assembly, after every registration path
    (built-ins, delegation, MCP, plugins, Code Mode) has populated the
    registry, so the decision lives in exactly one place.

    Args:
        registry: Fully populated tool registry to stamp.
    """
    for tool in registry.list_tools():
        if tool.name in _SERIAL_TOOL_NAMES or tool.from_mcp:
            tool.concurrent_safe = False


def _build_plugin_wrapper(
    plugin_name: str, tool_name: str, func: Callable[..., Any]
) -> Callable[..., Awaitable[ToolResult]]:
    """Wrap a plugin tool so a failure reads like an MCP tool failure."""

    async def wrapper(**kwargs: Any) -> ToolResult:
        try:
            result = func(**kwargs)
            if inspect.isawaitable(result):
                result = await result
            if isinstance(result, ToolResult):
                return result
            if isinstance(result, dict):
                content = result.get("content", result.get("result", ""))
                content = content if isinstance(content, str) else str(content)
                return ToolResult(
                    success=bool(result.get("success", True)), content=content
                )
            if isinstance(result, str):
                return ToolResult(success=True, content=result)
            return ToolResult(success=True, content=str(result))
        except Exception as e:
            return ToolResult(success=False, content=f"Plugin tool error: {e}")

    wrapper.__qualname__ = f"Plugin.{plugin_name}.{tool_name}"
    return wrapper


class ToolsetBuilder:
    """Fills a registry with everything one agent is allowed to call.

    A read-only posture passes an ``allowed_tools`` allowlist: a tool outside it
    is never registered, so it cannot be called and never appears in the schema
    sent to the model. That is the registration-time half of posture
    enforcement; the call-time half lives in the tool invoker.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        skill_service: SkillService,
        approval: ApprovalManager,
        is_sub_agent: bool,
        allowed_tools: frozenset[str] | None = None,
        agent_key: str | None = None,
        reviewer: Reviewer | None = None,
        tool_policy: ToolPolicy | None = None,
        permission_mode: str = "ask",
        shell_read_only: bool = False,
        learning_loop: LearningLoop | None = None,
        code_mode_enabled: bool = False,
        session_id: str | None = None,
    ) -> None:
        self._registry = registry
        self._skill_service = skill_service
        self._approval = approval
        self._is_sub_agent = is_sub_agent
        self._allowed_tools = allowed_tools
        self._agent_key = agent_key
        self._shell_read_only = shell_read_only
        # Model second opinion on flagged shell commands; None disables it.
        self._reviewer = reviewer
        # Per-tool allow/ask/deny; an empty policy allows everything.
        self._tool_policy = tool_policy
        # What an ask becomes when there is nobody to ask. Part of the cache
        # identity because it changes what a registered tool does at call time.
        self._permission_mode = permission_mode
        self.skill_tools: SkillTools | None = None
        self.memory_tools: MemoryTools | None = None
        self.learning_tools: LearningTools | None = None
        self._learning_loop = learning_loop
        # Code Mode is opt-in: config must enable it and the runtime present.
        self._code_mode_enabled = code_mode_enabled
        self._session_id = session_id

    def _allows(self, tool_name: str) -> bool:
        return self._allowed_tools is None or tool_name in self._allowed_tools

    async def build(self) -> None:
        self._register_builtin_tools()
        self._register_memory_tools()
        self._register_learning_tools()
        self._register_skill_tools()
        if not self._is_sub_agent:
            await self._register_delegation()
            await self._register_mcp_tools()
        await self._register_plugin_tools()
        self._register_behaviors()
        self._register_repair_behaviors()
        self._register_plugin_hooks()
        self._register_script_hooks()
        self._register_tool_policies()
        self._register_code_mode()
        self._wrap_tool_funcs()
        apply_concurrency_policy(self._registry)
        apply_tool_timeouts(self._registry)

    def _apply_tool_policy(self, name: str, tool: Tool, policy: ToolPolicy) -> None:
        """Bind the policy behaviour to one tool; deny unregisters it."""
        from nova.tools.behavior import PolicyToolBehavior

        if name == "shell" or not self._allows(name):
            return
        if policy.effect_for(name) == "deny":
            self._registry.unregister(name)
            return
        # Wraps whatever behaviour the tool already had. Binding a bare
        # PolicyToolBehavior instead would discard ``read_image``'s image
        # extraction and ``ask_user``'s question numbering, because both live
        # in the behaviour this pass runs after ``_register_behaviors``.
        inner = (
            self._registry.behavior_for(name)
            if self._registry.has_behavior(name)
            else None
        )
        self._registry.set_behavior(
            name,
            PolicyToolBehavior(
                name,
                policy,
                self._approval,
                self._reviewer,
                inner,
                tool.description,
                permission_mode=self._permission_mode,
                is_sub_agent=self._is_sub_agent,
                # Read off the registration rather than assumed: an MCP tool
                # keeps its own behaviour entirely, which is not the same as a
                # built-in that happens to be read-only.
                from_mcp=tool.from_mcp,
            ),
        )

    def _register_tool_policies(self) -> None:
        """Give every registered tool the policy behaviour, except the shell.

        The shell already decides itself against its rule set; layering the tool
        policy on as well would only duplicate the decision. Denied tools are
        unregistered rather than left to be refused at dispatch, so they never
        reach the model's schema and cannot be asked for at all -- Claude Code's
        documented behaviour for a bare deny.
        """
        from nova.tools.tool_policy import ToolPolicy

        policy = self._tool_policy if self._tool_policy is not None else ToolPolicy()
        for tool in list(self._registry.list_tools()):
            self._apply_tool_policy(tool.name, tool, policy)

    def _register_code_mode(self) -> None:
        """Register Code Mode after policy denies, so its catalog cannot see them.

        The guest's inline catalog snapshots the registry at ``CodeModeService``
        construction; a tool denied above is already unregistered by then, so it
        never appears in the schema the model is offered. Primary agents only:
        sub-agents run scoped throwaway tasks, and a read-only posture never
        allows ``code_mode`` in the first place.
        """
        if self._is_sub_agent or not self._allows("code_mode"):
            return
        if not self._code_mode_enabled:
            return
        from nova.code_mode import is_available
        from nova.code_mode.service import CodeModeService, code_mode_tool_names
        from nova.tools.tool_policy import ToolPolicy

        if not is_available():
            return
        policy = self._tool_policy if self._tool_policy is not None else ToolPolicy()
        service = CodeModeService(
            self._registry, code_mode_tool_names(self._registry, policy)
        )
        self._registry.register_direct(
            name="code_mode",
            description=service.description,
            func=service.execute,
            params_schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "description": {"type": "string"},
                    "timeout_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 120,
                        "default": 30,
                    },
                },
                "required": ["code"],
            },
        )
        tool = self._registry.get("code_mode")
        if tool is not None:
            self._apply_tool_policy("code_mode", tool, policy)

    def _register_memory_tools(self) -> None:
        """Register memory tools bound to this agent's key.

        Structured memory is a primary-agent capability: sub-agents get nothing
        (any withheld read stays global-only), and the owner key is baked into
        the bound methods rather than read from ambient context.
        """
        if self._is_sub_agent:
            return
        from nova.memory.tools import MemoryTools

        self.memory_tools = MemoryTools(agent_key=self._agent_key)
        for name in sorted(_MEMORY_TOOL_NAMES):
            if self._allows(name):
                self._registry.register(getattr(self.memory_tools, name), name=name)

    def _register_learning_tools(self) -> None:
        if self._is_sub_agent:
            return
        if self._learning_loop is None:
            return
        from nova.learning.tools import LearningTools

        self.learning_tools = LearningTools(
            learning_loop=self._learning_loop, agent_key=self._agent_key or ""
        )
        if self._allows("session_search"):
            self._registry.register(
                self.learning_tools.session_search, name="session_search"
            )
        if self._allows("record_preference"):
            self._registry.register(
                self.learning_tools.record_preference, name="record_preference"
            )

    def _register_builtin_tools(self) -> None:
        from nova import tools as tools_module

        for name in dir(tools_module):
            if name.startswith("_"):
                continue
            if not self._allows(name):
                continue
            if self._is_sub_agent and name in _MEMORY_TOOL_NAMES:
                continue
            if self._is_sub_agent and name in _DISPATCH_TOOL_NAMES:
                continue
            if self._is_sub_agent and name in _PRIMARY_ONLY_TOOL_NAMES:
                continue
            func = getattr(tools_module, name, None)
            if not callable(func) or getattr(func, "__novakit_tool__", None) is None:
                continue
            self._registry.register(func, name=name)

    def _register_skill_tools(self) -> None:
        from nova.skills.tools import SkillTools

        self.skill_tools = SkillTools(self._skill_service)
        if self._allows("list_skills"):
            self._registry.register(self.skill_tools.list_skills, name="list_skills")
        if self._allows("load_skill"):
            self._registry.register(self.skill_tools.load_skill, name="load_skill")
        if self._allows("install_skill"):
            self._registry.register(
                self.skill_tools.install_skill, name="install_skill"
            )

    async def _register_delegation(self) -> None:
        """Register delegation with a free-string target.

        Any catalog sub-agent is a legal target; the roster in the system
        prompt declares the offer and the delegate tool validates the target
        against the catalog at call time.
        """
        if not self._allows("delegate_to_agent"):
            return
        from nova.tools.delegate import delegate_to_agent

        self._registry.register(delegate_to_agent, name="delegate_to_agent")

    async def _register_mcp_tools(self) -> None:
        try:
            from nova.mcp.session import get_session_mcp_manager, session_mcp_configs

            mcp_manager = MCPManager.get_shared()
            await mcp_manager.ensure_initialized()
            session_configs = (
                session_mcp_configs(self._session_id) if self._session_id else None
            )
            skip_servers = frozenset(session_configs or ())
            mcp_manager.register_tools(
                self._registry,
                skip_servers=skip_servers,
            )
            if session_configs and self._session_id:
                session_manager = get_session_mcp_manager(self._session_id)
                if session_manager is not None:
                    await session_manager.ensure_initialized()
                    before = set(self._registry.tools)
                    session_manager.register_tools(self._registry)
                    added = sorted(set(self._registry.tools) - before)
                    log.info(
                        "Registered %d session MCP tool(s) for %s: %s",
                        len(added),
                        self._session_id,
                        added,
                    )
            if self._allowed_tools is not None:
                for tool in list(self._registry.list_tools()):
                    if tool.from_mcp and tool.name not in self._allowed_tools:
                        self._registry.unregister(tool.name)
        except Exception:
            log.exception("Failed to initialize MCP servers")

    async def _register_plugin_tools(self) -> None:
        """Register plugin tools under ``plugin__<plugin>__<tool>``.

        Primary agents get every valid spec. Sub-agents only get specs that
        opt in with ``sub_agent_visible=True``. The namespace keeps a plugin
        from displacing a built-in or an MCP tool; a colliding full name is
        skipped, never overwritten. Registration never raises: one bad spec
        only skips itself.
        """
        from nova.plugins.manager import PluginManager

        try:
            specs = PluginManager.get_shared().plugin_tools()
        except Exception:
            log.warning("Plugin tools unavailable; skipping", exc_info=True)
            return
        for plugin_name, spec in specs:
            try:
                if self._is_sub_agent and not spec.sub_agent_visible:
                    continue
                name = (spec.name or "").strip()
                description = (spec.description or "").strip()
                if not name or not description:
                    log.warning(
                        "Plugin '%s': skipping tool with empty name/description",
                        plugin_name,
                    )
                    continue
                if not callable(spec.func):
                    log.warning(
                        "Plugin '%s': skipping tool '%s': func is not callable",
                        plugin_name,
                        name,
                    )
                    continue
                schema = spec.params_schema
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    log.warning(
                        "Plugin '%s': skipping tool '%s': "
                        "params_schema must be an object schema",
                        plugin_name,
                        name,
                    )
                    continue
                full_name = (
                    f"plugin__{sanitize(plugin_name, 'plugin')}"
                    f"__{sanitize(name, 'tool')}"
                )[:MAX_TOOL_NAME_LENGTH]
                if full_name in self._registry.tools:
                    log.warning(
                        "Plugin '%s': skipping tool '%s': name '%s' is taken",
                        plugin_name,
                        name,
                        full_name,
                    )
                    continue
                if not self._allows(full_name):
                    continue
                self._registry.register_direct(
                    name=full_name,
                    description=description,
                    func=_build_plugin_wrapper(plugin_name, name, spec.func),
                    params_schema=schema,
                    from_mcp=False,
                    codemode=False,
                    read_only=spec.read_only,
                    concurrent_safe=spec.concurrent_safe,
                    timeout=spec.timeout,
                    requires_approval=spec.requires_approval,
                )
            except Exception:
                log.warning(
                    "Plugin '%s': skipping tool '%s'",
                    plugin_name,
                    getattr(spec, "name", "?"),
                    exc_info=True,
                )

    def _register_plugin_hooks(self) -> None:
        """Wrap matched tools with plugin before/after hooks.

        Validation (unknown event, async func, bad match) skips one spec with
        a warning. Installed after behaviours so hooks wrap them, and before
        policies so the policy stays outermost and a policy deny still wins.
        """
        import fnmatch
        import inspect

        from nova.agent.plugin_hooks import PluginHookBehavior
        from nova.plugins.manager import PluginManager

        try:
            specs = PluginManager.get_shared().plugin_hooks()
        except Exception:
            log.warning("Plugin hooks unavailable; skipping", exc_info=True)
            return
        valid: list[tuple[str, HookSpec]] = []
        for plugin_name, spec in specs:
            try:
                if self._is_sub_agent and not spec.sub_agent_visible:
                    continue
                if spec.event not in ("tool.before", "tool.after"):
                    log.warning(
                        "Plugin '%s': skipping hook with unknown event '%s'",
                        plugin_name,
                        spec.event,
                    )
                    continue
                if inspect.iscoroutinefunction(spec.func):
                    log.warning(
                        "Plugin '%s': skipping async hook for '%s': "
                        "hooks must be sync functions",
                        plugin_name,
                        spec.match,
                    )
                    continue
                if (
                    not callable(spec.func)
                    or not isinstance(spec.match, str)
                    or not spec.match.strip()
                ):
                    log.warning(
                        "Plugin '%s': skipping hook with bad match/func: %r",
                        plugin_name,
                        spec.match,
                    )
                    continue
                valid.append((plugin_name, spec))
            except Exception:
                log.warning("Plugin '%s': skipping hook", plugin_name, exc_info=True)
        if not valid:
            return
        for tool in list(self._registry.list_tools()):
            before = [
                (name, spec)
                for name, spec in valid
                if spec.event == "tool.before"
                and fnmatch.fnmatch(tool.name, spec.match)
            ]
            after = [
                (name, spec)
                for name, spec in valid
                if spec.event == "tool.after" and fnmatch.fnmatch(tool.name, spec.match)
            ]
            if not before and not after:
                continue
            inner = (
                self._registry.behavior_for(tool.name)
                if self._registry.has_behavior(tool.name)
                else None
            )
            self._registry.set_behavior(
                tool.name, PluginHookBehavior(tool.name, before, after, inner)
            )

    def _register_script_hooks(self) -> None:
        """Wrap every tool with the user's PreToolUse/PostToolUse scripts.

        The second implementation at the plugin-hook layer: plugin hooks wrap
        first, script hooks outside them, the policy stays outermost so a
        configured deny still wins. A no-op when hooks are disabled or name
        no tool-call commands, so the default config registers nothing.
        """
        from nova.hooks.behavior import ScriptHookBehavior
        from nova.settings import get_settings

        try:
            hooks = get_settings().hooks
        except Exception:
            log.warning("Script hooks unavailable; skipping", exc_info=True)
            return
        if not hooks.enabled:
            return
        if not hooks.events.get("PreToolUse") and not hooks.events.get("PostToolUse"):
            return
        for tool in list(self._registry.list_tools()):
            inner = (
                self._registry.behavior_for(tool.name)
                if self._registry.has_behavior(tool.name)
                else None
            )
            self._registry.set_behavior(tool.name, ScriptHookBehavior(tool.name, inner))

    def _register_behaviors(self) -> None:
        from nova.tools.ask_user import AskUserToolBehavior
        from nova.tools.behavior import (
            ImageReturningToolBehavior,
            ShellToolBehavior,
        )

        self._registry.set_behavior(
            "shell",
            ShellToolBehavior(
                self._approval,
                is_sub_agent=self._is_sub_agent,
                reviewer=self._reviewer,
                permission_mode=self._permission_mode,
                shell_read_only=self._shell_read_only,
            ),
        )
        # monitor_command runs an arbitrary shell command, so it takes the
        # shell's own behaviour: same command rules, approval and read-only
        # posture, keyed on its command/description arguments.
        self._registry.set_behavior(
            "monitor_command",
            ShellToolBehavior(
                self._approval,
                is_sub_agent=self._is_sub_agent,
                reviewer=self._reviewer,
                permission_mode=self._permission_mode,
                shell_read_only=self._shell_read_only,
            ),
        )
        self._registry.set_behavior("read_image", ImageReturningToolBehavior())
        self._registry.set_behavior("browser_use", ImageReturningToolBehavior())
        self._registry.set_behavior("ask_user", AskUserToolBehavior())

    def _register_repair_behaviors(self) -> None:
        """Wrap each tool's own behaviour with schema-driven arg repair.

        Innermost on purpose: repair runs after the tool's specific
        behaviour setup is in place but before plugin/script hooks and
        the policy behaviour wrap it, and ``normalize_input`` repairs
        before novakit's executor checks required fields.
        """
        for tool in list(self._registry.list_tools()):
            inner = (
                self._registry.behavior_for(tool.name)
                if self._registry.has_behavior(tool.name)
                else None
            )
            if isinstance(inner, RepairToolBehavior):
                continue
            self._registry.set_behavior(
                tool.name, RepairToolBehavior(tool.params_schema, inner)
            )

    def _wrap_tool_funcs(self) -> None:
        """Wrap every registered tool function with argument repair.

        Runs last, after Code Mode registration, so every tool --
        built-in, MCP, plugin, delegation, Code Mode -- is wrapped
        exactly once, closest to the tool function itself.
        """
        for tool in self._registry.list_tools():
            tool.func = wrap_tool_func(tool.func, tool.params_schema)
