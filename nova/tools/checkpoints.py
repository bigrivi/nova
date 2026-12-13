"""Nova-owned checkpoint root over novakit's portable checkpoint engine."""

from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path

from novakit.checkpoints import (
    ENTRIES_FILENAME,
    MAX_CHECKPOINTS_PER_SESSION,
    MAX_SNAPSHOT_BYTES,
    META_FILENAME,
    CheckpointStore,
    TurnRecorder,
)


def checkpoint_root() -> Path:
    """Return Nova's user-owned checkpoint directory."""
    from nova.tools.permissions import nova_home

    return nova_home() / "checkpoints"


_store = CheckpointStore(checkpoint_root)


#: Per-turn file writes seen by Nova's own tools. The checkpoint store keeps
#: only the pre-image plus a hash of the new text, so the learning loop reads
#: its `(path, old, new)` signal here instead. Context-local: `begin_turn`,
#: the tool calls, and the end-of-request drain all run in one task, while a
#: concurrent session is another task and a sub-agent is a child context --
#: so neither can see nor clear this turn's entries. Drained at request end
#: by `AgentBackground.schedule_request_learning`; a fresh `begin_turn`
#: drops leftovers from turns that never drained (e.g. max-iterations
#: aborts). Outside a turn the value is None and writes are not buffered.
_pending_edits: ContextVar[list[tuple[str, str | None, str]] | None] = (
    ContextVar("nova-pending-edits", default=None)
)

#: Bounds for the buffer: full file texts ride here, so cap both dimensions.
MAX_PENDING_EDITS = 20
MAX_EDIT_TEXT_CHARS = 4000


def _clip(text: str, limit: int = MAX_EDIT_TEXT_CHARS) -> str:
    """Return *text* truncated to *limit* characters.

    Args:
        text: Text to bound.
        limit: Maximum characters to keep.

    Returns:
        The original text when short, else its leading slice.
    """
    return text[:limit] if len(text) > limit else text


def begin_turn(
    session_id: str,
    checkpoint_id: str,
    label: str,
    workspace: str | None,
) -> TurnRecorder | None:
    """Start checkpoint capture under Nova's configured home.

    Args:
        session_id: Owning session identifier.
        checkpoint_id: User message identifier used as the rewind point.
        label: Human-readable turn label.
        workspace: Workspace boundary used during restore.

    Returns:
        The active recorder, or None when identifiers are missing.
    """
    _pending_edits.set([])
    return _store.begin_turn(session_id, checkpoint_id, label, workspace)


def current_recorder() -> TurnRecorder | None:
    """Return the checkpoint recorder for the current Nova task."""
    return _store.current_recorder()


def record_write(path: Path, old_text: str | None, new_text: str) -> None:
    """Record a pre-image before a Nova tool writes a file.

    Args:
        path: File the tool is about to write.
        old_text: Previous text, or None when the file did not exist.
        new_text: New text used for the post-image hash.
    """
    _store.record_write(path, old_text, new_text)
    pending = _pending_edits.get()
    if pending is not None and len(pending) < MAX_PENDING_EDITS:
        pending.append(
            (
                str(path),
                _clip(old_text) if old_text is not None else None,
                _clip(new_text),
            )
        )


def take_pending_edits() -> list[tuple[str, str | None, str]]:
    """Drain this turn's buffered writes, oldest first.

    Each entry is `(path, old_text, new_text)` with `old_text` None for new
    files. The buffer is replaced whether or not the caller uses the entries,
    so one turn's writes never leak into the next. Outside a turn the buffer
    is absent and the result is empty.

    Returns:
        The buffered writes in recording order.
    """
    edits = list(_pending_edits.get() or [])
    _pending_edits.set(None)
    return edits


def prune_session(session_id: str) -> None:
    """Prune old checkpoints for a Nova session.

    Args:
        session_id: Session whose old checkpoints should be removed.
    """
    _store.prune_session(session_id)


def remove_session(session_id: str) -> None:
    """Remove every checkpoint owned by a Nova session.

    Args:
        session_id: Session whose checkpoint directory should be removed.
    """
    _store.remove_session(session_id)


__all__ = [
    "ENTRIES_FILENAME",
    "MAX_CHECKPOINTS_PER_SESSION",
    "MAX_SNAPSHOT_BYTES",
    "META_FILENAME",
    "begin_turn",
    "checkpoint_root",
    "current_recorder",
    "prune_session",
    "record_write",
    "remove_session",
    "take_pending_edits",
]
