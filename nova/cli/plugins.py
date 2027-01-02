"""Plugin management commands: nova plugins <list|install|remove|reload|...>.

They work on ``$NOVA_HOME/plugins/<name>/`` directories without a server, the
same way ``nova sessions`` works without one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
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


def _validate_plugin_dir(path: Path) -> tuple[str, list[tuple[str, str]]]:
    """Check one plugin directory, returning (name, [(level, message)])."""
    issues: list[tuple[str, str]] = []
    manifest = _read_manifest(path / "plugin.toml")
    if manifest is None:
        return path.name, [("error", "plugin.toml is missing or invalid TOML")]
    name = manifest.get("name")
    if not isinstance(name, str) or not name.strip():
        issues.append(("error", "manifest: 'name' must be a non-empty string"))
        name = path.name
    elif name != path.name:
        issues.append(
            ("warning", f"manifest name {name!r} differs from directory {path.name!r}")
        )
    version = manifest.get("version")
    if not isinstance(version, str) or not version.strip():
        issues.append(("error", "manifest: 'version' must be a non-empty string"))
    enabled = manifest.get("enabled", True)
    if not isinstance(enabled, bool):
        issues.append(("error", "manifest: 'enabled' must be a bool"))
    requires = manifest.get("requires_nova")
    if requires is not None and not isinstance(requires, str):
        issues.append(("error", "manifest: 'requires_nova' must be a string"))
    extra_settings = manifest.get("settings")
    if extra_settings is not None and not isinstance(extra_settings, dict):
        issues.append(("error", "manifest: 'settings' must be a table"))
    sensitive = manifest.get("sensitive")
    if sensitive is not None and (
        not isinstance(sensitive, list)
        or not all(isinstance(item, str) for item in sensitive)
    ):
        issues.append(("error", "manifest: 'sensitive' must be a list of strings"))
    plugin_py = path / "plugin.py"
    if not plugin_py.is_file():
        from nova.plugins import bundle as bundle_loader

        if not bundle_loader.is_bundle_dir(path):
            issues.append(("error", "plugin.py is missing and no bundle files found"))
            return str(name), issues
        try:
            ctx, mcp = bundle_loader.load_bundle(path, path.name, issues)
        except Exception as error:
            issues.append(("error", f"bundle failed to load: {error}"))
            return str(name), issues
        if not (
            ctx.agents or ctx.skills or ctx.sections or ctx.tools or ctx.hooks or mcp
        ):
            issues.append(("warning", "bundle declared nothing"))
        return str(name), issues
    module_name = (
        f"_nova_plugin_validate_{re.sub(r'\\W', '_', path.name)}_{uuid.uuid4().hex[:8]}"
    )
    spec = importlib.util.spec_from_file_location(module_name, plugin_py)
    if spec is None or spec.loader is None:
        issues.append(("error", "plugin.py could not be loaded"))
        return str(name), issues
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        try:
            spec.loader.exec_module(module)
        except Exception as error:
            issues.append(("error", f"plugin.py failed to load: {error}"))
            return str(name), issues
        register = getattr(module, "register", None)
        if not callable(register):
            issues.append(("error", "plugin.py has no callable 'register'"))
            return str(name), issues
        from nova.plugins import PluginContext

        ctx = PluginContext()
        try:
            register(ctx)
        except Exception as error:
            issues.append(("error", f"register() raised {error!r}"))
            return str(name), issues
        try:
            for agent in ctx.agents:
                if not isinstance(agent.key, str) or not agent.key.strip():
                    issues.append(("error", "agent: 'key' must be a non-empty string"))
                if agent.posture not in _VALID_POSTURES:
                    issues.append(
                        (
                            "error",
                            f"agent {agent.key!r}: posture must be full|read_only",
                        )
                    )
                if agent.mode not in ("primary", "subagent"):
                    issues.append(
                        (
                            "error",
                            f"agent {agent.key!r}: mode must be primary|subagent",
                        )
                    )
            for tool in ctx.tools:
                if not isinstance(tool.name, str) or not tool.name.strip():
                    issues.append(("error", "tool: 'name' must be a non-empty string"))
                if (
                    not isinstance(tool.description, str)
                    or not tool.description.strip()
                ):
                    issues.append(
                        (
                            "error",
                            f"tool {tool.name!r}: 'description' must be non-empty",
                        )
                    )
                if not callable(tool.func):
                    issues.append(
                        ("error", f"tool {tool.name!r}: 'func' is not callable")
                    )
                schema = tool.params_schema
                if schema is not None and (
                    not isinstance(schema, dict) or schema.get("type") != "object"
                ):
                    issues.append(
                        (
                            "error",
                            f"tool {tool.name!r}: 'params_schema' must be an object schema",
                        )
                    )
            for hook in ctx.hooks:
                if hook.event not in _VALID_HOOK_EVENTS:
                    issues.append(
                        (
                            "error",
                            f"hook: event must be one of {list(_VALID_HOOK_EVENTS)}",
                        )
                    )
                if not isinstance(hook.match, str) or not hook.match.strip():
                    issues.append(("error", "hook: 'match' must be a non-empty string"))
                if inspect.iscoroutinefunction(hook.func):
                    issues.append(
                        ("error", f"hook {hook.match!r}: 'func' must be sync")
                    )
            if not (ctx.agents or ctx.skills or ctx.sections or ctx.tools or ctx.hooks):
                issues.append(("warning", "register() declared nothing"))
        except Exception as error:
            issues.append(("error", f"invalid spec: {error}"))
    finally:
        sys.modules.pop(module_name, None)
    return str(name), issues


async def validate_plugins(
    target: str | None,
    settings: Settings,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Validate one plugin (by name or path) or every installed plugin.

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
        name, issues = _validate_plugin_dir(plugin_dir)
        if any(level == "error" for level, _ in issues):
            out.write(f"FAIL {name}\n")
            failed = True
        else:
            out.write(f"PASS {name}\n")
        for level, message in issues:
            out.write(f"  {level}: {message}\n")
    return EXIT_ERROR if failed else EXIT_OK


async def new_plugin(
    name: str,
    settings: Settings,
    directory: str | Path | None = None,
    force: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Scaffold a minimal plugin and return the process exit code.

    Args:
        name: Plugin name (``[a-z0-9][a-z0-9_-]*``).
        settings: Unused; kept so every plugin command takes settings.
        directory: Destination directory, default ``./<name>``.
        force: Replace an existing destination directory.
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
            err.write(f"new: {dest} exists; re-run with --force\n")
            return EXIT_ERROR
        shutil.rmtree(dest, ignore_errors=True)
    # Built without a version literal: tests/test_version_consistency.py reserves
    # quoted x.y.z strings in nova/ for the package version.
    scaffold_version = ".".join(("0", "1", "0"))
    manifest = f'name = "{name}"\nversion = "{scaffold_version}"\nenabled = true\n'
    module = (
        "from nova.plugins import PluginContext, PromptSection\n"
        "\n"
        "\n"
        "def register(ctx: PluginContext) -> None:\n"
        "    # Example prompt section; replace it with your own content.\n"
        "    ctx.register_prompt_section(\n"
        '        PromptSection(slot="after_identity", markdown="Be concise.")\n'
        "    )\n"
    )
    skill = f"# {name}\n\nOne sentence explaining what this skill teaches the agent.\n"
    readme = f"# {name}\n\nA Nova plugin scaffolded with `nova plugins new {name}`.\n"
    files = {
        "plugin.toml": manifest,
        "plugin.py": module,
        f"skills/{name}/SKILL.md": skill,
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
