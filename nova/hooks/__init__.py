"""Script hooks: user scripts that intercept agent behaviour.

Only ``$NOVA_HOME/config.json`` is read. A project directory is code the
agent may have just written, so executing hooks from it on every tool call
would turn a prompt injection into code execution. Until there is a trust
model for that, project-level hooks stay unimplemented on purpose.
"""

from nova.hooks.behavior import ScriptHookBehavior
from nova.hooks.runner import (
    POST_TOOL_USE,
    PRE_TOOL_USE,
    SESSION_START,
    STOP,
    HookOutcome,
    arun_pre_tool_use,
    discard_stop_note,
    run_post_tool_use,
    run_pre_tool_use,
    run_session_start_hooks,
    run_stop_hooks,
    store_stop_note,
    take_stop_note,
)

__all__ = [
    "POST_TOOL_USE",
    "PRE_TOOL_USE",
    "SESSION_START",
    "STOP",
    "HookOutcome",
    "ScriptHookBehavior",
    "arun_pre_tool_use",
    "discard_stop_note",
    "run_post_tool_use",
    "run_pre_tool_use",
    "run_session_start_hooks",
    "run_stop_hooks",
    "store_stop_note",
    "take_stop_note",
]
