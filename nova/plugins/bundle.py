"""Load a code-free plugin bundle from a directory layout.

A bundle is ``plugins/<name>/`` without ``plugin.py`` but with at least one of
``skills/``, ``agents/``, ``hooks.json``, ``mcp.json``. ``plugin.toml`` stays
the manifest. A directory that has ``plugin.py`` never goes through here.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import yaml

from nova.config.agent_import import (
    AGENT_KEY_RE,
    AgentImportError,
    parse_agent_markdown,
)
from nova.plugins.context import AgentSpec, HookSpec, PluginContext, SkillSpec

log = logging.getLogger(__name__)

_BUNDLE_FILES = ("skills", "agents", "hooks.json", "mcp.json")
_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n(?P<frontmatter>.*?)(?:\r?\n)---[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)


def is_bundle_dir(entry: Path) -> bool:
    """A directory is a bundle when it has no ``plugin.py`` but carries bundle files."""
    if (entry / "plugin.py").is_file():
        return False
    return any((entry / name).exists() for name in _BUNDLE_FILES)


def bundle_mtime(entry: Path) -> int:
    """Newest mtime under the bundle files, for the plugin marker."""
    latest = 0
    for name in _BUNDLE_FILES:
        path = entry / name
        if path.is_file():
            try:
                latest = max(latest, int(path.stat().st_mtime))
            except OSError:
                pass
        elif path.is_dir():
            for child in sorted(path.rglob("*")):
                if not child.is_file():
                    continue
                try:
                    latest = max(latest, int(child.stat().st_mtime))
                except OSError:
                    pass
    return latest


def _frontmatter_parents(text: str) -> list[str] | None:
    """``parents`` from the agent file's frontmatter, or None when absent."""
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return None
    try:
        loaded = yaml.safe_load(match.group("frontmatter")) or {}
    except yaml.YAMLError:
        return None
    if not isinstance(loaded, dict):
        return None
    raw = loaded.get("parents")
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return None
    parents = [str(item).strip() for item in raw if str(item).strip()]
    return parents or None


def _load_skills(entry: Path, ctx: PluginContext, plugin_name: str) -> None:
    root = entry / "skills"
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if not (child / "SKILL.md").is_file():
            log.warning(
                "Plugin '%s': skipping skill '%s': SKILL.md is missing",
                plugin_name,
                child.name,
            )
            continue
        ctx.register_skill(SkillSpec(name=child.name, source_dir=child))


def _load_agents(entry: Path, ctx: PluginContext, plugin_name: str) -> None:
    root = entry / "agents"
    if not root.is_dir():
        return
    for path in sorted(root.glob("*.md")):
        key = path.stem
        if not AGENT_KEY_RE.match(key):
            log.warning(
                "Plugin '%s': skipping agent '%s': invalid agent key",
                plugin_name,
                path.name,
            )
            continue
        try:
            text = path.read_text(encoding="utf-8")
            parsed = parse_agent_markdown(text)
        except (OSError, AgentImportError):
            log.warning(
                "Plugin '%s': skipping agent '%s': cannot parse",
                plugin_name,
                path.name,
                exc_info=True,
            )
            continue
        tools = [name for name, allowed in parsed.tools.items() if allowed]
        ctx.register_agent(
            AgentSpec(
                key=key,
                name=parsed.name or key,
                description=parsed.description,
                posture=parsed.posture,
                tools=tools or None,
                identity_md=parsed.body,
                parents=_frontmatter_parents(text) or ["main"],
            )
        )


def _before_deny(reason: str) -> Any:
    def func(ctx: object) -> object:
        return {"deny": reason}

    return func


def _after_replace(pairs: list[tuple[str, str]]) -> Any:
    def func(ctx: Any) -> object:
        content = getattr(ctx, "content", "")
        if not isinstance(content, str):
            content = ""
        for old, new in pairs:
            content = content.replace(old, new)
        return {"content": content}

    return func


def _load_hooks(entry: Path, ctx: PluginContext, plugin_name: str) -> None:
    path = entry / "hooks.json"
    if not path.is_file():
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning(
            "Plugin '%s': ignoring invalid hooks.json", plugin_name, exc_info=True
        )
        return
    items = raw.get("hooks") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        log.warning("Plugin '%s': ignoring hooks.json: not a list", plugin_name)
        return
    for item in items:
        if not isinstance(item, dict):
            log.warning("Plugin '%s': skipping hook: not an object", plugin_name)
            continue
        event = item.get("event")
        match = item.get("match")
        if (
            event not in ("tool.before", "tool.after")
            or not isinstance(match, str)
            or not match
        ):
            log.warning("Plugin '%s': skipping hook: bad event/match", plugin_name)
            continue
        if event == "tool.before":
            reason = item.get("deny")
            if not isinstance(reason, str) or not reason:
                log.warning(
                    "Plugin '%s': skipping before-hook: 'deny' is missing", plugin_name
                )
                continue
            ctx.register_hook(
                HookSpec(
                    event=event,
                    match=match,
                    func=_before_deny(reason),
                    description="bundle hook",
                )
            )
        else:
            raw_pairs = item.get("content_replace")
            if not isinstance(raw_pairs, list) or not raw_pairs:
                log.warning(
                    "Plugin '%s': skipping after-hook: 'content_replace' is missing",
                    plugin_name,
                )
                continue
            pairs: list[tuple[str, str]] = []
            for pair in raw_pairs:
                if (
                    isinstance(pair, (list, tuple))
                    and len(pair) == 2
                    and isinstance(pair[0], str)
                    and isinstance(pair[1], str)
                ):
                    pairs.append((pair[0], pair[1]))
            if not pairs:
                log.warning(
                    "Plugin '%s': skipping after-hook: no valid pairs", plugin_name
                )
                continue
            ctx.register_hook(
                HookSpec(
                    event=event,
                    match=match,
                    func=_after_replace(pairs),
                    description="bundle hook",
                )
            )


def _load_mcp(entry: Path, plugin_name: str) -> dict[str, dict]:
    """Bundle ``mcp.json``: ``{server: config}`` like config.json's ``mcp_servers``."""
    path = entry / "mcp.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning(
            "Plugin '%s': ignoring invalid mcp.json", plugin_name, exc_info=True
        )
        return {}
    if not isinstance(raw, dict):
        log.warning("Plugin '%s': ignoring mcp.json: not an object", plugin_name)
        return {}
    servers: dict[str, dict] = {}
    for name, config in raw.items():
        if not isinstance(name, str) or not name or not isinstance(config, dict):
            log.warning("Plugin '%s': skipping MCP server '%s'", plugin_name, name)
            continue
        servers[name] = config
    return servers


def load_bundle(entry: Path, plugin_name: str) -> tuple[PluginContext, dict[str, dict]]:
    """Parse a bundle directory into a context plus MCP server configs."""
    ctx = PluginContext()
    _load_skills(entry, ctx, plugin_name)
    _load_agents(entry, ctx, plugin_name)
    _load_hooks(entry, ctx, plugin_name)
    return ctx, _load_mcp(entry, plugin_name)
