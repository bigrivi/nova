"""Plugin management commands: nova plugins <list|install|remove|reload>.

They work on ``$NOVA_HOME/plugins/<name>/`` directories without a server, the
same way ``nova sessions`` works without one.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path
from typing import TextIO

from nova.cli.console import EXIT_ERROR, EXIT_OK
from nova.settings import Settings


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


async def install_plugin(
    source: str,
    settings: Settings,
    force: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Install a plugin from a directory, a zip file or a git URL.

    Args:
        source: Local directory, ``.zip`` file or git URL.
        settings: Runtime settings, normally from ``get_settings()``.
        force: Replace the installed plugin of the same name.
        out: Stream for the report, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` when installed, ``1`` when the source is unusable, the name is
        taken, or the staged plugin lacks ``plugin.toml`` / ``plugin.py``.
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
        if dest.exists():
            if not force:
                err.write(f"install: {dest} exists; re-run with --force\n")
                return EXIT_ERROR
            shutil.rmtree(dest, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(staged, dest)
        except OSError as error:
            shutil.rmtree(dest, ignore_errors=True)
            err.write(f"install: cannot copy to {dest}: {error}\n")
            return EXIT_ERROR
        if not (dest / "plugin.toml").is_file() or not (dest / "plugin.py").is_file():
            shutil.rmtree(dest, ignore_errors=True)
            err.write(f"install: {name}: plugin.toml and plugin.py are both required\n")
            return EXIT_ERROR
    out.write(f"Installed {name} to {dest}\n")
    out.write("Restart Nova and open a new session to use it.\n")
    return EXIT_OK


async def remove_plugin(
    name: str,
    settings: Settings,
    keep_db: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Remove an installed plugin, and by default the agents it seeded.

    Args:
        name: Installed plugin directory name.
        settings: Runtime settings, normally from ``get_settings()``.
        keep_db: Leave the seeded agent rows (and their ``agents/<key>/``
            files) in place; only the plugin directory goes away.
        out: Stream for the report, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` when removed, ``1`` when no such plugin is installed.
    """
    from nova.config.service import ConfigService

    out = out or sys.stdout
    err = err or sys.stderr
    root = _plugins_root(settings)
    target = root / name
    if not target.is_dir():
        err.write(f"remove: no installed plugin {name!r}\n")
        return EXIT_ERROR
    agents: list[str] = []
    sidecar = root / ".seeded" / f"{name}.json"
    if sidecar.is_file():
        try:
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        if isinstance(payload, dict):
            raw = payload.get("agents")
            if isinstance(raw, list):
                agents = [str(key) for key in raw if str(key).strip()]
    removed: list[str] = []
    if not keep_db:
        service = ConfigService(settings)
        for key in agents:
            await service.delete_agent(key)
            shutil.rmtree(settings.home / "agents" / key, ignore_errors=True)
            removed.append(key)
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
