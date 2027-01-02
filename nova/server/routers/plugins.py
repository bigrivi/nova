"""Plugin routes: contributions descriptors for enabled plugins."""

from __future__ import annotations

import inspect
import logging
import re
from functools import lru_cache
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from nova.plugins.context import is_plugin_relative_route

log = logging.getLogger(__name__)

_PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]

router = APIRouter()


def _handler_positional_count(handler: Any) -> int:
    """How many positional arguments *handler* declares.

    Decided via ``inspect.signature`` so a handler's own ``TypeError``
    propagates to the 500 path instead of triggering a second,
    argument-less invocation. Handlers whose signature cannot be read
    default to receiving the request (count 1); a ``*args``-only handler
    likewise receives just the request.
    """
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        return 1
    count = sum(
        1
        for parameter in signature.parameters.values()
        if parameter.kind
        in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
    )
    if count == 0 and any(
        parameter.kind is inspect.Parameter.VAR_POSITIONAL
        for parameter in signature.parameters.values()
    ):
        return 1
    return count


_SEGMENT_PARAM_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::[^}]+)?\}")


@lru_cache(maxsize=256)
def _compile_route_template(template: str) -> re.Pattern[str]:
    parts: list[str] = []
    for segment in template.split("/"):
        match = _SEGMENT_PARAM_RE.fullmatch(segment)
        if match:
            parts.append(f"(?P<{match.group(1)}>[^/]+)")
        else:
            parts.append(re.escape(segment))
    return re.compile("^" + "/".join(parts) + "$")


def _match_route_template(template: str, wanted_path: str) -> dict[str, str] | None:
    """Path params if *wanted_path* matches *template*, else None."""
    match = _compile_route_template(template).match(wanted_path)
    if match is None:
        return None
    return {name: unquote(value) for name, value in match.groupdict().items()}


def _is_safe_dispatch(plugin_id: str, wanted_path: str) -> bool:
    """Whether the dispatch path stays under /api/plugins/<plugin_id>/."""
    if (
        not plugin_id
        or "/" in plugin_id
        or "\\" in plugin_id
        or unquote(plugin_id) in {"..", "."}
    ):
        return False
    if "\\" in wanted_path or "//" in wanted_path:
        return False
    return all(
        unquote(segment) not in {"..", "."} for segment in wanted_path.split("/")
    )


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


async def _ensure_fresh(manager: Any, what: str) -> None:
    """Load plugins, rescanning first when the disabled set changed on disk.

    Prefers the manager's disabled-source check; managers without it fall
    back to the plain load. Failures are logged and the request is served
    from whatever state exists.
    """
    ensure = getattr(manager, "reload_if_disabled_changed", None) or getattr(
        manager, "ensure_plugins_loaded", None
    )
    if not callable(ensure):
        return
    try:
        pending = ensure()
        if inspect.isawaitable(pending):
            await pending
    except Exception:
        log.warning("Plugin loading failed before %s", what, exc_info=True)


@router.get("/api/plugins/contributions")
async def list_plugin_contributions(request: Request) -> dict[str, object]:
    """UI panel descriptors from enabled plugins; sensitive settings are
    never served (descriptors only)."""
    manager = _resolve_manager(request)
    if manager is None:
        return {"items": []}
    await _ensure_fresh(manager, "contributions")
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
    await _ensure_fresh(manager, "route proxy")
    routes_fn = getattr(manager, "routes", None)
    wanted_path = "/" + path
    if not _is_safe_dispatch(plugin_id, wanted_path):
        return JSONResponse({"detail": "plugin route not found"}, status_code=404)
    handler: Any = None
    path_params: dict[str, str] = {}
    if callable(routes_fn):
        try:
            entries = routes_fn()
            if inspect.isawaitable(entries):
                entries = await entries
        except Exception:
            log.warning("Plugin routes() failed", exc_info=True)
            entries = []
        for entry in entries or []:
            template = entry.get("path")
            if (
                entry.get("plugin") != plugin_id
                or str(entry.get("method", "")).upper() != request.method
                or not isinstance(template, str)
                or not is_plugin_relative_route(template)
            ):
                continue
            matched = _match_route_template(template, wanted_path)
            if matched is not None:
                handler = entry.get("handler")
                path_params = matched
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
    if path_params:
        request.scope["path_params"] = {
            **request.scope.get("path_params", {}),
            **path_params,
        }
    session_id = request.query_params.get("session_id")
    try:
        request.state.plugin_session_id = session_id
    except Exception:
        log.debug("Stashing plugin_session_id on request state failed", exc_info=True)
    try:
        arity = _handler_positional_count(handler)
        if arity >= 2:
            result = handler(request, session_id)
        elif arity == 1:
            result = handler(request)
        else:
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
