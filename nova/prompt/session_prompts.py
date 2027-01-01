"""Session-scoped system prompt overrides supplied by ACP clients."""

from __future__ import annotations

SessionPrompt = tuple[str, str]

_sessions: dict[str, SessionPrompt] = {}


def set_session_system_prompt(session_id: str, mode: str, text: str) -> None:
    """Install a session system prompt and invalidate its cached prompt."""
    _sessions[session_id] = (mode, text)
    _forget_cached_prompt(session_id)


def clear_session_system_prompt(session_id: str) -> None:
    """Remove a session system prompt and invalidate its cached prompt."""
    if _sessions.pop(session_id, None) is not None:
        _forget_cached_prompt(session_id)


def get_session_system_prompt(session_id: str) -> SessionPrompt | None:
    """Return ``(mode, text)`` for a session, or None."""
    return _sessions.get(session_id)


def shutdown_session_system_prompts() -> None:
    """Drop every session system prompt."""
    session_ids = list(_sessions)
    _sessions.clear()
    for session_id in session_ids:
        _forget_cached_prompt(session_id)


def _forget_cached_prompt(session_id: str) -> None:
    from nova.prompt.session_cache import forget_session

    forget_session(session_id)
