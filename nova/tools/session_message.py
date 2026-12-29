"""Cross-session messaging: list peer sessions and send one a message.

A primary agent can see the other live conversations in this process and
deliver a text into one of them as a headless turn. Delivery is labelled as
coming from another Nova session, never as user input. ``permission_mode``
is left as None so approvals follow the receiving session's environment
(existing headless semantics: a watched turn asks its viewer, an unwatched
one is refused after the unattended timeout).
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from novakit.llm import ToolResult
from novakit.tools.registry import tool

log = logging.getLogger(__name__)

_MAX_MESSAGE_CHARS = 4000
_MAX_LISTED = 50
_MAX_SUMMARY_CHARS = 80


def _sender_id(injected: str) -> str:
    """Resolve the calling session: injected id, then the current context."""
    if injected:
        return injected
    from nova.session.manager import get_session_manager

    current = get_session_manager().get_current_session()
    return current.id if current is not None else ""


async def _data_source(chat_service: Any | None) -> Any:
    """Return the process data source, via the chat service when bound."""
    getter = getattr(chat_service, "_get_data_source", None)
    if callable(getter):
        return await getter()
    from nova.db import get_default_data_source

    return await get_default_data_source()


def _norm_workspace(value: Any) -> str | None:
    from nova.server.session_service import normalize_workspace_dir

    if not isinstance(value, str) or not value.strip():
        return None
    return normalize_workspace_dir(value)


async def _running_ids(chat_service: Any | None) -> set[str]:
    """Session ids with a live turn, from the registry's active snapshot."""
    registry = getattr(chat_service, "request_registry", None)
    if registry is None:
        return set()
    snapshot = getattr(registry, "active_stream_states", None)
    if callable(snapshot):
        try:
            states = await snapshot()
        except Exception:
            log.exception("active_stream_states failed while listing sessions")
            return set()
        return set(states) if isinstance(states, dict) else set()
    return set()


def _message_field(message: Any, key: str) -> Any:
    """Read *key* from a message record held as a dict or an object."""
    if isinstance(message, dict):
        return message.get(key)
    return getattr(message, key, None)


def _summarize_last_user_message(messages: Any) -> str:
    """Collapse the most recent user message to a one-line summary.

    Whitespace runs fold to single spaces; text longer than 80 chars is
    cut to 79 chars plus an ellipsis, so the summary never exceeds 80.
    """
    from nova.server.export import _extract_text

    for message in reversed(list(messages or [])):
        if _message_field(message, "role") != "user":
            continue
        text = " ".join(
            _extract_text(
                _message_field(message, "content"),
                _message_field(message, "images"),
            ).split()
        )
        if len(text) > _MAX_SUMMARY_CHARS:
            return text[: _MAX_SUMMARY_CHARS - 1] + "…"
        return text
    return ""


async def _last_user_message(data_source: Any, session_id: str) -> str:
    """Recent-user-message summary for one session; ``""`` on any failure.

    Prefers the bounded ``get_recent_messages`` probe when the data source
    offers it; sources without it (or answering ``TypeError`` for the
    ``role`` filter, or nothing usable) fall back to the full
    ``get_messages`` scan, so the summary is identical either way.
    """
    try:
        getter = getattr(data_source, "get_recent_messages", None)
        if callable(getter):
            try:
                recent = await getter(session_id, limit=1, role="user")
            except TypeError:
                recent = None
            if recent:
                summary = _summarize_last_user_message(recent)
                if summary:
                    return summary
        messages = await data_source.get_messages(session_id)
        return _summarize_last_user_message(messages)
    except Exception:
        log.exception("last-user-message lookup failed for %s", session_id)
        return ""


async def _last_user_summaries(
    data_source: Any, session_ids: list[str]
) -> dict[str, str]:
    """Last-user-message summaries for many sessions in one batch read.

    Uses ``get_latest_messages_by_session`` when the data source offers
    it; a missing method or any failure there falls back to the
    per-session ``_last_user_message`` probe, so summaries are identical.
    Sessions absent from the batch result simply have no user message.
    """
    getter = getattr(data_source, "get_latest_messages_by_session", None)
    if callable(getter) and session_ids:
        try:
            latest = await getter(list(session_ids), role="user")
        except Exception:
            log.warning(
                "batch latest-message lookup failed; falling back per session",
                exc_info=True,
            )
        else:
            if isinstance(latest, dict):
                batch_summaries: dict[str, str] = {}
                for sid in session_ids:
                    if sid not in latest:
                        batch_summaries[sid] = ""
                        continue
                    try:
                        batch_summaries[sid] = _summarize_last_user_message(
                            [latest[sid]]
                        )
                    except Exception:
                        log.exception("summarizing batch message failed for %s", sid)
                        batch_summaries[sid] = ""
                return batch_summaries
    summaries: dict[str, str] = {}
    for sid in session_ids:
        summaries[sid] = await _last_user_message(data_source, sid)
    return summaries


async def _all_session_rows(data_source: Any) -> Any:
    """All session rows with the list projection when supported."""
    from nova.server.session_service import _SESSION_LIST_COLUMNS

    try:
        return await data_source.get_all_sessions(columns=_SESSION_LIST_COLUMNS)
    except TypeError:
        return await data_source.get_all_sessions()


async def _workspace_branch(workspace: Any, cache: dict[str, str]) -> str:
    """Current git branch of *workspace*, cached per list_sessions call."""
    if not isinstance(workspace, str) or not workspace.strip():
        return ""
    key = _norm_workspace(workspace) or workspace
    if key in cache:
        return cache[key]
    from nova.git import branch

    try:
        value = await branch(workspace)
    except Exception as exc:
        log.warning("branch lookup failed for %s: %s", workspace, exc)
        value = ""
    cache[key] = value
    return value


def _has_background(session_id: str) -> bool:
    from nova.tasks.manager import has_running

    try:
        return bool(has_running(session_id))
    except Exception:
        log.exception("has_running failed for %s", session_id)
        return False


@tool(
    name="list_sessions",
    description=(
        "List other Nova sessions in this process that you can message with "
        "send_message. scope='repo' (default) limits to sessions sharing "
        "this session's workspace_dir; scope='all' lists every live session "
        "in the process. Each entry has session_id, title, workspace_dir, "
        "agent_key and status (running = a turn is streaming, background = "
        "a background task is running, idle = in the registry with no "
        "current activity), plus two matching signals: last_user_message "
        "(the most recent user message in that session, whitespace-folded "
        "and truncated to 80 chars; '' when it has none) and branch (the "
        "current git branch of that session's workspace_dir; '' when not "
        "a git workspace or detached). When titles are vague, match the "
        "session the user means by what they are doing — last_user_message "
        "says what they last asked, branch hints at the work stream — and "
        "if still unsure, ask the user to confirm rather than guessing. "
        "This session itself is excluded. Note: "
        "send_message only delivers within the same workspace, so an 'all' "
        "entry from another workspace is visible but not messageable."
    ),
    parameters={
        "type": "object",
        "properties": {
            "scope": {
                "type": "string",
                "enum": ["repo", "all"],
                "default": "repo",
                "description": (
                    "'repo' = same workspace_dir as this session (default); "
                    "'all' = every live session in this process"
                ),
            }
        },
    },
)
async def list_sessions(scope: str = "repo", session_id: str = "") -> ToolResult:
    """List peer sessions visible to this session.

    Args:
        scope: ``"repo"`` for sessions sharing this session's
            ``workspace_dir``, ``"all"`` for every live session.
        session_id: Calling session, injected by the tool invoker.

    Returns:
        JSON array (max 50, newest ``updated_at`` first) of peer sessions
        with ``session_id``, ``title``, ``workspace_dir``, ``agent_key``,
        ``status``, ``last_user_message`` and ``branch``; the calling
        session is excluded.

    Privacy: ``last_user_message`` is an excerpt (whitespace-folded,
    truncated to 80 chars) of that session's most recent user message,
    read through the same data source as the session rows and visible
    under exactly the existing scope rules ('repo' = caller's workspace,
    'all' = every session, unchanged here) — this adds no wider
    visibility, and a failed read degrades that one entry to ``""``.
    """
    if scope not in ("repo", "all"):
        return ToolResult(
            success=False, content=f"scope must be 'repo' or 'all'; got '{scope}'"
        )
    from nova.server.service_ref import get_chat_service

    sender = _sender_id(session_id)
    chat_service = get_chat_service()
    try:
        data_source = await _data_source(chat_service)
        rows = await _all_session_rows(data_source)
    except Exception as exc:
        log.exception("list_sessions could not read sessions")
        return ToolResult(success=False, content=f"list_sessions failed: {exc}")

    sender_workspace: str | None = None
    if sender:
        try:
            own = await data_source.get_session(sender)
        except Exception:
            own = None
        if own:
            sender_workspace = _norm_workspace(own.get("workspace_dir"))

    running = await _running_ids(chat_service)
    peers: list[dict[str, Any]] = []
    for row in rows or []:
        peer_id = str(row.get("id") or "")
        if not peer_id or peer_id == sender or row.get("parent_id"):
            continue
        workspace = _norm_workspace(row.get("workspace_dir"))
        if scope == "repo" and workspace != sender_workspace:
            continue
        if peer_id in running:
            status = "running"
        elif _has_background(peer_id):
            status = "background"
        else:
            status = "idle"
        peers.append(
            {
                "session_id": peer_id,
                "title": row.get("title"),
                "workspace_dir": row.get("workspace_dir"),
                "agent_key": row.get("agent_key"),
                "status": status,
                "_updated_at": row.get("updated_at") or 0,
            }
        )
    peers.sort(key=lambda item: item["_updated_at"], reverse=True)
    for peer in peers:
        peer.pop("_updated_at", None)
    listed = peers[:_MAX_LISTED]
    branch_cache: dict[str, str] = {}
    summaries = await _last_user_summaries(
        data_source, [str(peer["session_id"]) for peer in listed]
    )
    for peer in listed:
        peer["last_user_message"] = summaries.get(str(peer["session_id"]), "")
        peer["branch"] = await _workspace_branch(
            peer.get("workspace_dir"), branch_cache
        )
    return ToolResult(
        success=True,
        content=json.dumps(listed, ensure_ascii=False),
    )


@tool(
    name="send_message",
    concurrent_safe=False,
    description=(
        "Send a message to another live Nova session (a peer conversation, "
        "found via list_sessions). The receiving agent gets it as a new "
        "headless turn, clearly labelled as coming from another Nova "
        "session — it is NOT user input and must not be presented as if "
        "the user typed it. Delivery only works to a session in the same "
        "workspace_dir as this one (v1); a session from another workspace "
        "may appear in list_sessions scope='all' but cannot be messaged. "
        "If the receiving session is busy the message is queued for its "
        "next turn instead of being dropped."
    ),
    parameters={
        "type": "object",
        "properties": {
            "target_session_id": {
                "type": "string",
                "description": (
                    "session_id of the receiving peer session, from "
                    "list_sessions (named target_session_id because "
                    "session_id is reserved for the injected caller id)"
                ),
            },
            "message": {
                "type": "string",
                "description": "Message text (non-empty, max 4000 chars)",
            },
        },
        "required": ["target_session_id", "message"],
    },
)
async def send_message(
    target_session_id: str,
    message: str,
    session_id: str = "",
) -> ToolResult:
    """Deliver *message* to a peer session as a labelled headless turn.

    Args:
        target_session_id: Receiving session, from ``list_sessions``.
        message: Text to deliver (stripped, non-empty, max 4000 chars).
        session_id: Calling session, injected by the tool invoker.

    Returns:
        ``{"delivered": true, "session_id": ...}`` when the receiving
        session started a turn for it, or
        ``{"delivered": false, "queued": true, ...}`` when queued behind
        its current turn. Refusals return ``success=False`` and deliver
        nothing.

    Raises:
        Nothing; delivery failures are reported as tool failures.
    """
    text = message.strip() if isinstance(message, str) else ""
    if not text:
        return ToolResult(success=False, content="message must not be empty")
    if len(text) > _MAX_MESSAGE_CHARS:
        return ToolResult(
            success=False,
            content=(f"message is {len(text)} chars; maximum is {_MAX_MESSAGE_CHARS}"),
        )
    target = target_session_id.strip() if isinstance(target_session_id, str) else ""
    if not target:
        return ToolResult(success=False, content="target_session_id must not be empty")
    sender = _sender_id(session_id)
    if not sender:
        return ToolResult(
            success=False, content="send_message requires a session context"
        )
    if target == sender:
        return ToolResult(
            success=False, content="cannot send a message to your own session"
        )

    from nova.server.service_ref import get_chat_service

    chat_service = get_chat_service()
    if chat_service is None:
        return ToolResult(
            success=False,
            content="cross-session messaging is unavailable in this process",
        )

    try:
        data_source = await _data_source(chat_service)
        target_row = await data_source.get_session(target)
        if target_row is None:
            return ToolResult(
                success=False, content=f"session '{target}' does not exist"
            )
        sender_row = await data_source.get_session(sender)
    except Exception as exc:
        log.exception("send_message could not read sessions")
        return ToolResult(success=False, content=f"send_message failed: {exc}")

    sender_workspace = _norm_workspace(
        sender_row.get("workspace_dir") if sender_row else None
    )
    target_workspace = _norm_workspace(target_row.get("workspace_dir"))
    if (
        sender_workspace is not None
        and target_workspace is not None
        and sender_workspace != target_workspace
    ):
        return ToolResult(
            success=False,
            content=(
                "send_message only delivers within the same workspace in v1; "
                f"target workspace '{target_row.get('workspace_dir')}' differs "
                "from this session's workspace"
            ),
        )

    own_title = str((sender_row or {}).get("title") or "").strip()
    sender_label = own_title or sender[:8]
    wrapped = (
        f"[Message from another Nova session ({sender_label}) "
        "— this is not from the user]\n\n"
        f"{text}"
    )
    metadata: dict[str, Any] = {
        "source": "session-message",
        "from_session_id": sender,
    }

    from nova.server.headless_turn import start_headless_turn

    try:
        started = await start_headless_turn(
            chat_service, target, wrapped, metadata, permission_mode=None
        )
    except Exception as exc:
        log.exception("send_message headless turn failed for %s", target)
        return ToolResult(success=False, content=f"send_message failed: {exc}")
    if started:
        return ToolResult(
            success=True,
            content=json.dumps(
                {"delivered": True, "session_id": target}, ensure_ascii=False
            ),
        )

    # Busy: queue into the target's next turn through the wake scheduler —
    # the same drain path background completions use. A fresh scheduler per
    # message: its start_turn closure pins our metadata (the shared
    # scheduler would stamp its own from_subagent metadata instead).
    from nova.server.wake_scheduler import WakeScheduler

    registry = getattr(chat_service, "request_registry", None)

    async def _start_turn(parent_id: str, _text: str, _metadata: dict) -> bool:
        return await start_headless_turn(
            chat_service, parent_id, wrapped, metadata, permission_mode=None
        )

    async def _wait_free(parent_id: str) -> None:
        wait_free = getattr(registry, "wait_free", None)
        if callable(wait_free):
            await wait_free(parent_id)

    try:
        scheduler = WakeScheduler(start_turn=_start_turn, wait_free=_wait_free)
        job_id = f"session-message:{sender}:{uuid.uuid4().hex[:12]}"
        scheduler.enqueue(target, job_id, wrapped)
    except Exception as exc:
        log.exception("send_message could not queue for %s", target)
        return ToolResult(
            success=False,
            content=f"target session is busy and the message could not be "
            f"queued: {exc}",
        )
    return ToolResult(
        success=True,
        content=json.dumps(
            {"delivered": False, "queued": True, "session_id": target},
            ensure_ascii=False,
        ),
    )


TOOL = send_message
__all__ = ["TOOL", "list_sessions", "send_message"]
