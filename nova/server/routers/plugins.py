"""Plugin routes: contributions descriptors for enabled plugins."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger(__name__)

_PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]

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


@router.api_route("/api/plugins/{plugin_id}/{path:path}", methods=_PROXY_METHODS)
async def plugin_route_proxy(request: Request, plugin_id: str, path: str) -> Any:
    """Dispatch to a plugin-registered route under ``/api/plugins/<id>/``.

    Registered after the contributions route above so that exact path wins
    over the proxy. The handler's return value is passed through as JSON;
    handler failures surface as a bare 500 with no traceback detail.
    """
    manager = _resolve_manager(request)
    if manager is None:
        return JSONResponse({"detail": "plugin route not found"}, status_code=404)
    ensure = getattr(manager, "ensure_plugins_loaded", None)
    if callable(ensure):
        try:
            pending = ensure()
            if inspect.isawaitable(pending):
                await pending
        except Exception:
            log.warning("Plugin loading failed before route proxy", exc_info=True)
    routes_fn = getattr(manager, "routes", None)
    wanted_path = "/" + path
    handler: Any = None
    if callable(routes_fn):
        try:
            entries = routes_fn()
            if inspect.isawaitable(entries):
                entries = await entries
        except Exception:
            log.warning("Plugin routes() failed", exc_info=True)
            entries = []
        for entry in entries or []:
            if (
                entry.get("plugin") == plugin_id
                and str(entry.get("method", "")).upper() == request.method
                and entry.get("path") == wanted_path
            ):
                handler = entry.get("handler")
                break
    if handler is None or not callable(handler):
        return JSONResponse(
            {
                "detail": (
                    f"no plugin route for {request.method} {wanted_path} "
                    f"on plugin {plugin_id!r}"
                )
            },
            status_code=404,
        )
    try:
        try:
            result = handler(request)
        except TypeError:
            result = handler()
        if inspect.isawaitable(result):
            result = await result
    except Exception:
        log.warning(
            "Plugin %s route %s %s failed",
            plugin_id,
            request.method,
            wanted_path,
            exc_info=True,
        )
        return JSONResponse({"detail": "plugin handler failed"}, status_code=500)
    return result
