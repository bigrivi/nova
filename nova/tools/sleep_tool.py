"""Sleep tool: pause the turn for a bounded interval instead of busy-waiting.

A single call sleeps at most ``MAX_SLEEP_SECONDS``; a longer request reports
the unslept remainder in ``remaining_seconds`` rather than silently
truncating, so the model can call again knowingly.

``wake_on_input`` polls the ChatService steer inbox (queued user input) via
the process-wide service reference. Limitation: that signal is only
reachable when a ChatService is bound (the server process); in processes
without one, ``_has_queued_input`` always returns False and sleep simply
runs to its full duration -- it never pretends an input woke it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta

from novakit.llm import ToolResult
from novakit.tools.registry import tool

log = logging.getLogger(__name__)

MAX_SLEEP_SECONDS = 600.0
_POLL_INTERVAL_SECONDS = 0.25
_TIME_ONLY_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def _has_queued_input(session_id: str) -> bool:
    """Whether a queued user steer waits for *session_id*.

    Reads ``ChatService.steer_inbox.has_pending`` through the process-wide
    service reference. Returns False when no chat service is bound (see the
    module docstring for that limitation) or the lookup fails.
    """
    try:
        from nova.server.service_ref import get_chat_service

        chat_service = get_chat_service()
        if chat_service is None:
            return False
        inbox = getattr(chat_service, "steer_inbox", None)
        return bool(inbox is not None and inbox.has_pending(session_id))
    except Exception:
        log.debug("Queued-input lookup failed for %s", session_id, exc_info=True)
        return False


def _seconds_until(until: str, now: datetime | None = None) -> float:
    """Seconds from *now* until the next occurrence described by *until*.

    ``HH:MM[:SS]`` names the next occurrence of that wall-clock time (a time
    already past today rolls to tomorrow). A full ISO-8601 datetime is taken
    literally; one already past is due now (0 seconds).

    Args:
        until: ``HH:MM[:SS]`` or an ISO-8601 datetime string.
        now: Reference instant; defaults to local now. Injectable for tests.

    Returns:
        Non-negative seconds until the target.

    Raises:
        ValueError: When *until* is neither a valid time nor ISO-8601.
    """
    text = until.strip()
    reference = now or datetime.now().astimezone()
    match = _TIME_ONLY_RE.match(text)
    if match:
        try:
            candidate = reference.replace(
                hour=int(match.group(1)),
                minute=int(match.group(2)),
                second=int(match.group(3) or 0),
                microsecond=0,
            )
        except ValueError as exc:
            raise ValueError(f"invalid time of day: {until!r}") from exc
        if candidate <= reference:
            candidate += timedelta(days=1)
        return (candidate - reference).total_seconds()
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        target = datetime.fromisoformat(iso)
    except ValueError as exc:
        raise ValueError(f"invalid until value: {until!r}") from exc
    if target.tzinfo is not None:
        return max(0.0, (target - reference.astimezone(target.tzinfo)).total_seconds())
    return max(0.0, (target - reference.replace(tzinfo=None)).total_seconds())


@tool(
    name="sleep",
    description=(
        "Sleep for a bounded interval (at most 600s per call) instead of "
        "polling. Pass seconds or until (ISO-8601, or HH:MM[:SS] for the "
        "next occurrence of that time), not both. A request past the cap "
        "sleeps the maximum and reports the remainder. With wake_on_input "
        "(default) the sleep ends early if the user queues a message."
    ),
    parameters={
        "type": "object",
        "properties": {
            "seconds": {"type": "number", "minimum": 0},
            "until": {"type": "string"},
            "wake_on_input": {"type": "boolean", "default": True},
            "reason": {"type": "string", "default": ""},
        },
    },
)
async def sleep(
    seconds: float | None = None,
    until: str | None = None,
    wake_on_input: bool = True,
    reason: str = "",
    session_id: str = "",
) -> ToolResult:
    """Sleep for the requested interval, capped at ``MAX_SLEEP_SECONDS``.

    Args:
        seconds: Duration to sleep. Mutually exclusive with *until*.
        until: Wake target as ISO-8601 or ``HH:MM[:SS]`` (next occurrence).
        wake_on_input: End early when the user queues input for this session.
        reason: Why the model is sleeping; accepted for the transcript.
        session_id: Current session, injected by the tool invoker.

    Returns:
        JSON ``{slept_seconds, remaining_seconds, woke_by}`` where
        ``woke_by`` is "elapsed", "input", or "capped" (the 600s cap was
        hit and time remains). Cancellation (Esc) propagates as usual.
    """
    if seconds is not None and until is not None:
        return ToolResult(success=False, content="Pass only one of seconds and until.")
    if seconds is None and until is None:
        return ToolResult(success=False, content="Pass one of seconds or until.")
    if seconds is not None:
        if seconds < 0:
            return ToolResult(success=False, content="seconds must be >= 0")
        requested = float(seconds)
    else:
        assert until is not None
        try:
            requested = _seconds_until(until)
        except ValueError as exc:
            return ToolResult(success=False, content=str(exc))

    capped = requested > MAX_SLEEP_SECONDS
    duration = min(requested, MAX_SLEEP_SECONDS)
    loop = asyncio.get_running_loop()
    started = loop.time()
    woke_by = "elapsed"
    while True:
        remaining = duration - (loop.time() - started)
        if remaining <= 0:
            break
        if wake_on_input and _has_queued_input(session_id):
            woke_by = "input"
            break
        await asyncio.sleep(
            min(_POLL_INTERVAL_SECONDS, remaining) if wake_on_input else remaining
        )

    slept = min(duration, loop.time() - started)
    if capped and woke_by == "elapsed":
        woke_by = "capped"
    return ToolResult(
        success=True,
        content=json.dumps(
            {
                "slept_seconds": round(slept, 3),
                "remaining_seconds": round(max(0.0, requested - slept), 3),
                "woke_by": woke_by,
            },
            ensure_ascii=False,
        ),
    )


TOOL = sleep
