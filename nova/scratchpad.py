"""Per-session scratchpad: a throwaway working directory shared by a turn.

The directory lives outside the workspace (system temp by default) so file
tools can use it without an approval prompt, and it is keyed by session id
so sub-agents of one conversation share the parent's files. Everything here
is fail-open: a failure logs a warning and degrades to "no scratchpad"
rather than failing the turn.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import time
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nova.settings import ScratchpadSettings

log = logging.getLogger(__name__)

_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_-]+")
_SWEEP_INTERVAL_SECONDS = 3600.0
_last_sweep_epoch = 0.0

#: Absolute path of the active turn's scratchpad, mirroring
#: :mod:`nova.tools.workspace_context`: one ContextVar per task, set at turn
#: entry. Unlike the workspace var it stores the resolved directory (the
#: shell only needs the path), derived from the owning session id.
current_scratchpad: ContextVar[str | None] = ContextVar(
    "current_scratchpad", default=None
)


def _scratchpad_settings() -> ScratchpadSettings | None:
    """Return the configured scratchpad settings, or None on any failure.

    Resolved lazily so a broken config degrades to "enabled with defaults"
    (the fail-open contract of this module) instead of breaking the turn.
    """
    try:
        from nova.settings import get_settings

        return getattr(get_settings(), "scratchpad", None)
    except Exception:
        log.warning("scratchpad settings unavailable; using defaults", exc_info=True)
        return None


def scratchpad_base() -> Path:
    """Return the scratchpad root: ``NOVA_SCRATCHPAD_BASE`` or the temp dir.

    Returns:
        The base directory scratchpads are created under.
    """
    override = os.environ.get("NOVA_SCRATCHPAD_BASE", "").strip()
    if override:
        return Path(override).expanduser()
    return Path(tempfile.gettempdir()) / "nova-scratchpad"


def scratchpad_dir(session_id: str) -> Path | None:
    """Return ``base/<session_id>`` for a clean session id, else None.

    Only ``[A-Za-z0-9_-]`` is accepted, so a crafted id (``../x``) can never
    escape the base; anything else is rejected rather than hashed, keeping
    the path in prompts predictable.

    Args:
        session_id: Session owning the scratchpad.

    Returns:
        The scratchpad path, or None for an empty/illegal session id.
    """
    if not session_id or not _SESSION_ID_RE.fullmatch(session_id):
        return None
    return scratchpad_base() / session_id


def ensure_scratchpad(session_id: str) -> Path | None:
    """Create the session's scratchpad (and opportunistically sweep old ones).

    Args:
        session_id: Session owning the scratchpad.

    Returns:
        The scratchpad path, or None when disabled or it cannot be provided.
    """
    settings = _scratchpad_settings()
    if settings is not None and not settings.enabled:
        return None
    directory = scratchpad_dir(session_id)
    if directory is None:
        return None
    try:
        _maybe_sweep(session_id)
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        log.warning("scratchpad unavailable for session %s", session_id, exc_info=True)
        return None
    return directory


def scratchpad_usage_bytes(session_id: str) -> int:
    """Sum the byte size of every file under a session's scratchpad.

    Args:
        session_id: Session owning the scratchpad.

    Returns:
        Total bytes on disk, or 0 when there is no scratchpad or it cannot
        be walked.
    """
    directory = scratchpad_dir(session_id)
    if directory is None:
        return 0
    total = 0
    try:
        for root, _dirs, files in os.walk(directory):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def _format_bytes(total: int) -> str:
    """Render *total* as ``12.3 MB`` (binary units, one decimal past bytes)."""
    if total < 1024:
        return f"{total} bytes"
    value = float(total)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
    return f"{total} bytes"  # unreachable; keeps the type checker honest


def _warn_if_over_capacity(session_id: str) -> None:
    """Warn once when a scratchpad grows past the configured soft threshold.

    Soft only: shell writes bypass every tool-level cap, so a hard limit
    would mislead rather than bound usage.
    """
    settings = _scratchpad_settings()
    if settings is None or settings.warn_bytes <= 0:
        return
    usage = scratchpad_usage_bytes(session_id)
    if usage > settings.warn_bytes:
        log.warning(
            "scratchpad for session %s is %s, over the %s soft warning "
            "threshold; consider cleaning it up",
            session_id,
            _format_bytes(usage),
            _format_bytes(settings.warn_bytes),
        )


def delete_scratchpad(session_id: str) -> None:
    """Remove a session's scratchpad tree, if any.

    Args:
        session_id: Session whose scratchpad should be deleted.
    """
    directory = scratchpad_dir(session_id)
    if directory is None:
        return
    try:
        shutil.rmtree(directory, ignore_errors=True)
    except OSError:
        log.warning("scratchpad delete failed for session %s", session_id, exc_info=True)


def sweep_old_scratchpads(max_age_days: int = 30) -> int:
    """Delete scratchpad directories older than *max_age_days* by mtime.

    Args:
        max_age_days: Age threshold in days.

    Returns:
        How many scratchpad directories were removed.
    """
    base = scratchpad_base()
    try:
        children = list(base.iterdir())
    except OSError:
        return 0
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for child in children:
        try:
            if not child.is_dir() or child.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(child, ignore_errors=True)
            if not child.exists():
                removed += 1
        except OSError:
            log.warning("scratchpad sweep skipped %s", child, exc_info=True)
    return removed


def _maybe_sweep(session_id: str) -> None:
    """Sweep (and check this session's size) at most once per hour per process."""
    global _last_sweep_epoch
    now = time.time()
    if now - _last_sweep_epoch < _SWEEP_INTERVAL_SECONDS:
        return
    _last_sweep_epoch = now
    sweep_old_scratchpads()
    _warn_if_over_capacity(session_id)


def scratchpad_manifest(session_id: str, max_entries: int = 20) -> str:
    """List a scratchpad's direct children as ``name (bytes)`` lines.

    Args:
        session_id: Session owning the scratchpad.
        max_entries: Maximum entries to list, in name order.

    Returns:
        Manifest text ending with a ``- total:`` line, or "" when the
        scratchpad is disabled, missing, or empty.
    """
    settings = _scratchpad_settings()
    if settings is not None and not settings.enabled:
        return ""
    directory = scratchpad_dir(session_id)
    if directory is None:
        return ""
    try:
        children = sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError:
        return ""
    lines: list[str] = []
    for child in children[:max_entries]:
        try:
            if child.is_dir():
                lines.append(f"- {child.name} <dir>")
            else:
                lines.append(f"- {child.name} ({child.stat().st_size} bytes)")
        except OSError:
            continue
    usage = scratchpad_usage_bytes(session_id)
    if usage > 0:
        lines.append(f"- total: {_format_bytes(usage)}")
    return "\n".join(lines)


def set_current_scratchpad(session_id: str | None) -> str | None:
    """Point the turn's scratchpad at *session_id*'s directory.

    Args:
        session_id: Owning session id, or None to clear.

    Returns:
        The absolute scratchpad path now in effect, or None.
    """
    if not session_id:
        current_scratchpad.set(None)
        return None
    directory = scratchpad_dir(session_id)
    value = str(directory) if directory is not None else None
    current_scratchpad.set(value)
    return value


def get_current_scratchpad() -> str | None:
    """Return the active turn's scratchpad path, or None.

    Returns:
        Absolute scratchpad path for this task, or None.
    """
    return current_scratchpad.get()


def scratchpad_env() -> dict[str, str]:
    """Return the shell env entry for the active scratchpad, if any.

    Returns:
        ``{"NOVA_SCRATCHPAD": path}`` or an empty dict.
    """
    path = get_current_scratchpad()
    return {"NOVA_SCRATCHPAD": path} if path else {}
