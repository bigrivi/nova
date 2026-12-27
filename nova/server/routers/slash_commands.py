"""Slash-command discovery for the Web composer.

Returns custom commands and skills (with bodies) for a workspace; the client
expands placeholders itself, mirroring the TUI. Discovery follows TUI
semantics (``tui/src/lib/custom-commands.ts`` /
``tui/src/lib/skill-commands.ts``), not the server's SkillService scan: only
files are read, every failure is fail-open per file, and missing directories
yield empty lists.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Depends

from nova.server.deps import get_session_service, get_settings
from nova.server.fs_browse import remote_fs_roots
from nova.server.session_service import SessionService
from nova.settings import Settings

router = APIRouter()

MAX_BODY_BYTES = 25000


def _read_truncated(path: Path) -> str | None:
    """Read *path* truncated to ``MAX_BODY_BYTES`` utf-8 bytes, or None."""
    try:
        return path.read_bytes()[:MAX_BODY_BYTES].decode("utf-8", errors="ignore")
    except OSError:
        return None


def describe_body(body: str) -> str:
    """One-line summary of *body*, mirroring TUI ``describeCustomCommand``."""
    lines = body.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        close = next(
            (i for i in range(1, len(lines)) if lines[i].strip() == "---"),
            -1,
        )
        if close == -1:
            return ""
        start = close + 1
    for line in lines[start:]:
        trimmed = line.strip()
        if not trimmed:
            continue
        stripped = re.sub(r"^[#>*`\s]+", "", trimmed)
        stripped = re.sub(r"[*`]", "", stripped)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        return stripped[:80]
    return ""


def _list_markdown_files(directory: Path) -> list[Path]:
    """Recursive ``.md`` files under *directory*, skipping dotfiles/dotdirs,
    sorted by relative path so same-name collisions resolve deterministically.
    """
    found: list[Path] = []
    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    stack.append(entry)
                elif entry.is_file() and entry.suffix.lower() == ".md":
                    found.append(entry)
            except OSError:
                continue
    return sorted(found, key=lambda p: str(p.relative_to(directory)))


def _commands_in(directory: Path, scope: str, seen: set[str]) -> list[dict]:
    """Custom commands from one directory, first by relative path wins."""
    commands: list[dict] = []
    for path in _list_markdown_files(directory):
        name = path.stem.lower()
        if not name or name in seen:
            continue
        body = _read_truncated(path)
        if body is None:
            continue
        seen.add(name)
        commands.append(
            {
                "name": name,
                "description": describe_body(body),
                "body": body.strip(),
                "scope": scope,
            }
        )
    return commands


def discover_commands(workspace: Path, home: Path) -> list[dict]:
    """Custom commands: project (``<ws>/.nova/commands``) wins over user."""
    seen: set[str] = set()
    return _commands_in(workspace / ".nova" / "commands", "project", seen) + (
        _commands_in(home / "commands", "user", seen)
    )


def _strip_quotes(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _parse_skill(raw: str, fallback_name: str) -> tuple[str, str, str]:
    """Minimal frontmatter parse (top-level name/description, quotes stripped).

    Returns ``(name, description, body)`` with the frontmatter block removed;
    description falls back to the body's first non-empty line.
    """
    lines = raw.splitlines()
    name = ""
    description = ""
    body = raw
    if lines and lines[0].strip() == "---":
        close = next(
            (i for i in range(1, len(lines)) if lines[i].strip() == "---"),
            -1,
        )
        if close != -1:
            for line in lines[1:close]:
                if not line.strip() or line[0].isspace():
                    continue
                match = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(.*)$", line)
                if not match:
                    continue
                key = match.group(1).lower()
                value = _strip_quotes(match.group(2))
                if key == "name":
                    name = value
                elif key == "description":
                    description = value
            body = "\n".join(lines[close + 1 :]).lstrip("\n")
    return name or fallback_name, description or describe_body(body), body


def _skills_in(directory: Path, scope: str, seen: set[str]) -> list[dict]:
    """Skills from one directory: ``<id>/SKILL.md`` and flat ``<id>.md``."""
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    skills: list[dict] = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                try:
                    inner = list(entry.iterdir())
                except OSError:
                    continue
                match = next(
                    (p for p in inner if p.name.lower() == "skill.md"),
                    None,
                )
                if match is None:
                    continue
                skill_path, path_name = match, entry.name
            elif entry.is_file() and entry.suffix.lower() == ".md":
                skill_path, path_name = entry, entry.stem
            else:
                continue
        except OSError:
            continue
        skill_id = path_name.strip().lower()
        if not skill_id or skill_id in seen:
            continue
        raw = _read_truncated(skill_path)
        if raw is None:
            continue
        seen.add(skill_id)
        name, description, body = _parse_skill(raw, path_name)
        skills.append(
            {
                "id": skill_id,
                "name": name,
                "description": description,
                "body": body,
                "scope": scope,
            }
        )
    return skills


def discover_skills(workspace: Path, home: Path) -> list[dict]:
    """Menu skills: project (``<ws>/.nova/skills``) wins over user."""
    seen: set[str] = set()
    return _skills_in(workspace / ".nova" / "skills", "project", seen) + (
        _skills_in(home / "skills", "user", seen)
    )


def discover_slash_commands(workspace: Path, home: Path) -> dict[str, list[dict]]:
    """All slash commands and skills discoverable from *workspace*/*home*."""
    return {
        "commands": discover_commands(workspace, home),
        "skills": discover_skills(workspace, home),
    }


def _validated_workspace_dir(workspace_dir: str | None, settings: Settings) -> Path:
    """Resolve a client-supplied workspace, falling back to the default.

    Trust boundary: the query is client input, so it is honoured only under
    the server's home (which contains the default workspace) or a configured
    ``fs_roots`` entry — the same roots remote directory browsing exposes.
    Anything else falls back to ``settings.workspace_dir`` rather than being
    read as an arbitrary project tree.
    """
    if not workspace_dir or not workspace_dir.strip():
        return settings.workspace_dir
    candidate = Path(workspace_dir).expanduser().resolve()
    roots = [settings.home.resolve(), *remote_fs_roots(settings.fs_roots)]
    if any(candidate.is_relative_to(root) for root in roots):
        return candidate
    return settings.workspace_dir


@router.get("/api/slash-commands")
async def slash_commands(
    session_id: str | None = None,
    workspace_dir: str | None = None,
    sessions: SessionService = Depends(get_session_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Custom commands and skills for the composer's slash menu.

    Workspace resolution: the session's stored workspace first, then a
    validated ``workspace_dir`` query, then the server default workspace.
    Fail-open: an unknown session, a missing directory or a bad file yields
    whatever could be discovered, never a 500.
    """
    workspace: Path | None = None
    if session_id:
        try:
            stored = await sessions.workspace_of(session_id)
        except FileNotFoundError:
            stored = None
        if stored:
            workspace = Path(stored).expanduser()
    if workspace is None:
        workspace = _validated_workspace_dir(workspace_dir, settings)
    payload = discover_slash_commands(workspace, settings.home)
    return {"commands": payload["commands"], "skills": payload["skills"]}
