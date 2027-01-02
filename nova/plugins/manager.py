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
from pathlib import Path
from types import ModuleType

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
        props: object = entry["props"] if "props" in entry else entry.get("data")
        try:
            json.dumps(props)
        except (TypeError, ValueError):
            log.warning(
                "Plugin '%s': skipping contributions.ui entry %r whose "
                "props are not JSON-serializable",
                plugin_name,
                panel_id,
            )
            continue
        panels.append(
            UiPanelSpec(
                panel_id=panel_id,
                client=client,
                slot=slot,
                order=order,
                kind=kind,
                props=props,
            )
        )
    return panels


def _merge_ui_panels(
    registered: list[UiPanelSpec], manifest_panels: list[UiPanelSpec]
) -> list[UiPanelSpec]:
    """Merge register()-collected panels with manifest ones; manifest wins
    on a duplicate panel id."""
    merged: dict[str, UiPanelSpec] = {}
    for spec in registered:
        merged[spec.panel_id or spec.id] = spec
    for spec in manifest_panels:
        merged[spec.panel_id or spec.id] = spec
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
            await self._run_cleanups()
            await self._scan()
            self._loaded = True
        from nova.app import runtime as _runtime

        _runtime._registry_cache.clear()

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
        settings = get_settings()
        home = settings.home
        disabled = _disabled_plugins(settings)
        root = home / "plugins"
        contexts: dict[str, PluginContext] = {}
        markers: list[str] = []
        pending_mcp: dict[str, dict] = {}
        pending_mcp_sources: dict[str, str] = {}
        pending_bundle: set[str] = set()
        if root.is_dir():
            for entry in sorted(root.iterdir()):
                if not entry.is_dir():
                    continue
                if entry.name.startswith("."):
                    continue
                manifest = self._read_manifest(entry)
                if manifest is None:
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
                if module_path.is_file():
                    module = _load_module(name, module_path)
                    if module is None:
                        continue
                    register = getattr(module, "register", None)
                    if not callable(register):
                        log.warning(
                            "Skipping plugin '%s': register(ctx) is missing", name
                        )
                        continue
                    ctx = PluginContext(
                        options=_plugin_options(manifest, settings, name)
                    )
                    try:
                        register(ctx)
                    except Exception:
                        log.warning(
                            "Skipping plugin '%s': register() raised",
                            name,
                            exc_info=True,
                        )
                        continue
                elif bundle_loader.is_bundle_dir(entry):
                    bundle = True
                    ctx = PluginContext(
                        options=_plugin_options(manifest, settings, name)
                    )
                    ctx, bundle_mcp = bundle_loader.load_bundle(entry, name)
                else:
                    log.warning("Skipping plugin '%s': plugin.py is missing", name)
                    continue
                ctx.ui_panels = _merge_ui_panels(
                    list(ctx.ui_panels), _manifest_ui_panels(manifest, name)
                )
                contexts[name] = ctx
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
                markers.append(f"{name}@{version}:{mtime_toml}:{mtime_py}")
                if bundle:
                    pending_bundle.add(name)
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
        self._mcp_servers = pending_mcp
        self._mcp_sources = pending_mcp_sources
        self._bundle_plugins = pending_bundle
        for name, ctx in contexts.items():
            await self._seed(name, ctx, bundle=name in pending_bundle)

    def _memory_agents_for(
        self,
        plugin_name: str,
        ctx: PluginContext,
        owned_paths: set[Path],
        home: Path,
    ) -> tuple[list[str], list[str], list[str]]:
        """Register memory specs and migrate v1 seeded files.

        A sidecar-owned seeded file whose body still equals the spec and
        whose frontmatter carries no keys beyond what seeding emits is
        deleted (the memory spec takes over; the key stays in the seeded
        list). Any other existing user file is adopted as a user overlay:
        never deleted, recorded in the adopted list, and still registered
        (catalog priority user > plugin makes the file win).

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
                    pure = (
                        not extra_keys
                        and read_identity_body(user_file).strip()
                        == spec.identity_md.strip()
                    )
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
            fingerprint = _spec_fingerprint(spec)
            if spec.key in self._memory_registry:
                log.warning(
                    "Plugin '%s': agent '%s' already provided by '%s'; skipping",
                    plugin_name,
                    spec.key,
                    self._memory_registry[spec.key][0],
                )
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
        if memory_mode:
            seeded_files, seeded_agents, adopted_agents = self._memory_agents_for(
                plugin_name, ctx, owned_paths, home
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
            items.append(
                {
                    "plugin": plugin_name,
                    "id": spec.panel_id or spec.id,
                    "client": spec.client or "both",
                    "slot": spec.slot,
                    "order": spec.order,
                    "kind": spec.kind,
                    "props": props,
                }
            )
        return items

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

    def status(self) -> dict[str, dict[str, object]]:
        return {name: dict(info) for name, info in self._status.items()}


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
