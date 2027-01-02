"""Minimal plugin system (v1).

A plugin is ``$NOVA_HOME/plugins/<name>/`` with an optional ``plugin.toml``
manifest and a ``plugin.py`` defining ``register(ctx)``. Loading is idempotent;
one broken plugin is skipped with a warning and never stops the process.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import inspect
import json
import logging
import os
import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote, urlparse

from nova.agent.catalog import register_memory_source
from nova.agent.posture import normalize_posture
from nova.plugins.context import (
    AgentSpec,
    HookSpec,
    PluginContext,
    PromptSection,
    RouteSpec,
    ToolSpec,
    UiPanelSpec,
    sanitize_panel_actions,
    sanitize_panel_data,
    validate_agent_spec,
)
from nova.settings import Settings, _load_config_payload, get_settings

log = logging.getLogger(__name__)

_MEMORY_FLAG_ENV = "NOVA_PLUGIN_MEMORY_AGENTS"
_MEMORY_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})
# Frontmatter keys write_agent_definition emits for a plain seeded agent.
_SEED_FRONTMATTER_KEYS = frozenset({"name", "description", "mode", "tools", "posture"})


def _memory_agents_enabled() -> bool:
    """Whether plugin agents live in memory instead of seeded files.

    Reads ``NOVA_PLUGIN_MEMORY_AGENTS`` from the environment on every call;
    ``0``/``false`` (and ``no``/``off``) disable, anything else enables.
    """
    raw = os.environ.get(_MEMORY_FLAG_ENV, "").strip().lower()
    return raw not in _MEMORY_DISABLED_VALUES


def _body_hash(body: str) -> str:
    """sha256 hex digest of *body* stripped, for seeded-file comparisons."""
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()


_ENTRYPOINT_SUFFIXES: dict[str, tuple[str, ...]] = {
    "gui": (".js", ".mjs", ".ts", ".tsx"),
    "tui": (".ts", ".tsx", ".js", ".mjs"),
}


@dataclass(frozen=True)
class EntrypointSpec:
    """One validated code entrypoint declared in ``[entrypoints]``.

    Attributes:
        plugin: Owning plugin name.
        surface: ``"gui"`` or ``"tui"`` (``"server"`` is never recorded).
        path: Plugin-directory-relative POSIX path of the entry file.
    """

    plugin: str
    surface: str
    path: str


def entrypoint_path_problem(raw: object, surface: str) -> str | None:
    """Return why *raw* is not a valid entrypoint path for *surface*.

    Args:
        raw: Candidate value from the manifest ``[entrypoints]`` table.
        surface: ``"gui"`` or ``"tui"``; suffix rules differ per surface.

    Returns:
        A human-readable rejection reason, or None when *raw* is a
        non-empty relative path with an allowed suffix and no ``..``
        segment (after percent-decoding).
    """
    if not isinstance(raw, str):
        return f"must be a string, got {raw!r}"
    if not raw.strip():
        return "must be a non-empty string"
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return "must not contain control characters"
    if "\\" in raw:
        return "must not contain backslashes"
    if raw.startswith("/"):
        return "must be a relative path, not an absolute path"
    parsed = urlparse(raw)
    if parsed.scheme or parsed.netloc:
        return "must be a relative path, not a URL"
    if ".." in unquote(raw).split("/"):
        return "must not contain '..' segments"
    suffixes = _ENTRYPOINT_SUFFIXES.get(surface, ())
    if not raw.lower().endswith(suffixes):
        allowed = ", ".join(suffixes) or "(none)"
        return f"must end in one of {allowed} for the {surface!r} surface"
    return None


def _parse_entrypoints(
    manifest: dict[str, object], plugin_name: str, plugin_dir: Path
) -> list[EntrypointSpec]:
    """Collect validated ``gui``/``tui`` entrypoints from *manifest*.

    Invalid entries are warned about and skipped so one bad entry never
    fails the plugin load. ``server`` is the ``plugin.py`` convention and
    is ignored here. Each recorded path is plugin-directory-relative and
    resolves strictly inside *plugin_dir*.
    """
    table = manifest.get("entrypoints")
    if table is None:
        return []
    if not isinstance(table, dict):
        log.warning(
            "Plugin '%s': entrypoints must be a table; ignoring it", plugin_name
        )
        return []
    specs: list[EntrypointSpec] = []
    base = plugin_dir.resolve()
    for surface in ("gui", "tui"):
        if surface not in table:
            continue
        raw = table[surface]
        problem = entrypoint_path_problem(raw, surface)
        if problem is not None:
            log.warning(
                "Plugin '%s': skipping entrypoints.%s: %s",
                plugin_name,
                surface,
                problem,
            )
            continue
        assert isinstance(raw, str)
        resolved = (plugin_dir / raw).resolve()
        if resolved == base or not resolved.is_relative_to(base):
            log.warning(
                "Plugin '%s': skipping entrypoints.%s: %r escapes the plugin dir",
                plugin_name,
                surface,
                raw,
            )
            continue
        specs.append(
            EntrypointSpec(
                plugin=plugin_name,
                surface=surface,
                path=resolved.relative_to(base).as_posix(),
            )
        )
    return specs


def _client_options(
    manifest: dict[str, object], settings: Settings, plugin_name: str
) -> dict[str, object]:
    """Client-safe subset of :func:`_plugin_options` for *plugin_name*.

    Computed once at scan time and stored in the snapshot. Keys listed in
    the manifest ``sensitive`` list are always excluded -- even when a
    default for the same key sits in ``[settings]`` -- so secret values
    never reach a client payload. Keys whose values are not
    JSON-serializable are dropped with a warning.
    """
    options = _plugin_options(manifest, settings, plugin_name)
    sensitive = set(_sensitive_keys(manifest))
    safe: dict[str, object] = {}
    for key, value in options.items():
        if key in sensitive:
            continue
        try:
            safe[key] = json.loads(json.dumps(value))
        except (TypeError, ValueError):
            log.warning(
                "Plugin '%s': dropping non-JSON-serializable option %r "
                "from client options",
                plugin_name,
                key,
            )
    return safe


@dataclass
class _PluginSnapshot:
    """One plugin's collected contributions from its last successful scan.

    Kept so a plugin that fails to load on a later scan retains its
    previous registrations instead of vanishing.
    """

    ctx: PluginContext
    bundle_mcp: dict[str, dict]
    is_bundle: bool
    marker: str
    entrypoints: list[EntrypointSpec]
    client_options: dict[str, object]
    plugin_dir: Path | None = None


def _spec_fingerprint(spec: AgentSpec) -> str:
    """Stable sha256 of the canonical JSON of a spec's fields."""
    canonical = {
        "key": spec.key,
        "name": spec.name,
        "description": spec.description,
        "posture": normalize_posture(spec.posture),
        "tools": list(spec.tools) if spec.tools is not None else None,
        "identity_md": spec.identity_md,
        "mode": spec.mode,
        "model": spec.model or "",
        "reasoning_effort": spec.reasoning_effort,
        "hidden": bool(spec.hidden),
    }
    payload = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sensitive_keys(manifest: dict[str, object]) -> list[str]:
    """Top-level ``sensitive = [...]`` wins; ``[settings] sensitive`` is fallback."""
    raw: object = manifest.get("sensitive")
    if not isinstance(raw, list):
        section = manifest.get("settings")
        if isinstance(section, dict):
            raw = section.get("sensitive")
    if not isinstance(raw, list):
        return []
    return [k for k in raw if isinstance(k, str) and k]


def _manifest_ui_panels(
    manifest: dict[str, object], plugin_name: str
) -> list[UiPanelSpec]:
    """Parse ``[[contributions.ui]]`` manifest entries; malformed ones are
    skipped with a warning so one bad entry never fails the plugin load."""
    contributions = manifest.get("contributions")
    if not isinstance(contributions, dict):
        return []
    raw = contributions.get("ui")
    if raw is None:
        return []
    if not isinstance(raw, list):
        log.warning(
            "Plugin '%s': contributions.ui must be an array of tables; ignoring it",
            plugin_name,
        )
        return []
    panels: list[UiPanelSpec] = []
    for entry in raw:
        if not isinstance(entry, dict):
            log.warning(
                "Plugin '%s': skipping non-table contributions.ui entry %r",
                plugin_name,
                entry,
            )
            continue
        panel_id = entry.get("id") or entry.get("panel_id")
        slot = entry.get("slot")
        kind = entry.get("kind")
        if (
            not isinstance(panel_id, str)
            or not panel_id.strip()
            or not isinstance(slot, str)
            or not slot.strip()
            or not isinstance(kind, str)
            or not kind.strip()
        ):
            log.warning(
                "Plugin '%s': skipping contributions.ui entry without id/slot/kind: %r",
                plugin_name,
                entry,
            )
            continue
        client = entry.get("client", "both")
        if not isinstance(client, str) or not client.strip():
            log.warning(
                "Plugin '%s': skipping contributions.ui entry %r with "
                "invalid client %r",
                plugin_name,
                panel_id,
                client,
            )
            continue
        order = entry.get("order", 100)
        if isinstance(order, bool) or not isinstance(order, int):
            log.warning(
                "Plugin '%s': skipping contributions.ui entry %r with invalid order %r",
                plugin_name,
                panel_id,
                order,
            )
            continue
        # UiPanelSpec validates data/actions defensively (invalid shapes
        # dropped with a warning, panel kept) and keeps the legacy
        # data-as-props alias for entries without route/refresh_on keys.
        spec = UiPanelSpec(
            panel_id=panel_id,
            client=client,
            slot=slot,
            order=order,
            kind=kind,
            props=entry.get("props"),
            data=entry.get("data"),
            actions=entry.get("actions"),
        )
        try:
            json.dumps(spec.props)
        except (TypeError, ValueError):
            log.warning(
                "Plugin '%s': skipping contributions.ui entry %r whose "
                "props are not JSON-serializable",
                plugin_name,
                panel_id,
            )
            continue
        panels.append(spec)
    return panels


def _merge_ui_panels(
    registered: list[UiPanelSpec], manifest_panels: list[UiPanelSpec]
) -> list[UiPanelSpec]:
    """Merge register()-collected panels with manifest ones; manifest wins
    on a duplicate (panel id, client). Entries with the same id but
    different clients (e.g. a gui-right-panel and a sidebar-panel variant
    of one panel) are distinct and both survive."""
    merged: dict[tuple[str, str], UiPanelSpec] = {}
    for spec in registered:
        merged[(spec.panel_id or spec.id, spec.client or "both")] = spec
    for spec in manifest_panels:
        merged[(spec.panel_id or spec.id, spec.client or "both")] = spec
    return list(merged.values())


def _plugin_options(
    manifest: dict[str, object], settings: Settings, plugin_name: str
) -> dict[str, object]:
    """Merge manifest defaults -> config plugin_settings -> secrets file.

    Only keys listed in ``sensitive`` are read from ``.plugin-secrets.json``;
    sensitive keys in ``config.json`` are ignored so secrets stay out of it.
    All file/parse failures fall back to empty.
    """
    options: dict[str, object] = {}
    section = manifest.get("settings")
    if isinstance(section, dict):
        for key, value in section.items():
            if key == "sensitive":
                continue
            options[key] = value
    sensitive = _sensitive_keys(manifest)
    try:
        if settings.config_path is not None and settings.config_path.is_file():
            payload = _load_config_payload(settings.config_path)
            plugin_settings = payload.get("plugin_settings")
            if isinstance(plugin_settings, dict):
                entry = plugin_settings.get(plugin_name)
                if isinstance(entry, dict):
                    for key, value in entry.items():
                        if key in sensitive:
                            continue
                        options[key] = value
    except Exception:
        log.warning("Plugin '%s': ignoring invalid config.json", plugin_name)
    try:
        secrets_path = settings.home / ".plugin-secrets.json"
        raw = json.loads(secrets_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            entry = raw.get(plugin_name)
            if isinstance(entry, dict):
                for key in sensitive:
                    if key in entry:
                        options[key] = entry[key]
    except Exception:
        pass
    return options


def _project_disabled_plugins() -> set[str] | None:
    """Project-level ``.nova/plugins.json`` override, or None when absent."""
    try:
        path = Path.cwd() / ".nova" / "plugins.json"
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        if "disabled_plugins" not in payload:
            return None
        raw = payload["disabled_plugins"]
        if not isinstance(raw, list):
            return None
        return {item for item in raw if isinstance(item, str) and item}
    except Exception:
        log.warning(
            "Ignoring invalid .nova/plugins.json while reading disabled_plugins"
        )
        return None


def _disabled_plugins(settings: Settings) -> frozenset[str]:
    try:
        if settings.config_path is None or not settings.config_path.is_file():
            user: set[str] = set()
        else:
            payload = _load_config_payload(settings.config_path)
            raw = payload.get("disabled_plugins")
            user = (
                {item for item in raw if isinstance(item, str) and item}
                if isinstance(raw, list)
                else set()
            )
    except Exception:
        log.warning("Ignoring invalid config.json while reading disabled_plugins")
        user = set()
    project = _project_disabled_plugins()
    if project is not None:
        return frozenset(project)
    return frozenset(user)


def _file_marker(path: Path | None) -> str:
    if path is None:
        return "-"
    try:
        stat = path.stat()
    except OSError:
        return "-"
    return f"{stat.st_mtime_ns}:{stat.st_size}"


def _disabled_source_fingerprint(settings: Settings) -> str:
    """Stat markers of the files feeding ``disabled_plugins``.

    Cheap per-request check (two stats, no reads): any rewrite of the
    user config or the project plugins file changes the marker.
    """
    project = Path.cwd() / ".nova" / "plugins.json"
    return f"{_file_marker(settings.config_path)}|{_file_marker(project)}"


def _major(text: str) -> int | None:
    match = re.match(r"\s*v?(\d+)", text or "")
    return int(match.group(1)) if match else None


def _manifest_allows(manifest: dict[str, object]) -> bool:
    if manifest.get("enabled") is False:
        return False
    requires = str(manifest.get("requires_nova") or "").strip()
    if not requires:
        return True
    try:
        from nova.version import __version__
    except ImportError:
        return True
    want, have = _major(requires), _major(__version__)
    return not (want is not None and have is not None and want != have)


def _load_module(name: str, path: Path) -> ModuleType | None:
    spec = importlib.util.spec_from_file_location(f"nova_plugin_{name}", path)
    if spec is None or spec.loader is None:
        log.warning("Skipping plugin '%s': cannot load %s", name, path)
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        log.warning("Skipping plugin '%s': plugin.py raised", name, exc_info=True)
        return None
    return module


class PluginManager:
    """Process-global plugin registry. See ``ensure_plugins_loaded``."""

    _instance: PluginManager | None = None

    def __init__(self) -> None:
        self._loaded = False
        self._lock = asyncio.Lock()
        self._marker = ""
        self._disabled_fingerprint = ""
        self._skill_dirs: list[Path] = []
        self._sections: list[PromptSection] = []
        self._tool_specs: list[tuple[str, ToolSpec]] = []
        self._hook_specs: list[tuple[str, HookSpec]] = []
        self._cleanups: list[tuple[str, Callable[..., object]]] = []
        self._status: dict[str, dict[str, object]] = {}
        self._ui_panels: list[tuple[str, UiPanelSpec]] = []
        self._routes: list[tuple[str, RouteSpec]] = []
        self._mcp_servers: dict[str, dict] = {}
        self._mcp_sources: dict[str, str] = {}
        self._bundle_plugins: set[str] = set()
        # key -> (plugin_name, spec, loaded_at_ms, spec_fingerprint).
        # Rebuilt on every _scan, so disabled/removed plugins' agents vanish.
        self._memory_registry: dict[str, tuple[str, AgentSpec, int, str]] = {}
        # First-seen fingerprint per key, for the session pin rule. In-process
        # only: a restart re-baselines, so a spec changed while Nova was down
        # does not override a pin on the first load after restart.
        self._plugin_fingerprint_baseline: dict[str, str] = {}
        # Last successful per-plugin contributions, keyed by plugin name.
        # A plugin that fails a later scan reuses its snapshot; disabled or
        # removed plugins are evicted from this dict on that scan.
        self._previous_plugins: dict[str, _PluginSnapshot] = {}
        self._agent_conflicts: list[dict[str, object]] = []
        # Plugin name -> agent key -> seed body hash recorded in the sidecar,
        # retained so status() can report adoptable pure overlays read-only.
        self._seed_hashes: dict[str, dict[str, str]] = {}
        register_memory_source(lambda: type(self).get_shared().memory_agents())

    @classmethod
    def get_shared(cls) -> PluginManager:
        if cls._instance is None:
            cls._instance = PluginManager()
        return cls._instance

    async def ensure_plugins_loaded(self) -> None:
        if self._loaded:
            return
        async with self._lock:
            if self._loaded:
                return
            await self._scan()
            self._loaded = True

    async def reload_plugins(self) -> None:
        async with self._lock:
            await self._reload_locked()
        from nova.app import runtime as _runtime

        _runtime._registry_cache.clear()

    async def _reload_locked(self) -> None:
        await self._run_cleanups()
        await self._scan()
        self._loaded = True

    async def reload_if_disabled_changed(self) -> bool:
        """Reload when the disabled-plugins sources changed since the last scan.

        Called from the plugins request path so a ``nova plugins
        disable``/``enable`` against a running server takes effect on the
        next request instead of waiting for a restart. Single-flight via
        ``self._lock`` with a re-check after acquiring it.

        Returns:
            True when a reload ran.
        """
        if not self._loaded:
            await self.ensure_plugins_loaded()
            return False
        if _disabled_source_fingerprint(get_settings()) == self._disabled_fingerprint:
            return False
        async with self._lock:
            if (
                _disabled_source_fingerprint(get_settings())
                == self._disabled_fingerprint
            ):
                return False
            await self._reload_locked()
        from nova.app import runtime as _runtime

        _runtime._registry_cache.clear()
        return True

    async def _run_cleanups(self) -> None:
        pending = list(self._cleanups)
        self._cleanups = []
        for plugin_name, callback in pending:
            try:
                result = callback()
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.warning(
                    "Plugin '%s': on_shutdown cleanup raised",
                    plugin_name,
                    exc_info=True,
                )

    async def _scan(self) -> None:
        before_contributions = self._serialized_contributions()
        settings = get_settings()
        # Captured before reading the sources: a change landing mid-scan
        # leaves a stale marker for the next request to pick up.
        self._disabled_fingerprint = _disabled_source_fingerprint(settings)
        home = settings.home
        disabled = _disabled_plugins(settings)
        root = home / "plugins"
        contexts: dict[str, PluginContext] = {}
        markers: list[str] = []
        pending_mcp: dict[str, dict] = {}
        pending_mcp_sources: dict[str, str] = {}
        pending_bundle: set[str] = set()
        previous = self._previous_plugins
        current: dict[str, _PluginSnapshot] = {}

        def retain(name: str) -> _PluginSnapshot | None:
            """Reuse *name*'s previous snapshot after a load failure.

            Returns:
                The snapshot from the previous successful scan, or None
                for a never-loaded plugin. Its cleanups are dropped:
                reload already ran them, so retained registrations must
                not re-arm them.
            """
            snapshot = previous.get(name)
            if snapshot is None:
                return None
            snapshot.ctx.cleanups = []
            return snapshot

        if root.is_dir():
            for entry in sorted(root.iterdir()):
                if not entry.is_dir():
                    continue
                if entry.name.startswith("."):
                    continue
                manifest = self._read_manifest(entry)
                if manifest is None:
                    # The manifest name is unreadable; the directory name
                    # is the only key a previous snapshot can be found by.
                    if entry.name not in disabled:
                        snapshot = retain(entry.name)
                        if snapshot is not None:
                            contexts[entry.name] = snapshot.ctx
                            current[entry.name] = snapshot
                            markers.append(snapshot.marker)
                            if snapshot.is_bundle:
                                pending_bundle.add(entry.name)
                            for server, config in snapshot.bundle_mcp.items():
                                if server not in pending_mcp:
                                    pending_mcp[server] = config
                                    pending_mcp_sources[server] = entry.name
                            log.warning(
                                "Plugin '%s' failed to load; retaining "
                                "previous registrations",
                                entry.name,
                            )
                    continue
                name = str(manifest.get("name") or entry.name)
                if name in disabled:
                    log.info("Skipping disabled plugin '%s'", name)
                    continue
                if not _manifest_allows(manifest):
                    continue
                from nova.plugins import bundle as bundle_loader

                module_path = entry / "plugin.py"
                bundle = False
                bundle_mcp: dict[str, dict] = {}
                ctx: PluginContext | None = None
                failed = False
                if module_path.is_file():
                    module = _load_module(name, module_path)
                    if module is None:
                        failed = True
                    else:
                        register = getattr(module, "register", None)
                        if not callable(register):
                            log.warning(
                                "Skipping plugin '%s': register(ctx) is missing",
                                name,
                            )
                            failed = True
                        else:
                            candidate = PluginContext(
                                options=_plugin_options(manifest, settings, name)
                            )
                            try:
                                register(candidate)
                            except Exception:
                                log.warning(
                                    "Skipping plugin '%s': register() raised",
                                    name,
                                    exc_info=True,
                                )
                                failed = True
                            else:
                                ctx = candidate
                elif bundle_loader.is_bundle_dir(entry):
                    bundle = True
                    try:
                        ctx, bundle_mcp = bundle_loader.load_bundle(entry, name)
                    except Exception:
                        log.warning(
                            "Skipping plugin '%s': bundle load raised",
                            name,
                            exc_info=True,
                        )
                        failed = True
                else:
                    log.warning("Skipping plugin '%s': plugin.py is missing", name)
                    failed = True
                marker = ""
                entrypoints: list[EntrypointSpec] = []
                client_opts: dict[str, object] = {}
                plugin_dir: Path | None = None
                if failed or ctx is None:
                    snapshot = retain(name)
                    if snapshot is None:
                        continue
                    ctx = snapshot.ctx
                    bundle_mcp = dict(snapshot.bundle_mcp)
                    bundle = snapshot.is_bundle
                    marker = snapshot.marker
                    entrypoints = list(snapshot.entrypoints)
                    client_opts = dict(snapshot.client_options)
                    plugin_dir = snapshot.plugin_dir
                    log.warning(
                        "Plugin '%s' failed to load; retaining previous registrations",
                        name,
                    )
                else:
                    entrypoints = _parse_entrypoints(manifest, name, entry)
                    client_opts = _client_options(manifest, settings, name)
                    plugin_dir = entry
                    ctx.ui_panels = _merge_ui_panels(
                        list(ctx.ui_panels), _manifest_ui_panels(manifest, name)
                    )
                    version = str(manifest.get("version") or "0")
                    try:
                        mtime_toml = int((entry / "plugin.toml").stat().st_mtime)
                    except OSError:
                        mtime_toml = 0
                    if bundle:
                        mtime_py = bundle_loader.bundle_mtime(entry)
                    else:
                        try:
                            mtime_py = int((entry / "plugin.py").stat().st_mtime)
                        except OSError:
                            mtime_py = 0
                    marker = f"{name}@{version}:{mtime_toml}:{mtime_py}"
                    for spec in entrypoints:
                        file_marker = _file_marker(entry / spec.path)
                        marker += f"|ep:{spec.surface}:{spec.path}:{file_marker}"
                contexts[name] = ctx
                current[name] = _PluginSnapshot(
                    ctx=ctx,
                    bundle_mcp=dict(bundle_mcp),
                    is_bundle=bundle,
                    marker=marker,
                    entrypoints=list(entrypoints),
                    client_options=dict(client_opts),
                    plugin_dir=plugin_dir,
                )
                markers.append(marker)
                if bundle:
                    pending_bundle.add(name)
                for server, config in bundle_mcp.items():
                    if server in pending_mcp:
                        log.warning(
                            "Plugin '%s': MCP server '%s' already provided by '%s'",
                            name,
                            server,
                            pending_mcp_sources.get(server, "?"),
                        )
                        continue
                    pending_mcp[server] = config
                    pending_mcp_sources[server] = name
        self._previous_plugins = current
        self._marker = ",".join(sorted(markers))
        if disabled:
            self._marker += "|disabled:" + ",".join(sorted(disabled))
        self._skill_dirs = []
        self._sections = []
        self._tool_specs = []
        self._hook_specs = []
        self._cleanups = []
        self._status = {}
        self._ui_panels = []
        self._routes = []
        self._memory_registry = {}
        self._seed_hashes = {}
        self._mcp_servers = pending_mcp
        self._mcp_sources = pending_mcp_sources
        self._bundle_plugins = pending_bundle
        self._agent_conflicts = []
        # Plugin-id order makes the lexicographically smallest plugin win
        # agent-key conflicts regardless of directory/scan order.
        for name in sorted(contexts):
            await self._seed(name, contexts[name], bundle=name in pending_bundle)
        after_items = self.contributions()
        if self._serialize_contributions(after_items) != before_contributions:
            self._publish_contributions_changed(len(after_items))

    def _memory_agents_for(
        self,
        plugin_name: str,
        ctx: PluginContext,
        owned_paths: set[Path],
        home: Path,
        seed_hashes: dict[str, str],
    ) -> tuple[list[str], list[str], list[str]]:
        """Register memory specs and migrate v1 seeded files.

        A sidecar-owned seeded file whose body still equals the seed body
        and whose frontmatter carries no keys beyond what seeding emits is
        deleted (the memory spec takes over; the key stays in the seeded
        list). When *seed_hashes* records the hash ``_seed`` stored at
        seed time, the comparison is against that hash, never against the
        current spec, so a plugin update does not orphan an untouched
        seed file. Pre-existing sidecars without a recorded hash fall
        back to comparing against the current spec. Any other existing
        user file is adopted as a user overlay: never deleted, recorded
        in the adopted list, and still registered (catalog priority
        user > plugin makes the file win).

        Returns:
            ``(seeded_files, seeded_agents, adopted_agents)`` for the sidecar.
        """
        from nova.agent.catalog import (
            _read_frontmatter,
            invalidate_catalog,
            read_identity_body,
        )
        from nova.config.agent_import import AGENT_KEY_RE

        seeded_agents: list[str] = []
        adopted_agents: list[str] = []
        for spec in ctx.agents:
            if not spec.key.strip() or not AGENT_KEY_RE.match(spec.key):
                continue
            try:
                validate_agent_spec(spec)
            except ValueError:
                log.warning(
                    "Plugin '%s': skipping agent '%s': invalid spec",
                    plugin_name,
                    spec.key,
                    exc_info=True,
                )
                continue
            if spec.mode not in {"primary", "subagent"}:
                log.warning(
                    "Plugin '%s': agent '%s' has invalid mode %r; using subagent",
                    plugin_name,
                    spec.key,
                    spec.mode,
                )
                spec = AgentSpec(
                    key=spec.key,
                    name=spec.name,
                    description=spec.description,
                    posture=spec.posture,
                    tools=spec.tools,
                    identity_md=spec.identity_md,
                    mode="subagent",
                    model=spec.model,
                    reasoning_effort=spec.reasoning_effort,
                    hidden=spec.hidden,
                )
            user_dir = home / "agents" / spec.key
            user_file = user_dir / "IDENTITY.md"
            if user_file.is_file():
                pure = False
                if user_dir.resolve() in owned_paths:
                    try:
                        frontmatter, _body = _read_frontmatter(user_file)
                        extra_keys = set(frontmatter) - _SEED_FRONTMATTER_KEYS
                    except (OSError, ValueError):
                        extra_keys = {""}
                    body = read_identity_body(user_file)
                    recorded_hash = seed_hashes.get(spec.key)
                    if recorded_hash is not None:
                        untouched = _body_hash(body) == recorded_hash
                    else:
                        untouched = body.strip() == spec.identity_md.strip()
                    pure = not extra_keys and untouched
                if pure:
                    user_file.unlink(missing_ok=True)
                    try:
                        user_dir.rmdir()
                    except OSError:
                        pass
                    invalidate_catalog()
                    seeded_agents.append(spec.key)
                elif spec.key not in adopted_agents:
                    adopted_agents.append(spec.key)
            # Preserve a hash recorded at seed time; only fill in a
            # missing one so future scans compare against the seed body.
            seed_hashes.setdefault(spec.key, _body_hash(spec.identity_md))
            fingerprint = _spec_fingerprint(spec)
            if spec.key in self._memory_registry:
                winner = self._memory_registry[spec.key][0]
                log.warning(
                    "Plugin '%s': agent '%s' already provided by '%s'; skipping",
                    plugin_name,
                    spec.key,
                    winner,
                )
                if plugin_name != winner:
                    entry: dict[str, object] | None = None
                    for conflict in self._agent_conflicts:
                        if (
                            conflict.get("key") == spec.key
                            and conflict.get("winner") == winner
                        ):
                            entry = conflict
                            break
                    if entry is None:
                        entry = {
                            "key": spec.key,
                            "winner": winner,
                            "losers": [],
                        }
                        self._agent_conflicts.append(entry)
                    losers = entry.get("losers")
                    if isinstance(losers, list) and plugin_name not in losers:
                        losers.append(plugin_name)
                continue
            self._memory_registry[spec.key] = (
                plugin_name,
                spec,
                int(time.time() * 1000),
                fingerprint,
            )
            self._plugin_fingerprint_baseline.setdefault(spec.key, fingerprint)
        return [], seeded_agents, adopted_agents

    def memory_agents(self) -> list[dict[str, object]]:
        """Return structural dicts of the in-memory plugin agents.

        Returns:
            Dicts with key, name, description, posture, tools, mode,
            identity_md, model, provider (split from the model string),
            reasoning_effort, hidden, plugin, fingerprint and loaded_at_ms.
            Empty when memory agents are disabled or nothing is loaded.
        """
        agents: list[dict[str, object]] = []
        for key, (plugin_name, spec, loaded_at_ms, fingerprint) in sorted(
            self._memory_registry.items()
        ):
            provider, _, _model_id = (spec.model or "").partition("/")
            agents.append(
                {
                    "key": key,
                    "name": spec.name or key,
                    "description": spec.description,
                    "posture": normalize_posture(spec.posture),
                    "tools": list(spec.tools) if spec.tools is not None else None,
                    "mode": spec.mode
                    if spec.mode in {"primary", "subagent"}
                    else "subagent",
                    "identity_md": spec.identity_md,
                    "model": spec.model or "",
                    "provider": provider,
                    "reasoning_effort": spec.reasoning_effort,
                    "hidden": bool(spec.hidden),
                    "plugin": plugin_name,
                    "fingerprint": fingerprint,
                    "loaded_at_ms": loaded_at_ms,
                }
            )
        return agents

    def agent_conflicts(self) -> list[dict[str, object]]:
        """Agent-key conflicts recorded during the last scan.

        Returns:
            Dicts with ``key``, ``winner`` (the plugin whose agent was
            registered) and ``losers`` (plugins whose registration of the
            same key was skipped). Empty when there were no conflicts.
        """
        conflicts: list[dict[str, object]] = []
        for entry in self._agent_conflicts:
            losers = entry.get("losers")
            conflicts.append(
                {
                    "key": entry.get("key"),
                    "winner": entry.get("winner"),
                    "losers": list(losers) if isinstance(losers, list) else [],
                }
            )
        return conflicts

    def plugin_fingerprint_changed(self, key: str, fingerprint: str) -> bool:
        """Whether *fingerprint* differs from the first-seen baseline for *key*.

        The first call for a key only records the baseline. A later change
        returns True once and re-baselines. Limitation: the baseline is
        in-process, so a spec changed while Nova was down does not override
        a session pin on the first load after a restart.

        Args:
            key: Agent key.
            fingerprint: Current spec fingerprint (empty never overrides).

        Returns:
            True exactly once per fingerprint change since the baseline.
        """
        if not fingerprint:
            return False
        baseline = self._plugin_fingerprint_baseline.get(key)
        if baseline is None:
            self._plugin_fingerprint_baseline[key] = fingerprint
            return False
        if baseline == fingerprint:
            return False
        self._plugin_fingerprint_baseline[key] = fingerprint
        return True

    def _read_manifest(self, entry: Path) -> dict[str, object] | None:
        path = entry / "plugin.toml"
        if not path.is_file():
            log.warning("Skipping plugin '%s': plugin.toml is missing", entry.name)
            return None
        try:
            with path.open("rb") as f:
                manifest = tomllib.load(f)
        except Exception:
            log.warning(
                "Skipping plugin '%s': plugin.toml is invalid",
                entry.name,
                exc_info=True,
            )
            return None
        if not isinstance(manifest, dict):
            log.warning("Skipping plugin '%s': plugin.toml is invalid", entry.name)
            return None
        return manifest

    async def _seed(
        self, plugin_name: str, ctx: PluginContext, bundle: bool = False
    ) -> None:
        from nova.agent.catalog import (
            get_agent_definition,
            read_identity_body,
            write_agent_definition,
        )
        from nova.config.agent_import import AGENT_KEY_RE

        settings = get_settings()
        home = settings.home
        sidecar_path = home / "plugins" / ".seeded" / f"{plugin_name}.json"
        owned_files: list[str] = []
        owned_agents: list[str] = []
        seed_hashes: dict[str, str] = {}
        if sidecar_path.is_file():
            try:
                previous = json.loads(sidecar_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                previous = {}
            if isinstance(previous, dict):
                raw_files = previous.get("agent_files")
                if isinstance(raw_files, list):
                    owned_files = [
                        str(entry)
                        for entry in raw_files
                        if isinstance(entry, str) and entry.strip()
                    ]
                raw_agents = previous.get("agents")
                if isinstance(raw_agents, list):
                    owned_agents = [
                        str(key)
                        for key in raw_agents
                        if isinstance(key, str) and key.strip()
                    ]
                raw_hashes = previous.get("seed_hashes")
                if isinstance(raw_hashes, dict):
                    seed_hashes = {
                        str(key): value
                        for key, value in raw_hashes.items()
                        if isinstance(key, str) and isinstance(value, str) and value
                    }
        owned_paths = {
            (
                Path(entry).parent if Path(entry).name == "IDENTITY.md" else Path(entry)
            ).resolve()
            for entry in owned_files
        }
        seeded_files: list[str] = [
            entry for entry in owned_files if Path(entry).exists()
        ]
        seeded_agents: list[str] = [
            key
            for key in owned_agents
            if (settings.home / "agents" / key / "IDENTITY.md").is_file()
        ]
        adopted_agents: list[str] = []
        memory_mode = _memory_agents_enabled()
        # Memory mode runs _memory_agents_for below instead of the file
        # seeding loop; the flag-off path is the original loop unchanged.
        for spec in [] if memory_mode else ctx.agents:
            if not spec.key.strip() or not AGENT_KEY_RE.match(spec.key):
                continue
            existing = get_agent_definition(spec.key)
            if existing is not None:
                if not isinstance(existing.source_path, Path):
                    continue
                existing_dir = existing.source_path.parent.resolve()
                if existing_dir not in owned_paths:
                    # Recover ownership when an older seed sidecar was lost: an
                    # agent whose identity body matches this plugin verbatim is
                    # treated as ours. Anything else is user-owned and stays
                    # untouched (never overwritten, never rolled back).
                    if (
                        read_identity_body(existing.source_path).strip()
                        != spec.identity_md.strip()
                    ):
                        continue
                    owned_paths.add(existing_dir)
                    existing_file = str(existing.source_path)
                    if existing_file not in seeded_files:
                        seeded_files.append(existing_file)
                    if spec.key not in seeded_agents:
                        seeded_agents.append(spec.key)
                    seed_hashes[spec.key] = _body_hash(spec.identity_md)
                seed_hashes.setdefault(
                    spec.key, _body_hash(read_identity_body(existing.source_path))
                )
                continue
            mode = spec.mode if spec.mode in {"primary", "subagent"} else "subagent"
            if mode != spec.mode:
                log.warning(
                    "Plugin '%s': agent '%s' has invalid mode %r; using subagent",
                    plugin_name,
                    spec.key,
                    spec.mode,
                )
            path = write_agent_definition(
                spec.key,
                name=spec.name or spec.key,
                description=spec.description,
                mode=mode,
                tools=spec.tools,
                posture=normalize_posture(spec.posture),
                body=spec.identity_md,
            )
            path_str = str(path)
            if path_str not in seeded_files:
                seeded_files.append(path_str)
            if spec.key not in seeded_agents:
                seeded_agents.append(spec.key)
            seed_hashes[spec.key] = _body_hash(spec.identity_md)
        if memory_mode:
            seeded_files, seeded_agents, adopted_agents = self._memory_agents_for(
                plugin_name, ctx, owned_paths, home, seed_hashes
            )
        roots: list[Path] = []
        for skill in ctx.skills:
            if skill.source_dir is not None:
                candidate = Path(skill.source_dir).expanduser()
                if candidate.is_dir():
                    # A single skill dir holds SKILL.md itself; a skills root
                    # holds one subdir per skill. Scan the root either way.
                    roots.append(
                        candidate.parent
                        if (candidate / "SKILL.md").is_file()
                        else candidate
                    )
            elif skill.skill_md.strip():
                target = (
                    home / "plugins" / ".seeded" / plugin_name / skill.name / "SKILL.md"
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(
                    target.write_text, skill.skill_md, encoding="utf-8"
                )
                roots.append(target.parent.parent)
        for root in roots:
            resolved = root.resolve()
            if resolved not in [d.resolve() for d in self._skill_dirs]:
                self._skill_dirs.append(resolved)
        self._sections.extend(ctx.sections)
        self._sections.sort(key=lambda s: s.order)
        for tool_spec in ctx.tools:
            self._tool_specs.append((plugin_name, tool_spec))
        for hook_spec in ctx.hooks:
            self._hook_specs.append((plugin_name, hook_spec))
        for cleanup in ctx.cleanups:
            self._cleanups.append((plugin_name, cleanup))
        for panel in ctx.ui_panels:
            self._ui_panels.append((plugin_name, panel))
        self._bind_plugin_publisher(plugin_name, ctx)
        seen_routes: set[tuple[str, str]] = set()
        duplicate_route = False
        for route in ctx.routes:
            identity = (route.method, route.path)
            if identity in seen_routes:
                log.warning(
                    "Plugin '%s': duplicate route %s %s; dropping all of "
                    "this plugin's routes",
                    plugin_name,
                    route.method,
                    route.path,
                )
                duplicate_route = True
                break
            seen_routes.add(identity)
        if not duplicate_route:
            for route in ctx.routes:
                self._routes.append((plugin_name, route))
        self._seed_hashes[plugin_name] = dict(seed_hashes)
        self._status[plugin_name] = {
            "agents": [a.key for a in ctx.agents],
            "skills": [s.name for s in ctx.skills],
            "sections": len(ctx.sections),
            "tools": [t.name for t in ctx.tools],
            "hooks": [f"{h.event}:{h.match}" for h in ctx.hooks],
            "options_keys": sorted(str(k) for k in ctx.options),
            "bundle": bundle,
        }
        # Sidecar for `nova plugins remove`: which definition files this plugin
        # seeded, so removal can clean them up without re-running the plugin.
        try:
            sidecar_dir = home / "plugins" / ".seeded"
            sidecar_dir.mkdir(parents=True, exist_ok=True)
            sidecar_payload: dict[str, object] = {
                "agents": seeded_agents,
                "agent_files": seeded_files,
                "seed_hashes": dict(seed_hashes),
                "skills": [s.name for s in ctx.skills],
            }
            if memory_mode:
                sidecar_payload["adopted"] = adopted_agents
            await asyncio.to_thread(
                (sidecar_dir / f"{plugin_name}.json").write_text,
                json.dumps(sidecar_payload, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            log.warning("Plugin '%s': cannot write sidecar", plugin_name, exc_info=True)

    def get_plugin_marker(self) -> str:
        return self._marker

    def skill_dirs(self) -> list[Path]:
        return list(self._skill_dirs)

    def prompt_sections(self) -> list[str]:
        return [s.markdown for s in self._sections if s.markdown.strip()]

    def plugin_tools(self) -> list[tuple[str, ToolSpec]]:
        return list(self._tool_specs)

    def plugin_hooks(self) -> list[tuple[str, HookSpec]]:
        return list(self._hook_specs)

    def plugin_mcp_servers(self) -> dict[str, dict]:
        return dict(self._mcp_servers)

    def plugin_mcp_sources(self) -> dict[str, str]:
        return dict(self._mcp_sources)

    def is_bundle_plugin(self, name: str) -> bool:
        return name in self._bundle_plugins

    @staticmethod
    def _serialize_contributions(items: list[dict[str, object]]) -> str:
        """Stable serialization of a contributions list, for change detection."""
        try:
            return json.dumps(items, sort_keys=True, ensure_ascii=False)
        except (TypeError, ValueError):
            return repr(items)

    def _serialized_contributions(self) -> str:
        return self._serialize_contributions(self.contributions())

    def _publish_contributions_changed(self, count: int) -> None:
        """Best-effort ``contributions-changed`` frame on the event bus."""
        bus = self._resolve_event_bus()
        if bus is None:
            return
        try:
            bus.publish_plugin(  # type: ignore[attr-defined]
                "nova", "contributions-changed", {"count": count}, retained=False
            )
        except Exception:
            log.debug("Publishing contributions-changed frame failed", exc_info=True)

    @staticmethod
    def _normalized_slots(client: str, slot: str) -> list[str]:
        """Expand the logical ``side-panel`` slot to concrete client slots.

        gui/both + side-panel|gui-right-panel -> gui-right-panel;
        tui/both + side-panel|sidebar-panel -> sidebar-panel. A ``both``
        panel on the logical slot therefore emits one item per client
        surface. Every other slot (including composer-above) passes
        through unchanged, one item.
        """
        slots: list[str] = []
        if client in {"gui", "both"} and slot in {"side-panel", "gui-right-panel"}:
            slots.append("gui-right-panel")
        if client in {"tui", "both"} and slot in {"side-panel", "sidebar-panel"}:
            slots.append("sidebar-panel")
        return slots or [slot]

    def contributions(self) -> list[dict[str, object]]:
        """JSON-serializable UI panel descriptors for loaded (enabled)
        plugins only. Descriptors only -- plugin options/settings (above
        all sensitive ones) are never included."""
        items: list[dict[str, object]] = []
        for plugin_name, spec in self._ui_panels:
            props: object = None
            if spec.props is not None:
                try:
                    props = json.loads(json.dumps(spec.props))
                except (TypeError, ValueError):
                    log.warning(
                        "Plugin '%s': skipping panel %r with "
                        "non-JSON-serializable props",
                        plugin_name,
                        spec.panel_id or spec.id,
                    )
                    continue
            client = spec.client or "both"
            label = repr(spec.panel_id or spec.id)
            panel_data = sanitize_panel_data(spec.data, label)
            panel_actions = sanitize_panel_actions(spec.actions, label)
            for slot in self._normalized_slots(client, spec.slot):
                item: dict[str, object] = {
                    "plugin": plugin_name,
                    "id": spec.panel_id or spec.id,
                    "client": client,
                    "slot": slot,
                    "order": spec.order,
                    "kind": spec.kind,
                    "props": props,
                }
                if panel_data is not None:
                    item["data"] = dict(panel_data)
                if panel_actions is not None:
                    item["actions"] = [dict(a) for a in panel_actions]
                items.append(item)
        return items

    def entrypoints(self) -> list[dict[str, object]]:
        """Validated entrypoints of currently loaded enabled plugins.

        Each item is ``{"plugin", "surface", "path", "options"}`` where
        ``path`` is plugin-directory-relative and ``options`` is the
        plugin's client-safe options (see :func:`_client_options`):
        sensitive keys and non-JSON-serializable values are always
        excluded, so secret values never appear here.

        Returns:
            One dict per validated gui/tui entrypoint, from the current
            scan state (including snapshots retained after a reload
            failure; disabled plugins are evicted and absent).
        """
        items: list[dict[str, object]] = []
        for plugin_name in sorted(self._previous_plugins):
            snapshot = self._previous_plugins[plugin_name]
            if not snapshot.entrypoints:
                continue
            options: dict[str, object] = {}
            for key, value in snapshot.client_options.items():
                try:
                    options[key] = json.loads(json.dumps(value))
                except (TypeError, ValueError):
                    continue
            for spec in snapshot.entrypoints:
                items.append(
                    {
                        "plugin": spec.plugin,
                        "surface": spec.surface,
                        "path": spec.path,
                        "options": dict(options),
                    }
                )
        return items

    def client_options(self, plugin_name: str) -> dict[str, object]:
        """Client-safe options stored for *plugin_name* at scan time.

        Sensitive keys are excluded even when ``[settings]`` carries a
        default for them; unknown or disabled plugins return ``{}``.

        Args:
            plugin_name: Plugin to look up.

        Returns:
            A copy of the stored client-safe options.
        """
        snapshot = self._previous_plugins.get(plugin_name)
        if snapshot is None:
            return {}
        result: dict[str, object] = {}
        for key, value in snapshot.client_options.items():
            try:
                result[key] = json.loads(json.dumps(value))
            except (TypeError, ValueError):
                continue
        return result

    def entrypoint_spec(self, plugin_name: str, surface: str) -> EntrypointSpec | None:
        """The validated entrypoint spec for *(plugin_name, surface)*.

        Args:
            plugin_name: Plugin name.
            surface: ``"gui"`` or ``"tui"``.

        Returns:
            The spec, or None when the plugin is not loaded/enabled or
            declares no valid entrypoint for *surface*.
        """
        snapshot = self._previous_plugins.get(plugin_name)
        if snapshot is None:
            return None
        for spec in snapshot.entrypoints:
            if spec.surface == surface:
                return spec
        return None

    def resolve_entrypoint(self, plugin_name: str, surface: str) -> Path | None:
        """Resolved entrypoint file for *(plugin_name, surface)*, rechecked.

        Defense in depth at request time: the file must exist, be a file,
        carry a suffix allowed for *surface*, and resolve strictly inside
        the plugin directory recorded at scan time.

        Args:
            plugin_name: Plugin name.
            surface: ``"gui"`` or ``"tui"``.

        Returns:
            The resolved absolute path, or None when unavailable/invalid.
        """
        if surface not in _ENTRYPOINT_SUFFIXES:
            return None
        snapshot = self._previous_plugins.get(plugin_name)
        if snapshot is None or snapshot.plugin_dir is None:
            return None
        spec = self.entrypoint_spec(plugin_name, surface)
        if spec is None:
            return None
        if entrypoint_path_problem(spec.path, surface) is not None:
            return None
        base = snapshot.plugin_dir.resolve()
        resolved = (snapshot.plugin_dir / spec.path).resolve()
        if resolved == base or not resolved.is_relative_to(base):
            return None
        if not resolved.is_file():
            return None
        return resolved

    def _resolve_event_bus(self) -> object | None:
        """The session event bus bound to the running app, when reachable.

        The manager is process-level while the bus is app-level, so this is
        best-effort: it asks the process chat service for a
        ``session_event_bus`` (directly or via its context) and gives up
        quietly when serving is not running in this process.
        """
        try:
            from nova.server.service_ref import get_chat_service

            service = get_chat_service()
        except Exception:
            log.debug("Plugin publisher: cannot resolve chat service", exc_info=True)
            return None
        if service is None:
            return None
        bus = getattr(service, "session_event_bus", None)
        if bus is None:
            bus = getattr(getattr(service, "context", None), "session_event_bus", None)
        if bus is None or not callable(getattr(bus, "publish_plugin", None)):
            return None
        return bus

    def _bind_plugin_publisher(self, plugin_name: str, ctx: PluginContext) -> None:
        """Bind ``ctx.plugin_publisher`` to the session event bus, if any.

        Plugins that captured their context keep the bound closure, so
        ``ctx.publish_plugin(...)`` reaches subscribers for the life of
        this scan; a reload rebinds a fresh context.
        """
        bus = self._resolve_event_bus()
        if bus is None:
            return

        def publish(
            kind: str,
            data: object,
            session_id: str | None,
            retained: bool,
            _bus: object = bus,
            _plugin: str = plugin_name,
        ) -> None:
            _bus.publish_plugin(  # type: ignore[attr-defined]
                _plugin, kind, data, session_id=session_id, retained=retained
            )

        ctx.plugin_publisher = publish

    def routes(self) -> list[dict[str, object]]:
        """Server routes from enabled plugins, for the proxy router.

        Each entry carries ``plugin``, ``method``, ``path`` and the
        ``handler`` callable. Handlers stay server-side only and are never
        serialized to clients.
        """
        return [
            {
                "plugin": plugin_name,
                "method": spec.method,
                "path": spec.path,
                "handler": spec.handler,
            }
            for plugin_name, spec in self._routes
        ]

    def adoptable_pure_overlays(
        self, plugin_name: str | None = None
    ) -> list[dict[str, object]]:
        """Report pure adopted overlays as read-only doctor hints.

        A user overlay file whose body still hashes to the seed hash
        recorded for its key (the body was never edited) is reported with
        hint ``adoptable-pure-overlay``. Nothing is modified.

        Args:
            plugin_name: Restrict hints to one plugin; None for all.

        Returns:
            Dicts with ``key``, ``plugin`` and ``hint``.
        """
        from nova.agent.catalog import read_identity_body

        home = get_settings().home
        hints: list[dict[str, object]] = []
        for key, (owner, _spec, _at, _fp) in sorted(self._memory_registry.items()):
            if plugin_name is not None and owner != plugin_name:
                continue
            recorded = self._seed_hashes.get(owner, {}).get(key)
            if not recorded:
                continue
            user_file = home / "agents" / key / "IDENTITY.md"
            if not user_file.is_file():
                continue
            if _body_hash(read_identity_body(user_file)) != recorded:
                continue
            hints.append(
                {"key": key, "plugin": owner, "hint": "adoptable-pure-overlay"}
            )
        return hints

    def status(self) -> dict[str, dict[str, object]]:
        """Return per-plugin status, each carrying adoptable-pure-overlay hints.

        ``nova plugins doctor`` surfaces these hints (read-only).
        """
        result = {name: dict(info) for name, info in self._status.items()}
        for name, info in result.items():
            info["adoptable_pure_overlays"] = self.adoptable_pure_overlays(name)
        return result


def merge_mcp_servers(
    settings_servers: dict[str, dict], plugin_servers: dict[str, dict]
) -> dict[str, dict]:
    """Merge bundle MCP servers under config servers; settings wins on conflict."""
    merged = dict(plugin_servers)
    merged.update(settings_servers)
    return merged


def get_shared() -> PluginManager:
    return PluginManager.get_shared()


async def ensure_plugins_loaded() -> None:
    await PluginManager.get_shared().ensure_plugins_loaded()


def get_plugin_marker() -> str:
    return PluginManager.get_shared().get_plugin_marker()


async def reload_plugins() -> None:
    await PluginManager.get_shared().reload_plugins()


async def shutdown_plugins() -> None:
    await PluginManager.get_shared()._run_cleanups()


def _reset_for_tests() -> None:
    PluginManager._instance = None
    register_memory_source(None)
