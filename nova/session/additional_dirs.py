"""Session-scoped additional workspace directories."""

from __future__ import annotations

from pathlib import Path

_session_dirs: dict[str, tuple[str, ...]] = {}


def set_session_additional_directories(
    session_id: str, directories: list[str] | tuple[str, ...]
) -> None:
    """Store normalized additional directories for one session."""
    normalized = tuple(
        str(Path(item).expanduser().resolve(strict=False)) for item in directories
    )
    if normalized:
        _session_dirs[session_id] = normalized
    else:
        _session_dirs.pop(session_id, None)
    _forget_cached_prompt(session_id)


def clear_session_additional_directories(session_id: str) -> None:
    """Remove a session's additional directories."""
    if _session_dirs.pop(session_id, None) is not None:
        _forget_cached_prompt(session_id)


def get_session_additional_directories(session_id: str) -> tuple[str, ...]:
    """Return normalized additional directories for a session."""
    return _session_dirs.get(session_id, ())


def shutdown_session_additional_directories() -> None:
    """Drop every session's additional directory registration."""
    session_ids = list(_session_dirs)
    _session_dirs.clear()
    for session_id in session_ids:
        _forget_cached_prompt(session_id)


def _forget_cached_prompt(session_id: str) -> None:
    from nova.prompt.session_cache import forget_session

    forget_session(session_id)
