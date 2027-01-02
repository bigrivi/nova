"""Plugin management commands: nova plugins <list|install|remove|reload|...>.

They work on ``$NOVA_HOME/plugins/<name>/`` directories without a server, the
same way ``nova sessions`` works without one.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from pathlib import Path
from typing import TextIO, TypedDict

from nova.cli.console import EXIT_ERROR, EXIT_OK
from nova.settings import Settings, _load_config_payload, _write_json

_PLUGIN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_VALID_POSTURES = ("full", "read_only")
_VALID_HOOK_EVENTS = ("tool.before", "tool.after")


def _plugins_root(settings: Settings) -> Path:
    """Where installed plugins live for these *settings*."""
    return settings.home / "plugins"


def _read_manifest(path: Path) -> dict[str, object] | None:
    """Read a plugin.toml, or None when it is missing or invalid."""
    try:
        with path.open("rb") as f:
            manifest = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return manifest if isinstance(manifest, dict) else None


def _is_git_url(source: str) -> bool:
    """Whether *source* looks like a git URL rather than a local path."""
    lowered = source.lower()
    return (
        lowered.startswith("http://")
        or lowered.startswith("https://")
        or lowered.startswith("git@")
        or lowered.startswith("ssh://")
        or lowered.endswith(".git")
    )


def _find_plugin_root(base: Path) -> Path | None:
    """Find the extracted directory holding plugin.toml, if any."""
    if (base / "plugin.toml").is_file():
        return base
    for child in sorted(base.iterdir()):
        if child.is_dir() and (child / "plugin.toml").is_file():
            return child
    for manifest in sorted(base.rglob("plugin.toml")):
        return manifest.parent
    return None


def _stage_source(source: str, tmpdir: Path) -> Path:
    """Resolve an install *source* to a directory holding the plugin files.

    Raises:
        ValueError: When the source is not a usable directory, zip or git URL.
    """
    candidate = Path(source).expanduser()
    if candidate.is_dir():
        return candidate
    if candidate.is_file() and candidate.suffix == ".zip":
        extract = tmpdir / "unzip"
        with zipfile.ZipFile(candidate) as archive:
            archive.extractall(extract)
        found = _find_plugin_root(extract)
        if found is None:
            raise ValueError(f"install: {source}: no plugin.toml inside the zip")
        return found
    if _is_git_url(source):
        target = tmpdir / "clone"
        try:
            subprocess.run(
                ["git", "clone", source, str(target)],
                check=True,
                capture_output=True,
                text=True,
            )
        except (OSError, subprocess.CalledProcessError) as error:
            raise ValueError(f"install: git clone failed: {error}") from error
        return target
    raise ValueError(f"install: {source}: no such directory, zip or git URL")


async def list_plugins(
    settings: Settings,
    as_json: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """List the installed plugins and return the process exit code.

    Args:
        settings: Runtime settings, normally from ``get_settings()``.
        as_json: Emit a JSON array instead of a table.
        out: Stream to write to, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` on success.
    """
    del err
    out = out or sys.stdout
    root = _plugins_root(settings)
    rows: list[dict[str, object]] = []
    if root.is_dir():
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            manifest = _read_manifest(entry / "plugin.toml")
            has_py = (entry / "plugin.py").is_file()
            if manifest is None or not has_py:
                rows.append(
                    {
                        "name": entry.name,
                        "version": "",
                        "enabled": False,
                        "has_plugin_py": has_py,
                        "status": "broken",
                    }
                )
                continue
            enabled = manifest.get("enabled") is not False
            rows.append(
                {
                    "name": str(manifest.get("name") or entry.name),
                    "version": str(manifest.get("version") or ""),
                    "enabled": enabled,
                    "has_plugin_py": has_py,
                    "status": "active" if enabled else "disabled",
                }
            )

    if as_json:
        out.write(json.dumps(rows, ensure_ascii=False) + "\n")
        return EXIT_OK

    if not rows:
        out.write("no plugins installed\n")
        return EXIT_OK
    width = max(len(str(row["name"])) for row in rows)
    out.write(f"{'NAME':<{width}}  VERSION  STATUS\n")
    for row in rows:
        out.write(
            f"{row['name']!s:<{width}}  {row['version'] or '-':<7}  {row['status']}\n"
        )
    return EXIT_OK


class _ToolCap(TypedDict):
    """One tool's install-relevant surface: name plus permission flags."""

    name: str
    requires_approval: bool
    sub_agent_visible: bool


class _McpCap(TypedDict):
    """One bundle MCP server: name plus a config fingerprint (no values shown)."""

    name: str
    fingerprint: str


class _Capabilities(TypedDict):
    """Names and flags a plugin declares; no values, nothing sensitive."""

    agents: list[str]
    skills: list[str]
    tools: list[_ToolCap]
    hooks: list[str]
    mcp: list[_McpCap]


def _tool_flags(tool: _ToolCap) -> str:
    """Render a tool's enabled permission flags, e.g. `` (requires_approval)``."""
    marks = [flag for flag in ("requires_approval", "sub_agent_visible") if tool[flag]]
    return f" ({', '.join(marks)})" if marks else ""


def _mcp_caps(servers: dict[str, dict]) -> list[_McpCap]:
    """Summarize bundle MCP servers as names with a canonical digest."""
    caps: list[_McpCap] = []
    for name in sorted(servers):
        canonical = json.dumps(
            servers[name], sort_keys=True, ensure_ascii=False, default=str
        )
        fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
        caps.append({"name": name, "fingerprint": fingerprint})
    return caps


def _collect_capabilities(path: Path) -> _Capabilities | None:
    """Summarise what the plugin in *path* declares, or None when unreadable.

    Loads ``plugin.py`` under a unique module name and calls ``register()``
    on a throwaway ``PluginContext``, or parses a code-free bundle with the
    runtime loader. Only names and permission flags are kept, never option
    values, so the report stays free of sensitive data.
    """
    plugin_py = path / "plugin.py"
    if not plugin_py.is_file():
        from nova.plugins import bundle as bundle_loader

        if not bundle_loader.is_bundle_dir(path):
            return None
        try:
            ctx, mcp = bundle_loader.load_bundle(path, path.name)
        except Exception:
            return None
        return {
            "agents": [a.key for a in ctx.agents if isinstance(a.key, str)],
            "skills": [s.name for s in ctx.skills if isinstance(s.name, str)],
            "tools": [],
            "hooks": [f"{h.event}:{h.match}" for h in ctx.hooks],
            "mcp": _mcp_caps(mcp),
        }
    module_name = (
        f"_nova_plugin_caps_{re.sub(r'\\W', '_', path.name)}_{uuid.uuid4().hex[:8]}"
    )
    spec = importlib.util.spec_from_file_location(module_name, plugin_py)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        try:
            spec.loader.exec_module(module)
        except Exception:
            return None
        register = getattr(module, "register", None)
        if not callable(register):
            return None
        from nova.plugins import PluginContext

        ctx = PluginContext()
        try:
            register(ctx)
        except Exception:
            return None
        return {
            "agents": [a.key for a in ctx.agents if isinstance(a.key, str)],
            "skills": [s.name for s in ctx.skills if isinstance(s.name, str)],
            "tools": [
                {
                    "name": t.name,
                    "requires_approval": bool(t.requires_approval),
                    "sub_agent_visible": bool(t.sub_agent_visible),
                }
                for t in ctx.tools
                if isinstance(t.name, str)
            ],
            "hooks": [f"{h.event}:{h.match}" for h in ctx.hooks],
            "mcp": [],
        }
    finally:
        sys.modules.pop(module_name, None)


def _diff_capabilities(
    old: _Capabilities | None, new: _Capabilities
) -> dict[str, list[str]]:
    """Diff old vs new capability summaries into added/removed name lists."""
    old_tools = {t["name"]: t for t in (old["tools"] if old else [])}
    new_tools = {t["name"]: t for t in new["tools"]}
    old_hooks = set(old["hooks"] if old else [])
    new_hooks = set(new["hooks"])
    old_agents = set(old["agents"] if old else [])
    new_agents = set(new["agents"])
    old_skills = set(old["skills"] if old else [])
    new_skills = set(new["skills"])
    old_mcp = {m["name"]: m["fingerprint"] for m in (old["mcp"] if old else [])}
    new_mcp = {m["name"]: m["fingerprint"] for m in new["mcp"]}
    perm_changed = [
        f"{name}{_tool_flags(new_tools[name])}"
        for name in sorted(set(old_tools) & set(new_tools))
        if (
            new_tools[name]["requires_approval"]
            and not old_tools[name]["requires_approval"]
        )
        or (
            new_tools[name]["sub_agent_visible"]
            and not old_tools[name]["sub_agent_visible"]
        )
    ]
    shared_mcp = sorted(set(old_mcp) & set(new_mcp))
    return {
        "added_agents": sorted(new_agents - old_agents),
        "removed_agents": sorted(old_agents - new_agents),
        "added_skills": sorted(new_skills - old_skills),
        "removed_skills": sorted(old_skills - new_skills),
        "added_tools": [
            f"{tool}{_tool_flags(new_tools[tool])}"
            for tool in sorted(set(new_tools) - set(old_tools))
        ],
        "removed_tools": sorted(set(old_tools) - set(new_tools)),
        "added_hooks": sorted(new_hooks - old_hooks),
        "removed_hooks": sorted(old_hooks - new_hooks),
        "perm_changed": perm_changed,
        "added_mcp": sorted(set(new_mcp) - set(old_mcp)),
        "removed_mcp": sorted(set(old_mcp) - set(new_mcp)),
        "changed_mcp": [name for name in shared_mcp if old_mcp[name] != new_mcp[name]],
    }


def _write_capability_report(
    out: TextIO,
    name: str,
    updating: bool,
    new: _Capabilities,
    diff: dict[str, list[str]],
) -> None:
    """Print the install/update capability diff without sensitive values."""
    if not updating:
        out.write(f"Plugin {name} capabilities to install:\n")
        out.write(f"  agents: {', '.join(new['agents']) or '-'}\n")
        out.write(f"  skills: {', '.join(new['skills']) or '-'}\n")
        out.write(
            "  tools: "
            f"{', '.join(t['name'] + _tool_flags(t) for t in new['tools']) or '-'}\n"
        )
        out.write(f"  hooks: {', '.join(new['hooks']) or '-'}\n")
        out.write(f"  mcp: {', '.join(m['name'] for m in new['mcp']) or '-'}\n")
        return
    out.write(f"Plugin {name} update changes:\n")
    labels = (
        ("added_agents", "新增 agents"),
        ("removed_agents", "移除 agents"),
        ("added_skills", "新增 skills"),
        ("removed_skills", "移除 skills"),
        ("added_tools", "新增 tools"),
        ("removed_tools", "移除 tools"),
        ("added_hooks", "新增 hooks"),
        ("removed_hooks", "移除 hooks"),
        ("perm_changed", "权限变化 tools"),
        ("added_mcp", "新增 mcp"),
        ("removed_mcp", "移除 mcp"),
        ("changed_mcp", "变更 mcp"),
    )
    changed = False
    for key, label in labels:
        for item in diff[key]:
            out.write(f"  {label}: {item}\n")
            changed = True
    if not changed:
        out.write("  无变化。\n")


async def install_plugin(
    source: str,
    settings: Settings,
    force: bool = False,
    consent: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Install a plugin from a directory, a zip file or a git URL.

    Args:
        source: Local directory, ``.zip`` file or git URL.
        settings: Runtime settings, normally from ``get_settings()``.
        force: Replace the installed plugin of the same name.
        consent: Confirm the printed capability diff (required when the
            install adds tools, hooks, or tool permission flags).
        out: Stream for the report, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` when installed, ``1`` when the source is unusable, the name is
        taken, consent is missing for new tools/hooks/MCP servers or
        permission flags, or the staged plugin lacks ``plugin.toml`` and
        neither ``plugin.py`` nor bundle files.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    root = _plugins_root(settings)
    with tempfile.TemporaryDirectory(prefix="nova-plugin-") as tmp:
        try:
            staged = _stage_source(source, Path(tmp))
        except ValueError as error:
            err.write(f"{error}\n")
            return EXIT_ERROR
        manifest = _read_manifest(staged / "plugin.toml")
        if manifest is None:
            err.write(f"install: {source}: plugin.toml missing or invalid\n")
            return EXIT_ERROR
        name = str(manifest.get("name") or "").strip()
        if not name:
            err.write(f"install: {source}: plugin.toml has no name\n")
            return EXIT_ERROR
        dest = root / name
        updating = dest.exists()
        if updating and not force:
            err.write(f"install: {dest} exists; re-run with --force\n")
            return EXIT_ERROR
        old_caps = _collect_capabilities(dest) if updating else None
        new_caps = _collect_capabilities(staged)
        if new_caps is not None:
            diff = _diff_capabilities(old_caps, new_caps)
            _write_capability_report(out, name, updating, new_caps, diff)
            needs = bool(
                diff["added_tools"]
                or diff["added_hooks"]
                or diff["perm_changed"]
                or diff["added_mcp"]
                or diff["changed_mcp"]
            )
            if needs and not consent:
                err.write(
                    "review the changes above; re-run with --consent to install\n"
                )
                return EXIT_ERROR
        if updating:
            shutil.rmtree(dest, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(staged, dest)
        except OSError as error:
            shutil.rmtree(dest, ignore_errors=True)
            err.write(f"install: cannot copy to {dest}: {error}\n")
            return EXIT_ERROR
        from nova.plugins import bundle as bundle_loader

        if not (dest / "plugin.toml").is_file() or not (
            (dest / "plugin.py").is_file() or bundle_loader.is_bundle_dir(dest)
        ):
            shutil.rmtree(dest, ignore_errors=True)
            err.write(
                f"install: {name}: plugin.toml and either plugin.py or bundle "
                "files are required\n"
            )
            return EXIT_ERROR
    out.write(f"Installed {name} to {dest}\n")
    out.write("Restart Nova and open a new session to use it.\n")
    return EXIT_OK


async def remove_plugin(
    name: str,
    settings: Settings,
    keep_agents: bool = False,
    *,
    keep_db: bool | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Remove an installed plugin, and by default the agents it seeded.

    Args:
        name: Installed plugin directory name.
        settings: Runtime settings, normally from ``get_settings()``.
        keep_agents: Leave the seeded agent definitions (and their
            ``agents/<key>/`` files) in place; only the plugin directory goes.
        keep_db: Deprecated alias for *keep_agents*.
        out: Stream for the report, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` when removed, ``1`` when no such plugin is installed.
    """
    if keep_db is not None:
        keep_agents = keep_db
    out = out or sys.stdout
    err = err or sys.stderr
    root = _plugins_root(settings)
    target = root / name
    if not target.is_dir():
        err.write(f"remove: no installed plugin {name!r}\n")
        return EXIT_ERROR
    agents: list[str] = []
    agent_files: list[str] = []
    adopted: set[str] = set()
    payload: dict[str, object] = {}
    sidecar = root / ".seeded" / f"{name}.json"
    if sidecar.is_file():
        try:
            parsed = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            payload = parsed
            raw = payload.get("agents")
            if isinstance(raw, list):
                agents = [str(key) for key in raw if str(key).strip()]
            raw_files = payload.get("agent_files")
            if isinstance(raw_files, list):
                agent_files = [str(f) for f in raw_files if str(f).strip()]
            raw_adopted = payload.get("adopted")
            if isinstance(raw_adopted, list):
                adopted = {
                    str(key) for key in raw_adopted if isinstance(key, str) and key
                }
    removed: list[str] = []
    if not keep_agents:
        from nova.agent.catalog import invalidate_catalog

        # New sidecars record only the definition files this plugin actually
        # created. Old sidecars have no `agent_files` and only list keys, so
        # they keep the legacy key-based cleanup as a fallback.
        targets: list[Path] = []
        if "agent_files" in payload:
            for entry in agent_files:
                file_path = Path(entry)
                # Adopted overlays belong to the user now; never delete them,
                # even when a stale sidecar still lists their files.
                entry_key = (
                    file_path.parent.name
                    if file_path.name == "IDENTITY.md"
                    else file_path.name
                )
                if entry_key in adopted:
                    continue
                targets.append(
                    file_path.parent if file_path.name == "IDENTITY.md" else file_path
                )
        else:
            for key in agents:
                if key in adopted:
                    continue
                if "/" in key or key.endswith(".md"):
                    file_path = Path(key)
                    targets.append(
                        file_path.parent
                        if file_path.name == "IDENTITY.md"
                        else file_path
                    )
                else:
                    targets.append(settings.home / "agents" / key)
        for directory in targets:
            shutil.rmtree(directory, ignore_errors=True)
            removed.append(directory.name)
        invalidate_catalog()
    sidecar.unlink(missing_ok=True)
    shutil.rmtree(target)
    if removed:
        out.write(f"Removed plugin {name} (agents: {', '.join(removed)})\n")
    else:
        out.write(f"Removed plugin {name}\n")
    return EXIT_OK


async def reload_plugins(
    settings: Settings,
    as_json: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Rescan the plugin directories and report what loads.

    A running server keeps its loaded plugins: restart it to pick the rescan
    up. This command only verifies that the installed plugins still load.

    Args:
        settings: Runtime settings, normally from ``get_settings()``.
        as_json: Emit the plugin status as JSON instead of text.
        out: Stream to write to, defaults to stdout.
        err: Stream for the restart reminder, defaults to stderr.

    Returns:
        ``0`` on success.
    """
    del settings
    from nova.plugins import manager as plugin_manager

    out = out or sys.stdout
    err = err or sys.stderr
    plugin_manager._reset_for_tests()
    await plugin_manager.ensure_plugins_loaded()
    status = plugin_manager.get_shared().status()
    hint = (
        "Running servers need a restart to pick this up; "
        "this only verifies the plugins load.\n"
    )
    if as_json:
        out.write(json.dumps(status, ensure_ascii=False) + "\n")
        err.write(hint)
        return EXIT_OK
    if not status:
        out.write("no plugins loaded\n")
    for plugin_name in sorted(status):
        info = status[plugin_name]
        out.write(
            f"{plugin_name}: agents={info.get('agents')} skills={info.get('skills')}\n"
        )
    out.write(hint)
    return EXIT_OK


def _project_plugins_path() -> Path:
    """Workspace-level plugin state file for ``--scope project``."""
    return Path.cwd() / ".nova" / "plugins.json"


async def _set_plugin_disabled(
    name: str,
    settings: Settings,
    disabled: bool,
    scope: str = "user",
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Add or drop ``name`` in ``disabled_plugins`` and exit 0/1."""
    out = out or sys.stdout
    err = err or sys.stderr
    if scope not in ("user", "project"):
        err.write(f"invalid scope {scope!r} (choose user|project)\n")
        return EXIT_ERROR
    if not (_plugins_root(settings) / name).is_dir():
        err.write(f"no installed plugin {name!r}\n")
        return EXIT_ERROR
    if scope == "user":
        if settings.config_path is None:
            err.write("cannot change disabled plugins: config path is unknown\n")
            return EXIT_ERROR
        target = settings.config_path
    else:
        target = _project_plugins_path()
    try:
        if scope == "project" and not target.is_file():
            payload: dict[str, object] = {}
        else:
            payload = _load_config_payload(target)
    except (OSError, ValueError) as error:
        err.write(f"cannot change disabled plugins: {error}\n")
        return EXIT_ERROR
    raw = payload.get("disabled_plugins")
    current = (
        [item for item in raw if isinstance(item, str)] if isinstance(raw, list) else []
    )
    if disabled:
        if name not in current:
            current.append(name)
    else:
        current = [item for item in current if item != name]
    payload["disabled_plugins"] = current
    try:
        _write_json(target, payload)
    except OSError as error:
        err.write(f"cannot change disabled plugins: {error}\n")
        return EXIT_ERROR
    verb = "Disabled" if disabled else "Enabled"
    out.write(f"{verb} plugin {name} ({scope} scope)\n")
    return EXIT_OK


async def disable_plugin(
    name: str,
    settings: Settings,
    scope: str = "user",
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Record ``name`` in ``disabled_plugins`` and return the exit code.

    Idempotent: disabling an already-disabled plugin still succeeds.
    """
    return await _set_plugin_disabled(name, settings, True, scope, out=out, err=err)


async def enable_plugin(
    name: str,
    settings: Settings,
    scope: str = "user",
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Drop ``name`` from ``disabled_plugins`` and return the exit code.

    Idempotent: enabling a plugin that is not disabled still succeeds.
    """
    return await _set_plugin_disabled(name, settings, False, scope, out=out, err=err)


_KNOWN_UI_SLOTS = frozenset(
    {
        "side-panel",
        "gui-right-panel",
        "sidebar-panel",
        "composer-above",
        "plugin-screen",
        "setting-section",
        "statusline-item",
    }
)
_KNOWN_UI_KINDS = frozenset({"task-board", "list", "key-value", "markdown"})
_VALID_UI_CLIENTS = frozenset({"gui", "tui", "both"})


def _contribution_problems(manifest: dict[str, object]) -> list[str]:
    """Static ``[[contributions.ui]]`` problems as ``file: field: reason``."""
    from nova.plugins.context import ROUTE_METHODS, is_plugin_relative_route

    problems: list[str] = []
    contributions = manifest.get("contributions")
    if contributions is None:
        return problems
    if not isinstance(contributions, dict):
        return ["plugin.toml: contributions: must be a table"]
    raw = contributions.get("ui")
    if raw is None:
        return problems
    if not isinstance(raw, list):
        return ["plugin.toml: contributions.ui: must be an array of tables"]
    for index, entry in enumerate(raw):
        prefix = f"contributions.ui[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"plugin.toml: {prefix}: must be a table")
            continue
        panel_id = entry.get("id") or entry.get("panel_id")
        if not isinstance(panel_id, str) or not panel_id.strip():
            problems.append(f"plugin.toml: {prefix}.id: required non-empty string")
        slot = entry.get("slot")
        if not isinstance(slot, str) or not slot.strip():
            problems.append(f"plugin.toml: {prefix}.slot: required non-empty string")
        elif slot not in _KNOWN_UI_SLOTS:
            problems.append(
                f"plugin.toml: {prefix}.slot: unknown slot {slot!r} "
                f"(known: {', '.join(sorted(_KNOWN_UI_SLOTS))})"
            )
        kind = entry.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            problems.append(f"plugin.toml: {prefix}.kind: required non-empty string")
        elif kind not in _KNOWN_UI_KINDS:
            problems.append(
                f"plugin.toml: {prefix}.kind: unknown kind {kind!r} "
                f"(known: {', '.join(sorted(_KNOWN_UI_KINDS))})"
            )
        client = entry.get("client", "both")
        if not isinstance(client, str) or client not in _VALID_UI_CLIENTS:
            problems.append(
                f"plugin.toml: {prefix}.client: must be one of "
                f"{', '.join(sorted(_VALID_UI_CLIENTS))}, got {client!r}"
            )
        order = entry.get("order", 100)
        if isinstance(order, bool) or not isinstance(order, int):
            problems.append(f"plugin.toml: {prefix}.order: must be an integer")
        data = entry.get("data")
        if data is not None:
            if not isinstance(data, dict):
                problems.append(f"plugin.toml: {prefix}.data: must be a table")
            elif "route" in data or "refresh_on" in data:
                if not is_plugin_relative_route(data.get("route")):
                    problems.append(
                        f"plugin.toml: {prefix}.data.route: must be a "
                        f"plugin-relative path, got {data.get('route')!r}"
                    )
                refresh_on = data.get("refresh_on")
                if refresh_on is not None and not (
                    isinstance(refresh_on, str) and refresh_on.strip()
                ):
                    problems.append(
                        f"plugin.toml: {prefix}.data.refresh_on: must be a "
                        f"non-empty string, got {refresh_on!r}"
                    )
            else:
                # Legacy data-as-props alias: no route/refresh_on keys.
                try:
                    json.dumps(data)
                except (TypeError, ValueError):
                    problems.append(
                        f"plugin.toml: {prefix}.data: must be JSON-serializable"
                    )
        actions = entry.get("actions")
        if actions is not None:
            if not isinstance(actions, list):
                problems.append(f"plugin.toml: {prefix}.actions: must be an array")
            else:
                for act_index, action in enumerate(actions):
                    act_prefix = f"{prefix}.actions[{act_index}]"
                    if not isinstance(action, dict):
                        problems.append(f"plugin.toml: {act_prefix}: must be a table")
                        continue
                    for field in ("id", "label"):
                        value = action.get(field)
                        if not isinstance(value, str) or not value.strip():
                            problems.append(
                                f"plugin.toml: {act_prefix}.{field}: "
                                "required non-empty string"
                            )
                    if not is_plugin_relative_route(action.get("route")):
                        problems.append(
                            f"plugin.toml: {act_prefix}.route: must be a "
                            f"plugin-relative path, got {action.get('route')!r}"
                        )
                    method = action.get("method")
                    if (
                        not isinstance(method, str)
                        or method.upper() not in ROUTE_METHODS
                    ):
                        problems.append(
                            f"plugin.toml: {act_prefix}.method: must be one of "
                            f"{', '.join(sorted(ROUTE_METHODS))}, got {method!r}"
                        )
                    scope = action.get("scope", "panel")
                    if scope not in ("item", "panel"):
                        problems.append(
                            f"plugin.toml: {act_prefix}.scope: must be item|panel, "
                            f"got {scope!r}"
                        )
        try:
            json.dumps(entry.get("props"))
        except (TypeError, ValueError):
            problems.append(f"plugin.toml: {prefix}.props: must be JSON-serializable")
    return problems


def _entrypoint_problems(manifest: dict[str, object], plugin_dir: Path) -> list[str]:
    """Static ``[entrypoints]`` problems as ``plugin.toml: entrypoints...``.

    Uses the same rules as the runtime scan (relative path, per-surface
    suffix, no ``..``/URL/backslash/control chars) and additionally
    requires the declared file to exist under *plugin_dir* so authors
    catch typos early. ``server`` is type-checked only; its value is
    the ``plugin.py`` convention and is ignored at runtime.
    """
    from nova.plugins.manager import entrypoint_path_problem

    problems: list[str] = []
    table = manifest.get("entrypoints")
    if table is None:
        return problems
    if not isinstance(table, dict):
        return ["plugin.toml: entrypoints: must be a table"]
    for key in table:
        if key not in ("server", "gui", "tui"):
            problems.append(
                f"plugin.toml: entrypoints.{key}: unknown entrypoint surface"
            )
    if "server" in table and not isinstance(table["server"], str):
        problems.append("plugin.toml: entrypoints.server: must be a string")
    base = plugin_dir.resolve()
    for surface in ("gui", "tui"):
        if surface not in table:
            continue
        raw = table[surface]
        problem = entrypoint_path_problem(raw, surface)
        if problem is not None:
            problems.append(f"plugin.toml: entrypoints.{surface}: {problem}")
            continue
        assert isinstance(raw, str)
        resolved = (plugin_dir / raw).resolve()
        if resolved == base or not resolved.is_relative_to(base):
            problems.append(
                f"plugin.toml: entrypoints.{surface}: escapes the plugin dir"
            )
            continue
        if not resolved.is_file():
            problems.append(
                f"plugin.toml: entrypoints.{surface}: file does not exist: {raw!r}"
            )
    return problems


def _validate_plugin_dir(path: Path) -> tuple[str, list[str], list[str]]:
    """Statically check one plugin directory, without importing its code.

    Returns:
        ``(name, problems, warnings)`` where each line is formatted
        ``<file>: <field>: <reason>``. ``plugin.py`` is only parsed for a
    top-level ``register`` function; it is never imported or executed.
    """
    problems: list[str] = []
    warnings: list[str] = []
    manifest = _read_manifest(path / "plugin.toml")
    if manifest is None:
        problems.append("plugin.toml: manifest: missing or invalid TOML")
        name = path.name
    else:
        raw_name = manifest.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            problems.append("plugin.toml: name: must be a non-empty string")
            name = path.name
        else:
            name = raw_name
            if raw_name != path.name:
                warnings.append(
                    f"plugin.toml: name: {raw_name!r} differs from "
                    f"directory {path.name!r}"
                )
        version = manifest.get("version")
        if not isinstance(version, str) or not version.strip():
            problems.append("plugin.toml: version: must be a non-empty string")
        if not isinstance(manifest.get("enabled", True), bool):
            problems.append("plugin.toml: enabled: must be a bool")
        requires = manifest.get("requires_nova")
        if requires is not None and not isinstance(requires, str):
            problems.append("plugin.toml: requires_nova: must be a string")
        settings_table = manifest.get("settings")
        if settings_table is not None and not isinstance(settings_table, dict):
            problems.append("plugin.toml: settings: must be a table")
        sensitive = manifest.get("sensitive")
        if sensitive is not None and (
            not isinstance(sensitive, list)
            or not all(isinstance(item, str) for item in sensitive)
        ):
            problems.append("plugin.toml: sensitive: must be a list of strings")
        problems.extend(_contribution_problems(manifest))
        problems.extend(_entrypoint_problems(manifest, path))
    plugin_py = path / "plugin.py"
    if not plugin_py.is_file():
        from nova.plugins import bundle as bundle_loader

        if not bundle_loader.is_bundle_dir(path):
            problems.append(
                "plugin.py: presence: plugin.py is missing and no bundle files found"
            )
            return str(name), problems, warnings
        issues: list[tuple[str, str]] = []
        try:
            ctx, mcp = bundle_loader.load_bundle(path, path.name, issues)
        except Exception as error:
            problems.append(f"bundle: entry: failed to load: {error}")
            return str(name), problems, warnings
        for _level, message in issues:
            problems.append(f"bundle: entry: {message}")
        if not (
            ctx.agents or ctx.skills or ctx.sections or ctx.tools or ctx.hooks or mcp
        ):
            warnings.append("bundle: entry: bundle declared nothing")
        return str(name), problems, warnings
    try:
        source = plugin_py.read_text(encoding="utf-8")
    except OSError as error:
        problems.append(f"plugin.py: presence: cannot read plugin.py: {error}")
        return str(name), problems, warnings
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        problems.append(f"plugin.py: register: syntax error: {error.msg}")
        return str(name), problems, warnings
    if not any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "register"
        for node in tree.body
    ):
        problems.append("plugin.py: register: no top-level register(ctx) function")
    return str(name), problems, warnings


async def validate_plugins(
    target: str | None,
    settings: Settings,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Statically validate one plugin (by name or path) or every installed one.

    The manifest and its ``[[contributions.ui]]`` entries are checked from
    TOML, and ``plugin.py`` is only parsed for shape -- it is never imported
    or executed. Each problem prints as one ``<file>: <field>: <reason>``
    line.

    Args:
        target: Plugin name, filesystem path, or None for all installed.
        settings: Runtime settings, normally from ``get_settings()``.

    Returns:
        ``0`` when every checked plugin passes, ``1`` otherwise.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    root = _plugins_root(settings)
    dirs: list[Path] = []
    if target is None:
        if root.is_dir():
            dirs = sorted(
                entry
                for entry in root.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            )
        if not dirs:
            out.write("no plugins installed\n")
            return EXIT_OK
    else:
        candidate = Path(target).expanduser()
        if candidate.exists():
            if not candidate.is_dir():
                err.write(f"validate: {target}: not a directory\n")
                return EXIT_ERROR
            dirs = [candidate]
        else:
            plugin_dir = root / target
            if not plugin_dir.is_dir():
                err.write(f"validate: no installed plugin {target!r}\n")
                return EXIT_ERROR
            dirs = [plugin_dir]
    failed = False
    for plugin_dir in dirs:
        name, problems, warnings = _validate_plugin_dir(plugin_dir)
        if problems:
            out.write(f"FAIL {name}\n")
            failed = True
        else:
            out.write(f"PASS {name}: valid\n")
        for line in problems:
            out.write(f"{line}\n")
        for line in warnings:
            out.write(f"warning: {line}\n")
    return EXIT_ERROR if failed else EXIT_OK


async def doctor_plugins(
    settings: Settings,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Print per-plugin diagnostics after an in-process load; always exit 0.

    Reports loaded plugins, skipped/disabled entries with reasons, duplicate
    agent conflicts, duplicate routes dropped at seed time, and
    adoptable-pure-overlay hints. Diagnostic only: nothing is modified.

    Args:
        settings: Runtime settings, normally from ``get_settings()``.
        out: Stream to write to, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        Always ``0``.
    """
    del err
    out = out or sys.stdout
    from nova.plugins import manager as plugin_manager

    plugin_manager._reset_for_tests()
    try:
        await plugin_manager.ensure_plugins_loaded()
    except Exception as error:  # diagnostic tool: report, never fail
        out.write(f"plugin load failed: {error}\n")
        return EXIT_OK
    manager = plugin_manager.get_shared()
    status = manager.status()
    root = _plugins_root(settings)
    names_by_dir: dict[str, str] = {}
    if root.is_dir():
        for entry in sorted(root.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                manifest = _read_manifest(entry / "plugin.toml")
                raw = manifest.get("name") if manifest else None
                names_by_dir[entry.name] = (
                    raw if isinstance(raw, str) and raw.strip() else entry.name
                )
    if not status and not names_by_dir:
        out.write("no plugins installed\n")
        out.write("doctor: healthy (nothing loaded, nothing skipped)\n")
        return EXIT_OK
    out.write("Loaded:\n")
    if status:
        for plugin_name in sorted(status):
            info = status[plugin_name]
            out.write(
                f"  {plugin_name}: agents={info.get('agents')} "
                f"skills={info.get('skills')} tools={info.get('tools')}\n"
            )
    else:
        out.write("  (none)\n")
    from nova.plugins import bundle as bundle_loader
    from nova.plugins.manager import _disabled_plugins

    disabled = _disabled_plugins(settings)
    skipped: list[str] = []
    for dir_name in sorted(names_by_dir):
        plugin_name = names_by_dir[dir_name]
        if plugin_name in status:
            continue
        entry = root / dir_name
        manifest = _read_manifest(entry / "plugin.toml")
        if plugin_name in disabled:
            reason = "disabled (listed in disabled_plugins)"
        elif manifest is None:
            reason = "skipped: plugin.toml missing or invalid"
        elif manifest.get("enabled") is False:
            reason = "disabled (manifest enabled = false)"
        elif not (entry / "plugin.py").is_file() and not bundle_loader.is_bundle_dir(
            entry
        ):
            reason = "skipped: plugin.py is missing and no bundle files found"
        else:
            reason = (
                "not loaded (load failed; a running server keeps its "
                "last-good registrations)"
            )
        skipped.append(f"  {plugin_name}: {reason}")
    out.write("Skipped/disabled:\n")
    out.write("\n".join(skipped) + "\n" if skipped else "  (none)\n")
    out.write("Conflicts:\n")
    conflict_lines: list[str] = []
    for conflict in manager.agent_conflicts():
        losers = ", ".join(conflict.get("losers", []))  # type: ignore[arg-type]
        conflict_lines.append(
            f"  agent conflict: key={conflict.get('key')} "
            f"winner={conflict.get('winner')} losers={losers or '-'}"
        )
    dropped_routes: list[str] = []
    for plugin_name in sorted(status):
        snapshot = getattr(manager, "_previous_plugins", {}).get(plugin_name)
        if snapshot is None:
            continue
        seen: set[tuple[str, str]] = set()
        reported: set[tuple[str, str]] = set()
        for route in snapshot.ctx.routes:
            identity = (route.method, route.path)
            if identity in seen and identity not in reported:
                reported.add(identity)
                dropped_routes.append(
                    f"{plugin_name}: duplicate route dropped: "
                    f"{route.method} {route.path}"
                )
            seen.add(identity)
    conflict_lines.extend(f"  {line}" for line in dropped_routes)
    out.write("\n".join(conflict_lines) + "\n" if conflict_lines else "  (none)\n")
    out.write("Hints:\n")
    hint_lines = [
        f"  adoptable-pure-overlay: key={hint.get('key')} "
        f"plugin={hint.get('plugin')} (user overlay still equals the seed; "
        "safe to adopt as-is)"
        for hint in manager.adoptable_pure_overlays()
    ]
    out.write("\n".join(hint_lines) + "\n" if hint_lines else "  (none)\n")
    out.write("doctor: done (diagnostic only, exit 0)\n")
    return EXIT_OK


_SCAFFOLD_PLUGIN_PY = '''"""Example panel plugin: a tiny in-memory item list.

Install with ``nova plugins install <dir>`` or copy this directory into
``$NOVA_HOME/plugins/<name>/``, then restart Nova and open a new session;
the panel appears in the GUI right panel and the TUI sidebar.
"""

from pathlib import Path

from nova.plugins import AgentSpec, SkillSpec

_ITEMS: list[dict[str, object]] = [
    {"id": "1", "title": "First item", "done": False},
    {"id": "2", "title": "Second item", "done": False},
]


def register(ctx):
    """Register a memory agent, two routes, and a side-panel list."""
    # Memory agent: lives in the plugin, no seeded file is written.
    # ``model`` is omitted so the agent inherits the session model; set
    # model="providerID/modelID" only with a real id.
    ctx.register_agent(
        AgentSpec(
            key="__NAME__-helper",
            name="__NAME__ helper",
            description="Example memory agent from the scaffold",
            posture="read_only",
            identity_md="# __NAME__ helper\\nYou help with the example items.",
        )
    )

    # Skill shipped in skills/<name>/SKILL.md. Anchor source_dir at this
    # file: a relative path would resolve against the process cwd.
    ctx.register_skill(
        SkillSpec(
            name="__NAME__",
            source_dir=Path(__file__).parent / "skills" / "__NAME__",
        )
    )

    def list_items(request):
        return {"items": list(_ITEMS)}

    def mark_done(request):
        item_id = str(request.path_params.get("item_id", ""))
        for item in _ITEMS:
            if item["id"] == item_id:
                item["done"] = True
        # Retained frame: the panel re-fetches GET /items on this kind
        # (see ``refresh_on`` in the panel data below).
        ctx.publish_plugin("items-changed", {"item_id": item_id}, retained=True)
        return {"item_id": item_id, "done": True}

    ctx.register_route("GET", "/items", list_items)
    ctx.register_route("POST", "/items/{item_id}/done", mark_done)
    ctx.register_ui_panel(
        client="both",
        slot="side-panel",
        kind="list",
        panel_id="items",
        order=10,
        data={"route": "/items", "refresh_on": "items-changed"},
        actions=[
            {
                "id": "done",
                "label": "Mark done",
                "route": "/items/{item_id}/done",
                "method": "POST",
                "scope": "item",
            }
        ],
    )
'''

_SCAFFOLD_TEST_PY = '''"""Smoke test: load this scaffold via PluginManager from a tmp home."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path


def test_scaffold_loads_contributions_and_routes() -> None:
    src = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        dest = home / "plugins" / src.name
        shutil.copytree(
            src, dest, ignore=shutil.ignore_patterns("tests", "__pycache__")
        )
        os.environ["NOVA_HOME"] = str(home)
        from nova.settings import get_settings

        get_settings.cache_clear()
        from nova.plugins import manager

        manager.PluginManager._instance = None
        asyncio.run(manager.ensure_plugins_loaded())
        mgr = manager.PluginManager.get_shared()
        contributions = mgr.contributions()
        panels = {item["id"] for item in contributions}
        panel_actions = {
            action["id"]
            for item in contributions
            if item["id"] == "items"
            for action in (item.get("actions") or [])
        }
        routes = {(r["method"], r["path"]) for r in mgr.routes()}
        agents = {a["key"] for a in mgr.memory_agents()}
        skill_files = [p for d in mgr.skill_dirs() for p in d.rglob("SKILL.md")]
        manager.PluginManager._instance = None
        get_settings.cache_clear()
    assert "items" in panels
    assert "done" in panel_actions  # the panel action button is attached
    assert ("GET", "/items") in routes
    assert ("POST", "/items/{item_id}/done") in routes
    assert agents  # the example memory agent registered
    assert skill_files  # the scaffolded skill loads
'''


async def new_plugin(
    name: str,
    settings: Settings,
    directory: str | Path | None = None,
    force: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Scaffold a runnable panel plugin and return the process exit code.

    The scaffold ships a ``plugin.toml`` with a ``[[contributions.ui]]``
    side-panel list example, a ``plugin.py`` registering a memory agent,
    ``GET /items`` / ``POST /items/{item_id}/done`` routes and a
    ``register_ui_panel`` panel that refreshes on the retained
    ``items-changed`` frame published by the POST handler, a skill
    registered from ``skills/<name>/SKILL.md``, and a self-contained
    example test under ``tests/``.

    Args:
        name: Plugin name (``[a-z0-9][a-z0-9_-]*``).
        settings: Unused; kept so every plugin command takes settings.
        directory: Destination directory, default ``./<name>`` (pass
            ``--dir $NOVA_HOME/plugins/<name>`` to scaffold in place).
        force: Replace an existing destination directory. Without it an
            existing directory is refused.
    """
    del settings
    out = out or sys.stdout
    err = err or sys.stderr
    if not _PLUGIN_NAME_RE.match(name):
        err.write(f"new: invalid plugin name {name!r} (use [a-z0-9][a-z0-9_-]*)\n")
        return EXIT_ERROR
    dest = Path(directory).expanduser() if directory is not None else Path.cwd() / name
    if dest.exists():
        if not force:
            err.write(f"new: {dest} exists; refusing to overwrite (use --force)\n")
            return EXIT_ERROR
        shutil.rmtree(dest, ignore_errors=True)
    # Built without a version literal: tests/test_version_consistency.py reserves
    # quoted x.y.z strings in nova/ for the package version.
    scaffold_version = ".".join(("0", "1", "0"))
    manifest = (
        f'name = "{name}"\n'
        f'version = "{scaffold_version}"\n'
        "enabled = true\n"
        "\n"
        "# Declarative panel descriptor; the manifest wins over a\n"
        "# register_ui_panel() call with the same id (see plugin.py).\n"
        "[[contributions.ui]]\n"
        'id = "items"\n'
        'client = "both"\n'
        'slot = "side-panel"\n'
        'kind = "list"\n'
        "order = 10\n"
        "\n"
        "[contributions.ui.data]\n"
        'route = "/items"\n'
        'refresh_on = "items-changed"\n'
        "\n"
        "[[contributions.ui.actions]]\n"
        'id = "done"\n'
        'label = "Mark done"\n'
        'route = "/items/{item_id}/done"\n'
        'method = "POST"\n'
        'scope = "item"\n'
    )
    module = _SCAFFOLD_PLUGIN_PY.replace("__NAME__", name)
    skill = f"# {name}\n\nOne sentence explaining what this skill teaches the agent.\n"
    readme = (
        f"# {name}\n\n"
        f"A Nova panel plugin scaffolded with `nova plugins new {name}`.\n\n"
        "It registers a memory agent, a skill, `GET /items` and\n"
        "`POST /items/{item_id}/done` routes, and a `list` panel in the\n"
        "`side-panel` slot (GUI right panel / TUI sidebar). The POST handler\n"
        "publishes a retained `items-changed` frame so the panel refreshes.\n\n"
        "```bash\n"
        f"nova plugins validate {name}   # static check, plugin.py is not imported\n"
        "nova plugins doctor            # load diagnostics and hints\n"
        "pytest tests/                  # example PluginManager smoke test\n"
        "```\n"
    )
    files = {
        "plugin.toml": manifest,
        "plugin.py": module,
        f"skills/{name}/SKILL.md": skill,
        "tests/test_plugin.py": _SCAFFOLD_TEST_PY,
        "README.md": readme,
    }
    try:
        for relative, content in files.items():
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    except OSError as error:
        err.write(f"new: cannot write to {dest}: {error}\n")
        return EXIT_ERROR
    for relative in files:
        out.write(f"Created {dest / relative}\n")
    return EXIT_OK
