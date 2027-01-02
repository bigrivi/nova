"""Plugin routes: contributions descriptors for enabled plugins."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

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


_JS_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
}
_SDK_PACKAGES: dict[str, tuple[str, str]] = {
    "gui": ("@nova/gui-sdk", "packages/gui-sdk/src/index.ts"),
    "tui": ("@nova/tui-sdk", "packages/tui-sdk/src/index.ts"),
}


def _rewrite_sdk_specifier(text: str, specifier: str, url: str) -> str:
    """Replace quoted *specifier* occurrences with the quoted *url*."""
    return text.replace(f'"{specifier}"', f'"{url}"').replace(
        f"'{specifier}'", f"'{url}'"
    )


_TYPESCRIPT_TRANSPILER = r"""
const fs = require("fs");
const ts = require("./frontend/node_modules/typescript");
const source = fs.readFileSync(0, "utf8");
const result = ts.transpileModule(source, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
    jsx: ts.JsxEmit.ReactJSX,
    esModuleInterop: true,
  },
  fileName: "entry.tsx",
});
process.stdout.write(result.outputText);
"""


def _transpile_gui_entrypoint(text: str) -> str | None:
    """Transpile a GUI TS/TSX entrypoint to plain JS using the host TypeScript.

    The repository's frontend TypeScript installation is the only
    transpiler the Nova server may rely on; no network or shell escapes
    are involved. Returns None when Node/TypeScript is unavailable or
    compilation fails, so the caller can surface a plain 500 instead of
    serving unexecutable TypeScript to the browser.
    """
    repo_root = Path(__file__).resolve().parents[3]
    typescript_entry = (
        repo_root / "frontend" / "node_modules" / "typescript" / "lib" / "typescript.js"
    )
    if not typescript_entry.is_file():
        log.warning(
            "GUI entrypoint transpiler unavailable: %s missing", typescript_entry
        )
        return None
    try:
        completed = subprocess.run(
            ["node", "-e", _TYPESCRIPT_TRANSPILER],
            cwd=repo_root,
            input=text,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        log.warning("GUI entrypoint transpilation failed to run", exc_info=True)
        return None
    if completed.returncode != 0:
        log.warning(
            "GUI entrypoint transpilation failed: %s",
            (completed.stderr or completed.stdout).strip()[:2000],
        )
        return None
    return completed.stdout


def _entrypoint_urls_by_plugin(manager: Any) -> dict[str, dict[str, str]]:
    """Map plugin name -> {surface: _entrypoint url} from the manager.

    For the ``tui`` surface the map also carries ``tuiPath`` with the
    resolved absolute local path (the TUI runs on the same machine and
    loads from disk), omitted when it cannot be resolved. There is no
    ``guiPath``: the GUI always loads via URL.
    """
    urls: dict[str, dict[str, str]] = {}
    entrypoints_fn = getattr(manager, "entrypoints", None)
    if not callable(entrypoints_fn):
        return urls
    try:
        entries = entrypoints_fn()
    except Exception:
        log.warning("Plugin entrypoints() failed", exc_info=True)
        return urls
    if not isinstance(entries, list):
        return urls
    resolve_fn = getattr(manager, "resolve_entrypoint", None)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        plugin = entry.get("plugin")
        surface = entry.get("surface")
        if not isinstance(plugin, str) or surface not in ("gui", "tui"):
            continue
        per_plugin = urls.setdefault(plugin, {})
        per_plugin[str(surface)] = f"/api/plugins/{plugin}/_entrypoint/{surface}"
        if surface == "tui" and callable(resolve_fn):
            try:
                resolved = resolve_fn(plugin, "tui")
            except Exception:
                log.warning(
                    "Plugin resolve_entrypoint(%r) failed", plugin, exc_info=True
                )
                resolved = None
            if isinstance(resolved, Path):
                per_plugin["tuiPath"] = str(resolved)
    return urls


@router.get("/api/plugins/contributions")
async def list_plugin_contributions(request: Request) -> dict[str, object]:
    """UI panel descriptors from enabled plugins; sensitive settings are
    never served (descriptors only).

    Plugins with validated gui/tui entrypoints additionally carry an
    ``entrypoints`` map of surface -> served URL on each of their items;
    plugins without entrypoints omit the key entirely. The tui surface
    also carries ``tuiPath`` (resolved absolute local path, omitted when
    unresolvable) for the same-machine TUI loader; there is no
    ``guiPath`` -- the GUI always loads via URL.
    """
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
    urls_by_plugin = _entrypoint_urls_by_plugin(manager)
    enriched: list[object] = []
    seen_plugins: set[str] = set()
    for item in list(items):
        if isinstance(item, dict) and urls_by_plugin:
            plugin = item.get("plugin")
            if isinstance(plugin, str) and plugin in urls_by_plugin:
                item = {**item, "entrypoints": dict(urls_by_plugin[plugin])}
                seen_plugins.add(plugin)
        enriched.append(item)
    # Code-only plugins (no descriptor panels) still need one carrier item
    # so GUI/TUI loaders can discover their entrypoints. The invented kind
    # is not in either host's renderable catalog, so the carrier renders
    # nothing; it only transports the entrypoints map.
    for plugin, urls in urls_by_plugin.items():
        if plugin in seen_plugins:
            continue
        enriched.append(
            {
                "plugin": plugin,
                "id": "__entrypoint__",
                "client": "both",
                "slot": "side-panel",
                "order": 0,
                "kind": "code-entrypoint",
                "entrypoints": dict(urls),
            }
        )
    return {"items": enriched}


@router.get("/api/plugins/_sdk/{surface}.js")
async def get_plugin_sdk(surface: str) -> Response:
    """Serve the workspace SDK source for *surface* (``gui``/``tui``).

    The ``_sdk`` id is reserved for this route: a real plugin named
    ``_sdk`` would be shadowed here, and its proxy routes would 404
    anyway because no such plugin is expected. Registered before the
    proxy catch-all. SDK sources have no relative imports, so they are
    served as-is.
    """
    spec = _SDK_PACKAGES.get(surface)
    if spec is None:
        return JSONResponse({"detail": "sdk not found"}, status_code=404)
    _name, relative = spec
    path = Path(__file__).resolve().parents[3] / relative
    if not path.is_file():
        return JSONResponse({"detail": "sdk not found"}, status_code=404)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        log.warning("Plugin SDK %r unreadable", surface, exc_info=True)
        return JSONResponse({"detail": "sdk not found"}, status_code=404)
    # SDK sources are TypeScript; browsers need executable JavaScript.
    transpiled = await asyncio.to_thread(_transpile_gui_entrypoint, text)
    if transpiled is None:
        return JSONResponse({"detail": "sdk transpilation failed"}, status_code=500)
    text = transpiled
    return Response(
        content=text,
        media_type="text/javascript; charset=utf-8",
        headers=dict(_JS_HEADERS),
    )


@router.get("/api/plugins/{plugin_id}/_entrypoint/{surface}")
async def get_plugin_entrypoint(
    request: Request, plugin_id: str, surface: str
) -> Response:
    """Serve one plugin's validated gui/tui entrypoint file.

    Registered before the proxy catch-all. Rewrites the quoted SDK
    import specifier for the surface to the served SDK module URL.
    GUI ``.ts``/``.tsx`` sources are transpiled to browser JavaScript;
    TUI sources are passed through for the local Bun loader.
    """
    if surface not in ("gui", "tui"):
        return JSONResponse({"detail": "entrypoint not found"}, status_code=404)
    manager = _resolve_manager(request)
    if manager is None:
        return JSONResponse({"detail": "entrypoint not found"}, status_code=404)
    await _ensure_fresh(manager, "entrypoint")
    resolved: Path | None = None
    resolve_fn = getattr(manager, "resolve_entrypoint", None)
    if callable(resolve_fn):
        try:
            candidate = resolve_fn(plugin_id, surface)
            if inspect.isawaitable(candidate):
                candidate = await candidate
            if isinstance(candidate, Path):
                resolved = candidate
        except Exception:
            log.warning(
                "Plugin resolve_entrypoint(%r) failed", plugin_id, exc_info=True
            )
    if resolved is None:
        return JSONResponse(
            {"detail": (f"no {surface} entrypoint for plugin {plugin_id!r}")},
            status_code=404,
        )
    try:
        text = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return JSONResponse({"detail": "entrypoint not found"}, status_code=404)
    if surface == "gui" and resolved.suffix.lower() in {".ts", ".tsx"}:
        transpiled = await asyncio.to_thread(_transpile_gui_entrypoint, text)
        if transpiled is None:
            return JSONResponse(
                {"detail": "entrypoint transpilation failed"}, status_code=500
            )
        text = transpiled
    specifier, _relative = _SDK_PACKAGES[surface]
    url = f"/api/plugins/_sdk/{surface}.js"
    text = _rewrite_sdk_specifier(text, specifier, url)
    if surface == "gui":
        # TSX compiled with the automatic runtime imports react/jsx-runtime;
        # the SDK module provides jsx/jsxs/Fragment backed by host React.
        text = _rewrite_sdk_specifier(text, "react/jsx-runtime", url)
    return Response(
        content=text,
        media_type="text/javascript; charset=utf-8",
        headers=dict(_JS_HEADERS),
    )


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
