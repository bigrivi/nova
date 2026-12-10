"""Process-wide handle on the ChatService, for code without a Request.

The executors and some tools run outside any request (background task loop),
so they cannot take the service as an argument. ``build_context`` binds the
provider once; every other reader asks ``get_chat_service`` each time instead
of caching, so a settings reload or a test rebind is visible immediately.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_provider: Callable[[], Any] | None = None


def set_chat_service_provider(provider: Callable[[], Any] | None) -> None:
    """Point readers at the process ChatService (or unbind with None)."""
    global _provider
    _provider = provider


def get_chat_service() -> Any | None:
    """Return the bound ChatService, or None when nothing is bound."""
    provider = _provider
    return provider() if provider is not None else None
