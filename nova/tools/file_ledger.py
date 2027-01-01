"""Process-global read/write ledger plus atomic text writes for file tools.

The ledger remembers, per resolved path, the hash of the bytes a tool last
read or wrote, and whether that read covered the whole file. ``write`` uses
it to refuse blind overwrites of existing files and overwrites of files
that changed on disk since they were read; ``edit`` (which re-reads under
the per-path lock) only refuses the stale case.

Tool signatures carry no session id, so the ledger is keyed by resolved
path only -- a known shortcut: two sessions sharing one process share one
ledger. Per-session ledgers would need session plumbing through every
tool signature and are out of scope here.
"""

from __future__ import annotations

import hashlib
import os
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

#: Files larger than this skip ledger judgement entirely.
#: shortcut: hashing multi-megabyte texts on every write costs more than
#: the guard is worth at that scale; raise the cap if large-file writes
#: become a common overwrite target.
MAX_LEDGER_BYTES = 50 * 1024 * 1024

_ledger: dict[Path, LedgerEntry] = {}


@dataclass(frozen=True)
class LedgerEntry:
    """What the tools last saw at one path.

    Args:
        sha256: Hex digest of the content bytes.
        size: Content length in bytes.
        complete: Whether the content is the whole file (a full read, or a
            write produced by a tool), not a windowed slice.
    """

    sha256: str
    size: int
    complete: bool


def _key(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


def _entry(data: bytes, complete: bool) -> LedgerEntry:
    return LedgerEntry(
        sha256=hashlib.sha256(data).hexdigest(), size=len(data), complete=complete
    )


def record_read(path: Path, data: bytes, *, complete: bool) -> None:
    """Record bytes a ``read`` just returned for ``path``.

    A windowed read never downgrades an existing complete entry for the
    same bytes: seeing part of a file the ledger already vouches for in
    full says nothing new.

    Args:
        path: File that was read.
        data: Raw file bytes (not the decoded, line-numbered rendering).
        complete: True only for a whole-file read.

    Returns:
        None.
    """
    if len(data) > MAX_LEDGER_BYTES:
        return
    key = _key(path)
    entry = _entry(data, complete)
    existing = _ledger.get(key)
    if (
        not complete
        and existing is not None
        and existing.complete
        and existing.sha256 == entry.sha256
    ):
        return
    _ledger[key] = entry


def record_write(path: Path, data: bytes) -> None:
    """Record bytes a tool just wrote to ``path`` (always complete).

    Args:
        path: File that was written.
        data: Exact bytes now on disk.

    Returns:
        None.
    """
    if len(data) > MAX_LEDGER_BYTES:
        return
    _ledger[_key(path)] = _entry(data, True)


def ledger_entry(path: Path) -> LedgerEntry | None:
    """Return the ledger entry for ``path``, or None if never recorded.

    Args:
        path: Resolved or unresolved file path.

    Returns:
        The stored entry, or None.
    """
    return _ledger.get(_key(path))


def clear_for_tests() -> None:
    """Drop every ledger entry. Test isolation only.

    Returns:
        None.
    """
    _ledger.clear()


def _current_entry(path: Path) -> LedgerEntry | None:
    """Hash the bytes currently at ``path``.

    Args:
        path: File to hash.

    Returns:
        An entry (``complete`` always True here -- it is only compared by
        hash), or None when the file is missing or over the size cap.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > MAX_LEDGER_BYTES:
        return None
    return _entry(data, True)


def _stale_error(path: Path) -> str:
    return (
        f"Refusing to write {path}: the file changed on disk since it was "
        "last read. Re-read it with the read tool, then retry."
    )


def _check_overwrite_entry(path: Path, current: LedgerEntry) -> str | None:
    entry = _ledger.get(_key(path))
    if entry is not None and entry.sha256 != current.sha256:
        return _stale_error(path)
    if entry is None or not entry.complete:
        return (
            f"Refusing to overwrite {path} without reading it first. "
            "Read the whole file with the read tool, then retry the write."
        )
    return None


def check_overwrite(path: Path) -> str | None:
    """Decide whether ``write`` may overwrite ``path``.

    Args:
        path: Existing file ``write`` is about to overwrite.

    Returns:
        None when the overwrite may proceed (missing file, oversized file,
        or a complete read whose hash still matches), else an error
        message naming the next step.
    """
    if not path.exists():
        return None
    try:
        if path.stat().st_size > MAX_LEDGER_BYTES:
            return None
    except OSError:
        return None
    current = _current_entry(path)
    if current is None:
        return None
    return _check_overwrite_entry(path, current)


def check_overwrite_bytes(path: Path, data: bytes) -> str | None:
    """Decide whether ``write`` may overwrite a host-provided file.

    Args:
        path: File the host bridge is about to overwrite.
        data: Complete current contents read from the host.

    Returns:
        None when the overwrite may proceed, else an error message.
    """
    if len(data) > MAX_LEDGER_BYTES:
        return None
    return _check_overwrite_entry(path, _entry(data, True))


def check_stale(path: Path) -> str | None:
    """Decide whether ``edit`` may proceed on ``path``.

    ``edit`` re-reads the file under its lock and matches ``oldString``
    exactly, so an uncleared ledger is fine; only a file that changed
    since the ledger recorded it is refused.

    Args:
        path: File ``edit`` is about to modify.

    Returns:
        None when the edit may proceed, else a stale error message.
    """
    entry = _ledger.get(_key(path))
    if entry is None:
        return None
    current = _current_entry(path)
    if current is None:
        return None
    if entry.sha256 != current.sha256:
        return _stale_error(path)
    return None


def check_stale_bytes(path: Path, data: bytes) -> str | None:
    """Decide whether ``edit`` may proceed on a host-provided file.

    Args:
        path: File ``edit`` is about to change.
        data: Complete current contents read from the host.

    Returns:
        None when the edit may proceed, else a stale error message.
    """
    entry = _ledger.get(_key(path))
    if entry is None:
        return None
    if entry.sha256 != _entry(data, True).sha256:
        return _stale_error(path)
    return None


def atomic_write_text(path: Path, content: str, *, encoding: str = "utf-8") -> None:
    """Write ``content`` to ``path`` via a same-directory temp file.

    The full content goes to ``<name>.nova-tmp-<uuid4hex>`` in the same
    directory, an existing file's mode is copied onto it, and
    ``os.replace`` swaps it in atomically -- a crash mid-write leaves the
    old file intact, never a truncated one. No fsync: rename atomicity is
    the guarantee here, not durability across power loss.

    Args:
        path: Destination file.
        content: Text to write.
        encoding: Text encoding for the on-disk bytes.

    Raises:
        OSError: Propagated unchanged (e.g. missing parent directory);
            the temp file is removed first.
    """
    tmp = path.parent / f"{path.name}.nova-tmp-{uuid.uuid4().hex}"
    try:
        with open(tmp, "wb") as handle:
            handle.write(content.encode(encoding))
            handle.flush()
        if path.exists():
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


__all__ = [
    "MAX_LEDGER_BYTES",
    "LedgerEntry",
    "atomic_write_text",
    "check_overwrite",
    "check_overwrite_bytes",
    "check_stale",
    "check_stale_bytes",
    "clear_for_tests",
    "ledger_entry",
    "record_read",
    "record_write",
]
