"""Run user script hooks around tool calls and session lifecycle events.

Protocol: each configured command receives one JSON object on stdin
(``event`` / ``session_id`` / ``tool_name`` / ``tool_args``, plus
``tool_result`` for PostToolUse or ``messages_tail`` for Stop) and prints
JSON on stdout. Exit codes decide:

- ``0``: allow; ``{"context": "..."}`` is collected for the model.
- ``2``: deny (PreToolUse only); ``{"deny": "reason"}`` explains it.
- anything else, a timeout, or bad output: warn and allow, never fail-closed,
  because one broken script must not lock Nova.

Only ``$NOVA_HOME/config.json`` supplies hook commands; see
:mod:`nova.hooks` for why project hooks are not read.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nova.settings import HooksSettings

log = logging.getLogger(__name__)

PRE_TOOL_USE = "PreToolUse"
POST_TOOL_USE = "PostToolUse"
STOP = "Stop"
SESSION_START = "SessionStart"

#: Events a config file may name. Anything else is ignored with a warning.
KNOWN_EVENTS = (PRE_TOOL_USE, POST_TOOL_USE, STOP, SESSION_START)

#: A hook that misbehaves still answers, just slowly. Past this the call
#: proceeds without it.
DEFAULT_HOOK_TIMEOUT = 30.0

# shortcut: PostToolUse 跑在同步 phase, 最长阻塞事件循环 5s; 等 novakit 提供 async after-hook 时移除
POST_TOOL_USE_TIMEOUT = 5.0

#: stdin stays small: a hook needs the shape of the result, not a full dump.
MAX_TOOL_RESULT_CHARS = 20000


@dataclass(frozen=True)
class HookOutcome:
    """What one event's scripts decided.

    ``denied`` is only ever set by PreToolUse: every other event collects
    context and cannot block, so a stray exit 2 there is a warning.
    """

    denied: bool = False
    reason: str = ""
    context: str = ""


def _split_command(command: str) -> list[str]:
    """Split a configured command the way a shell would, without a shell.

    Args:
        command: The command line from the config file.

    Returns:
        The argv to execute.

    Raises:
        ValueError: The command is empty or cannot be split.
    """
    argv = shlex.split(command)
    if not argv:
        raise ValueError("hook command is empty")
    return argv


def _parse_output(stdout: str) -> tuple[str, str]:
    """Read ``(deny_reason, context)`` from a hook's stdout.

    Args:
        stdout: The hook's captured standard output.

    Returns:
        The deny reason and the context, each "" when absent or unreadable.
        Anything that is not a JSON object is ignored: a script that prints
        prose on success must not break the call it just approved.
    """
    try:
        data = json.loads(stdout) if stdout.strip() else {}
    except ValueError:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    deny = data.get("deny")
    context = data.get("context")
    return (
        deny.strip() if isinstance(deny, str) and deny.strip() else "",
        context.strip() if isinstance(context, str) and context.strip() else "",
    )


def _run_sync(
    argv: list[str], payload: dict[str, object], timeout: float
) -> tuple[int | None, str, str]:
    """Run one hook synchronously, capturing its output.

    Args:
        argv: The command to execute.
        payload: The JSON event object written to the hook's stdin.
        timeout: Seconds before the hook is abandoned.

    Returns:
        ``(returncode, stdout, stderr)``; returncode is None when the hook
        never ran to completion (timeout or failed start).
    """
    try:
        proc = subprocess.run(
            argv,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=timeout,
            **(
                {"start_new_session": True}
                if sys.platform != "win32"
                else {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
            ),
        )
    except subprocess.TimeoutExpired:
        log.error("hook timed out after %ss: %s", timeout, argv[0])
        return None, "", ""
    except OSError:
        log.warning("hook failed to start: %s", argv[0], exc_info=True)
        return None, "", ""
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _collect_sync(
    commands: tuple[object, ...],
    payload: dict[str, object],
    *,
    can_deny: bool,
    timeout_cap: float | None = None,
) -> HookOutcome:
    """Run one event's commands in order, applying the exit-code semantics.

    Args:
        commands: The configured commands for the event.
        payload: The JSON event object written to each hook's stdin.
        can_deny: Whether exit 2 blocks (only PreToolUse).
        timeout_cap: Upper bound for one command's own timeout. The sync
            phases share the event loop, so a slow script stalls every
            session, not just its own call.

    Returns:
        The combined outcome: the first denial wins, contexts concatenate.
    """
    from nova.settings import DEFAULT_HOOK_TIMEOUT as _default_timeout

    contexts: list[str] = []
    for entry in commands:
        command = getattr(entry, "command", "")
        timeout = getattr(entry, "timeout", _default_timeout)
        try:
            argv = _split_command(str(command))
        except ValueError:
            log.warning("hook command is empty; skipping")
            continue
        limit = float(timeout)
        if timeout_cap is not None:
            limit = min(limit, timeout_cap)
        code, stdout, stderr = _run_sync(argv, payload, limit)
        if code is None:
            continue
        deny, context = _parse_output(stdout)
        if context:
            contexts.append(context)
        if code == 2:
            reason = deny or (stderr.strip()[-500:] if stderr.strip() else "")
            if can_deny:
                return HookOutcome(
                    denied=True,
                    reason=reason or f"hook denied the call: {argv[0]}",
                    context="\n".join(contexts),
                )
            log.warning("hook exited 2 outside PreToolUse; ignoring: %s", argv[0])
        elif code != 0:
            detail = (stderr.strip()[-500:] if stderr.strip() else "").strip()
            log.warning(
                "hook exited %d; allowing: %s%s",
                code,
                argv[0],
                f": {detail}" if detail else "",
            )
    return HookOutcome(denied=False, context="\n".join(contexts))


def _event_commands(hooks: HooksSettings, event: str) -> tuple[object, ...]:
    """The commands configured for *event*, or nothing when hooks are off."""
    if not hooks.enabled:
        return ()
    return tuple(hooks.events.get(event, ()))


def run_pre_tool_use(
    hooks: HooksSettings,
    *,
    tool_name: str,
    tool_args: dict[str, object],
    session_id: str = "",
) -> HookOutcome:
    """Run PreToolUse scripts; exit 2 denies the call.

    Args:
        hooks: The parsed hooks configuration.
        tool_name: The tool about to run.
        tool_args: A copy of its arguments.
        session_id: The current session, possibly "" (see HookContext).

    Returns:
        The outcome; ``denied`` carries the reason the model should read.
    """
    payload: dict[str, object] = {
        "event": PRE_TOOL_USE,
        "session_id": session_id,
        "tool_name": tool_name,
        "tool_args": dict(tool_args),
    }
    return _collect_sync(_event_commands(hooks, PRE_TOOL_USE), payload, can_deny=True)


def run_post_tool_use(
    hooks: HooksSettings,
    *,
    tool_name: str,
    tool_args: dict[str, object],
    tool_result: str,
    session_id: str = "",
    timeout: float | None = None,
) -> HookOutcome:
    """Run PostToolUse scripts; nothing here can deny the call.

    Args:
        hooks: The parsed hooks configuration.
        tool_name: The tool that just ran.
        tool_args: A copy of its arguments.
        tool_result: The raw tool output, truncated before delivery.
        session_id: The current session, possibly "" (see HookContext).
        timeout: Per-command cap for this call. Defaults to
            ``POST_TOOL_USE_TIMEOUT``: this runs in a sync phase.

    Returns:
        The outcome, always allowed; ``context`` annotates the result.
    """
    payload: dict[str, object] = {
        "event": POST_TOOL_USE,
        "session_id": session_id,
        "tool_name": tool_name,
        "tool_args": dict(tool_args),
        "tool_result": tool_result[:MAX_TOOL_RESULT_CHARS],
    }
    cap = POST_TOOL_USE_TIMEOUT if timeout is None else timeout
    return _collect_sync(
        _event_commands(hooks, POST_TOOL_USE),
        payload,
        can_deny=False,
        timeout_cap=cap,
    )


async def arun_pre_tool_use(
    hooks: HooksSettings,
    *,
    tool_name: str,
    tool_args: dict[str, object],
    session_id: str = "",
) -> HookOutcome:
    """Run PreToolUse scripts without blocking the event loop.

    Args:
        hooks: The parsed hooks configuration.
        tool_name: The tool about to run.
        tool_args: A copy of its arguments.
        session_id: The current session.

    Returns:
        The outcome; ``denied`` carries the reason the model should read.
    """
    payload: dict[str, object] = {
        "event": PRE_TOOL_USE,
        "session_id": session_id,
        "tool_name": tool_name,
        "tool_args": dict(tool_args),
    }
    if not hooks.enabled:
        return HookOutcome()
    return await _collect_async(
        tuple(hooks.events.get(PRE_TOOL_USE, ())), payload, can_deny=True
    )


async def _run_async(
    argv: list[str], payload: dict[str, object], timeout: float
) -> tuple[int | None, str, str]:
    """Run one hook without blocking the event loop.

    Args:
        argv: The command to execute.
        payload: The JSON event object written to the hook's stdin.
        timeout: Seconds before the hook is killed and skipped.

    Returns:
        ``(returncode, stdout, stderr)``; returncode is None on timeout or
        failed start, which the caller treats as allow-and-continue.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        log.warning("hook failed to start: %s", argv[0], exc_info=True)
        return None, "", ""
    try:
        raw = json.dumps(payload).encode("utf-8")
        out, err = await asyncio.wait_for(proc.communicate(raw), timeout)
    except TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        logging.getLogger(__name__).error(
            "hook timed out after %ss: %s", timeout, argv[0]
        )
        return None, "", ""
    return (
        proc.returncode,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )


async def _collect_async(
    commands: tuple[object, ...],
    payload: dict[str, object],
    *,
    can_deny: bool = False,
) -> HookOutcome:
    """Run one event's commands without blocking the event loop.

    Args:
        commands: The configured commands for the event.
        payload: The JSON event object written to each hook's stdin.
        can_deny: Whether exit 2 blocks (only PreToolUse); lifecycle
            events observe rather than decide, so a denial there is logged.

    Returns:
        The combined outcome: the first denial wins, contexts concatenate.
    """
    from nova.settings import DEFAULT_HOOK_TIMEOUT as _default_timeout

    contexts: list[str] = []
    for entry in commands:
        command = getattr(entry, "command", "")
        timeout = getattr(entry, "timeout", _default_timeout)
        try:
            argv = _split_command(str(command))
        except ValueError:
            log.warning("hook command is empty; skipping")
            continue
        code, stdout, stderr = await _run_async(argv, payload, float(timeout))
        if code is None:
            continue
        deny, context = _parse_output(stdout)
        if context:
            contexts.append(context)
        if code == 2:
            reason = deny or (stderr.strip()[-500:] if stderr.strip() else "")
            if can_deny:
                return HookOutcome(
                    denied=True,
                    reason=reason or f"hook denied the call: {argv[0]}",
                    context="\n".join(contexts),
                )
            log.warning(
                "hook exited 2 outside PreToolUse; ignoring: %s%s",
                argv[0],
                f" ({deny})" if deny else "",
            )
        elif code != 0:
            detail = (stderr.strip()[-500:] if stderr.strip() else "").strip()
            log.warning(
                "hook exited %d; continuing: %s%s",
                code,
                argv[0],
                f": {detail}" if detail else "",
            )
    return HookOutcome(denied=False, context="\n".join(contexts))


async def run_stop_hooks(
    hooks: HooksSettings,
    *,
    session_id: str = "",
    messages_tail: list[dict[str, object]] | None = None,
) -> str:
    """Run Stop scripts when a turn ends; their context rides the next turn.

    Args:
        hooks: The parsed hooks configuration.
        session_id: The session whose turn ended.
        messages_tail: The most recent messages for the hook to read.

    Returns:
        The combined context; empty means no hook had anything to add.
    """
    payload: dict[str, object] = {
        "event": STOP,
        "session_id": session_id,
        "messages_tail": list(messages_tail or []),
    }
    if not hooks.enabled:
        return ""
    outcome = await _collect_async(tuple(hooks.events.get(STOP, ())), payload)
    return outcome.context


async def run_session_start_hooks(hooks: HooksSettings, *, session_id: str = "") -> str:
    """Run SessionStart scripts for a new session.

    Args:
        hooks: The parsed hooks configuration.
        session_id: The session that just started, "" when not yet assigned.

    Returns:
        The combined context for the session's opening.
    """
    payload: dict[str, object] = {
        "event": SESSION_START,
        "session_id": session_id,
    }
    if not hooks.enabled:
        return ""
    outcome = await _collect_async(tuple(hooks.events.get(SESSION_START, ())), payload)
    return outcome.context


#: Pending Stop notes, one per session. A hook runs at turn end but its
#: context belongs to the *next* turn, so the note waits here in between.
_STOP_NOTES: dict[str, str] = {}

#: One note per session, each note this long at most: a hook that dumps a
#: log file must not evict the conversation it annotates.
MAX_STOP_NOTE_CHARS = 4000

#: Sessions are small but unbounded over a server's lifetime; beyond this
#: the oldest note (a session that never started another turn) is dropped.
_MAX_STOP_NOTE_SESSIONS = 1000


def store_stop_note(session_id: str, context: str) -> None:
    """Keep a Stop hook's context for the session's next turn.

    Args:
        session_id: The session the note belongs to.
        context: The hook's combined context; empty stores nothing.
    """
    text = context.strip()
    if not session_id or not text:
        return
    _STOP_NOTES[session_id] = text[:MAX_STOP_NOTE_CHARS]
    while len(_STOP_NOTES) > _MAX_STOP_NOTE_SESSIONS:
        _STOP_NOTES.pop(next(iter(_STOP_NOTES)))


def take_stop_note(session_id: str) -> str:
    """Take the session's pending Stop note, consuming it exactly once.

    Args:
        session_id: The session starting a turn.

    Returns:
        The stored context, or "" when the last turn left none.
    """
    return _STOP_NOTES.pop(session_id, "") if session_id else ""


def discard_stop_note(session_id: str) -> None:
    """Drop a session's pending Stop note, e.g. when the session is deleted.

    Args:
        session_id: The session going away.
    """
    _STOP_NOTES.pop(session_id, None)
