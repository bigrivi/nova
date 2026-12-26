"""Process-wide settings cache, reload, and cache clearing."""

from __future__ import annotations

from nova.settings.settings import Settings

_settings_cache: Settings | None = None


def get_settings() -> Settings:
    """Process-wide settings, read from ``config.json`` on first use."""
    global _settings_cache
    if _settings_cache is None:
        _settings_cache = Settings.load_config()
    return _settings_cache


def _clear_settings_cache() -> None:
    global _settings_cache
    _settings_cache = None


# Fixtures and tests clear the cache between cases. The cache is explicit rather
# than ``lru_cache`` because a failed reload must leave the previous settings in
# place, which a decorator cannot express.
get_settings.cache_clear = _clear_settings_cache  # type: ignore[attr-defined]


def reload_settings(*, ensure: bool = True) -> Settings:
    """Re-read ``config.json``, keeping the last good settings when it fails.

    Args:
        ensure: Create the default file when it is missing. The server's
            mtime-driven reload passes False, because a process that already has
            providers loaded must not silently fall back to the empty defaults
            when someone moves the file away. Test fixtures and CLI entry points
            keep the default, which is what makes a fresh ``NOVA_HOME`` usable.

    Returns:
        The freshly read settings, which also become the process-wide value.

    Raises:
        FileNotFoundError: The file is absent and *ensure* is False; the previous
            settings stay in place.
        ValueError: The file is not valid JSON; the previous settings stay.
    """
    global _settings_cache
    refreshed = Settings.load_config(ensure=ensure)
    _settings_cache = refreshed
    return refreshed
