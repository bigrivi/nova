"""Process-local per-path locks for concurrent file-mutating tools."""

from __future__ import annotations

import asyncio
from pathlib import Path

_locks: dict[Path, asyncio.Lock] = {}


def path_lock(path: Path) -> asyncio.Lock:
    """Return the shared lock for one resolved file path.

    Args:
        path: File path about to be read-modify-written.

    Returns:
        The lock shared by every caller targeting the same resolved path.
    """
    key = path.expanduser().resolve(strict=False)
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


__all__ = ["path_lock"]
