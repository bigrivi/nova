"""Script-hook behaviour: the async counterpart to plugin hooks.

:class:`nova.agent.plugin_hooks.PluginHookBehavior` wraps a tool with sync
in-process hooks. This wraps it with user scripts instead, running at the
same layer: PreToolUse denies in ``before_execute`` (before any approval
prompt is created), PostToolUse annotates in ``postprocess`` (which can only
replace content, so it can never deny). Per-call state rides a
:class:`contextvars.ContextVar`, never the instance: registry behaviours are
shared across sessions (and concurrent calls), so instance fields would leak
one session's denial into another's.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar

from novakit.tools.behavior import (
    DefaultToolBehavior,
    PreExecutionCheck,
    ToolBehavior,
    TurnContext,
)

log = logging.getLogger(__name__)


class ScriptHookBehavior(DefaultToolBehavior):
    """Wrap one tool's behaviour with PreToolUse/PostToolUse scripts.

    Settings are read per call rather than at registration, so a config
    reload applies without rebuilding the registry.
    """

    def __init__(self, tool_name: str, inner: ToolBehavior | None = None) -> None:
        self._tool_name = tool_name
        self._inner = inner if inner is not None else DefaultToolBehavior()
        self._call: ContextVar[dict[str, object] | None] = ContextVar(
            f"script_hook_{tool_name}", default=None
        )

    def normalize_input(self, args: dict) -> dict:
        return self._inner.normalize_input(dict(args))

    async def before_execute(self, args: dict, ctx: TurnContext) -> PreExecutionCheck:
        from nova.hooks.runner import arun_pre_tool_use
        from nova.settings import get_settings

        outcome = await arun_pre_tool_use(
            get_settings().hooks,
            tool_name=self._tool_name,
            tool_args=dict(args),
            session_id=ctx.session_id,
        )
        if outcome.denied:
            return PreExecutionCheck(allowed=False, reject_reason=outcome.reason)
        self._call.set(
            {
                "args": dict(args),
                "session_id": ctx.session_id,
                "pre_context": outcome.context,
            }
        )
        return await self._inner.before_execute(args, ctx)

    def postprocess(self, raw_content: str) -> tuple[str, list | None]:
        from nova.hooks.runner import run_post_tool_use
        from nova.settings import get_settings

        content, images = self._inner.postprocess(raw_content)
        call = self._call.get() or {}
        raw_args = call.get("args")
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        raw_session = call.get("session_id")
        session_id = raw_session if isinstance(raw_session, str) else ""
        self._call.set({})
        outcome = run_post_tool_use(
            get_settings().hooks,
            tool_name=self._tool_name,
            tool_args=args,
            tool_result=raw_content,
            session_id=session_id,
        )
        raw_pre = call.get("pre_context")
        pre = raw_pre if isinstance(raw_pre, str) else ""
        extra = "\n".join(part for part in (pre, outcome.context) if part)
        if extra:
            content = f"{content}\n\n{extra}" if content else extra
        return content, images

    def on_success(self, ctx: TurnContext) -> None:
        self._inner.on_success(ctx)
