"""Frontmatter helpers shared by the skill extractor and legacy skill migration.

Nova's older skill extractor wrote ``version: N`` markers without a YAML
frontmatter block. Nova's scanner requires ``---`` frontmatter, so those files
were silently skipped. These helpers render canonical skill markdown and
upgrade legacy files in place, keeping their body and revision number.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n(?P<fields>.*?)(?:\r?\n)---[ \t]*(?:\r?\n|\Z)",
    re.DOTALL,
)
_LEGACY_VERSION_RE = re.compile(r"\Aversion:\s*(?P<version>\d+)\s*(?:\r?\n|$)")
_DESCRIPTION_LIMIT = 240


def _collapse(text: str) -> str:
    """Collapse whitespace in a single-line frontmatter value."""
    return " ".join(text.split())


def _parse_fields(block: str) -> dict[str, str]:
    """Read top-level ``key: value`` pairs from a frontmatter block."""
    fields: dict[str, str] = {}
    for line in block.splitlines():
        if not line.strip() or line[:1].isspace() or ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        fields[key.strip().lower()] = value
    return fields


def _strip_legacy_version(text: str) -> tuple[str, int]:
    """Remove a leading legacy ``version: N`` header and return the remainder."""
    legacy = _LEGACY_VERSION_RE.match(text)
    if legacy is None:
        return text, 0
    return text[legacy.end() :].lstrip("\r\n"), int(legacy.group("version"))


def split_skill_text(text: str) -> tuple[dict[str, str], str]:
    """Split a SKILL.md text into frontmatter fields and body.

    Handles a legacy ``version: N`` header before frontmatter or as the only
    header, and a real frontmatter block left behind after a legacy header.

    Args:
        text: Full markdown text.

    Returns:
        The parsed top-level frontmatter fields (empty when absent) and the
        body following the frontmatter block (or the whole text when absent).
    """
    remainder, legacy_version = _strip_legacy_version(text)
    fields: dict[str, str] = {}
    match = _FRONTMATTER_RE.match(remainder)
    if match is not None:
        fields = _parse_fields(match.group("fields"))
        body = remainder[match.end() :].lstrip("\r\n")
    else:
        body = remainder
    nested = _FRONTMATTER_RE.match(body)
    if nested is not None:
        fields = {**fields, **_parse_fields(nested.group("fields"))}
        body = body[nested.end() :]
    if legacy_version and "version" not in fields:
        fields["version"] = str(legacy_version)
    return fields, body


def skill_body(text: str) -> str:
    """Return the skill body without frontmatter or a legacy version marker."""
    _fields, body = split_skill_text(text)
    return body.lstrip("\r\n")


def skill_description(text: str, fallback: str) -> str:
    """Read a skill's frontmatter description, deriving one when absent."""
    fields, _body = split_skill_text(text)
    return fields.get("description") or derive_description(skill_body(text), fallback)


def skill_version(text: str) -> int:
    """Return the revision number from frontmatter or a legacy header, else 0."""
    fields, _body = split_skill_text(text)
    raw = fields.get("version")
    return int(raw) if raw and raw.isdigit() else 0


_LIST_LINE_RE = re.compile(r"^\d+[.)]\s+")


def derive_description(body: str, fallback: str) -> str:
    """Derive a one-line description from a headless skill body.

    Prefers the first plain prose line (skipping headings, bullets, quotes and
    code) so old skills get a useful catalog entry; falls back to the heading
    text or *fallback*.
    """
    heading = ""
    in_code = False
    for index, raw_line in enumerate(body.splitlines()):
        if index >= 40 and heading:
            break
        line = raw_line.strip()
        if line.startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code or not line or line == "---":
            continue
        if line.startswith("#"):
            if not heading:
                heading = line.lstrip("#").strip()
            continue
        if line.startswith(("- ", "* ", "+ ", ">", "|")) or _LIST_LINE_RE.match(line):
            continue
        description = _collapse(line)
        if description:
            return description[:_DESCRIPTION_LIMIT]
    return _collapse(heading) or fallback


def render_skill_markdown(name: str, content: str, version: int | None = None) -> str:
    """Normalize *content* into a SKILL.md with valid frontmatter.

    Existing frontmatter fields are kept when present; missing name/description
    are derived from the body. A legacy ``version: N`` header is folded into
    the new frontmatter rather than left in the body.

    Args:
        name: Skill directory name used when the content lacks a name.
        content: Raw skill markdown from the model or a legacy file.
        version: Revision to stamp; defaults to the content's version or 1.

    Returns:
        Complete SKILL.md text with a frontmatter block and final newline.
    """
    fields, body = split_skill_text(content)
    body = body.lstrip("\r\n").rstrip()
    resolved_name = fields.get("name") or name.strip() or "skill"
    description = fields.get("description") or derive_description(body, resolved_name)
    raw_version = fields.get("version")
    parsed_version = int(raw_version) if raw_version and raw_version.isdigit() else 0
    resolved_version = version if version is not None else parsed_version or 1
    header = (
        "---\n"
        f"name: {resolved_name}\n"
        f"description: {_collapse(description)}\n"
        f"version: {resolved_version}\n"
        "---\n\n"
    )
    return f"{header}{body}\n" if body else header


def migrate_legacy_skill_file(path: Path) -> bool:
    """Upgrade one legacy ``version: N`` SKILL.md to frontmatter in place.

    Files that already start with frontmatter, or that are malformed in other
    ways, are left untouched so the scanner still reports them.

    Args:
        path: Path to the SKILL.md file.

    Returns:
        True when the file was rewritten, False otherwise.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if text.startswith("---") or _LEGACY_VERSION_RE.match(text) is None:
        return False
    updated = render_skill_markdown(path.parent.name, text)
    if updated == text:
        return False
    try:
        path.write_text(updated, encoding="utf-8")
    except OSError as exc:
        log.warning("Could not migrate legacy skill %s: %s", path, exc)
        return False
    log.info("Migrated legacy skill %s to frontmatter", path.parent.name)
    return True


def migrate_legacy_skills(directory: Path) -> int:
    """Migrate every legacy skill under one skills directory.

    Args:
        directory: Root holding one subdirectory per skill.

    Returns:
        Number of SKILL.md files rewritten.
    """
    if not directory.is_dir():
        return 0
    migrated = 0
    try:
        children = sorted(directory.iterdir())
    except OSError as exc:
        log.warning("Could not scan legacy skills in %s: %s", directory, exc)
        return 0
    for child in children:
        if (
            child.is_dir()
            and (child / "SKILL.md").is_file()
            and migrate_legacy_skill_file(child / "SKILL.md")
        ):
            migrated += 1
    return migrated
