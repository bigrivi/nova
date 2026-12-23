"""Plugin tool hooks: outer behavior wrapping one tool's own behaviour.

A plugin declares sync hooks (``HookSpec``) matched by fnmatch glob over
registry tool names. ``tool.before`` runs in ``normalize_input`` -- the only
phase that can still rewrite arguments -- and may deny the call; the denial
is enforced in ``before_execute``. ``tool.after`` runs in ``postprocess``
and may replace the content. A hook that raises is skipped with a warning,
never breaking the call.
"""

from __future__ import annotations

import logging

from novakit.tools.behavior import (
    DefaultToolBehavior,
    PreExecutionCheck,
    ToolBehavior,
    TurnContext,
)

from nova.plugins.context import HookContext, HookSpec

log = logging.getLogger(__name__)


class PluginHookBehavior(DefaultToolBehavior):
    """Wrap one tool's behaviour with plugin before/after hooks.

    ``before``/``after`` are ``(plugin_name, spec)`` pairs already matched
    to this tool. The deny reason from ``normalize_input`` is kept on the
    instance because the two phases arrive as separate calls; tool calls run
    sequentially, so one slot is enough.
    """

    def __init__(
        self,
        tool_name: str,
        before: list[tuple[str, HookSpec]],
        after: list[tuple[str, HookSpec]],
        inner: ToolBehavior | None = None,
    ) -> None:
        self._tool_name = tool_name
        self._before = list(before)
        self._after = list(after)
        self._inner = inner if inner is not None else DefaultToolBehavior()
        self._deny_reason: str | None = None
        self._last_args: dict = {}

    def _hook_context(
        self, plugin_name: str, args: dict, content: str = ""
    ) -> HookContext:
        from nova.session.manager import get_session_manager
        from nova.tools.workspace_context import get_active_workspace

        session = get_session_manager().get_current_session()
        session_id = session.id if session else ""
        workspace = get_active_workspace() or (session.workspace_dir if session else "")
        return HookContext(
            tool_name=self._tool_name,
            args=dict(args),
            session_id=session_id or "",
            plugin_name=plugin_name,
            content=content,
            workspace_dir=workspace or "",
        )

    def normalize_input(self, args: dict) -> dict:
        current = dict(args)
        self._last_args = dict(args)
        for plugin_name, spec in self._before:
            try:
                outcome = spec.func(self._hook_context(plugin_name, current))
            except Exception:
                log.warning(
                    "Plugin '%s': before-hook for '%s' raised; ignoring",
                    plugin_name,
                    self._tool_name,
                    exc_info=True,
                )
                continue
            if not isinstance(outcome, dict):
                continue
            denied = outcome.get("deny")
            if isinstance(denied, str) and denied:
                self._deny_reason = denied
                return dict(args)
            replacement = outcome.get("args")
            if isinstance(replacement, dict):
                current = dict(replacement)
                self._last_args = dict(current)
        return self._inner.normalize_input(current)

    async def before_execute(self, args: dict, ctx: TurnContext) -> PreExecutionCheck:
        if self._deny_reason is not None:
            reason, self._deny_reason = self._deny_reason, None
            return PreExecutionCheck(allowed=False, reject_reason=reason)
        self._last_args = dict(args)
        return await self._inner.before_execute(args, ctx)

    def postprocess(self, raw_content: str) -> tuple[str, list | None]:
        content, images = self._inner.postprocess(raw_content)
        for plugin_name, spec in self._after:
            try:
                outcome = spec.func(
                    self._hook_context(plugin_name, self._last_args, content)
                )
            except Exception:
                log.warning(
                    "Plugin '%s': after-hook for '%s' raised; ignoring",
                    plugin_name,
                    self._tool_name,
                    exc_info=True,
                )
                continue
            # Only content is replaceable: postprocess never sees the
            # ToolResult, so success/denied are out of reach by construction.
            if isinstance(outcome, dict) and isinstance(outcome.get("content"), str):
                content = outcome["content"]
        return content, images

    def on_success(self, ctx: TurnContext) -> None:
        self._inner.on_success(ctx)
