"""Plugin routes: contributions descriptors for enabled plugins."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from fastapi import APIRouter, Request

log = logging.getLogger(__name__)

router = APIRouter()


def _resolve_manager(request: Request) -> Any:
    """The plugin manager for this app, resolved per request via
    ``app.state.context`` (a ``plugin_manager`` attribute on the context
    wins; the process-wide shared manager is the fallback). Returns None
    when the app has no context at all."""
    state = getattr(request.app, "state", None)
    context = getattr(state, "context", None)
    if context is None:
        return None
    manager = getattr(context, "plugin_manager", None)
    if manager is None and callable(getattr(context, "contributions", None)):
        manager = context
    if manager is None:
        from nova.plugins.manager import get_shared

        manager = get_shared()
    return manager


@router.get("/api/plugins/contributions")
async def list_plugin_contributions(request: Request) -> dict[str, object]:
    """UI panel descriptors from enabled plugins; sensitive settings are
    never served (descriptors only)."""
    manager = _resolve_manager(request)
    if manager is None:
        return {"items": []}
    ensure = getattr(manager, "ensure_plugins_loaded", None)
    if callable(ensure):
        try:
            pending = ensure()
            if inspect.isawaitable(pending):
                await pending
        except Exception:
            log.warning("Plugin loading failed before contributions", exc_info=True)
    contributions = getattr(manager, "contributions", None)
    if not callable(contributions):
        return {"items": []}
    try:
        items = contributions()
        if inspect.isawaitable(items):
            items = await items
    except Exception:
        log.warning("Plugin contributions() failed", exc_info=True)
        return {"items": []}
    return {"items": list(items)}
