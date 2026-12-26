"""Export legacy DB ``agents`` rows into user-scope definition files.

One-shot migration for databases created before the file catalog: each
non-ghost row becomes ``$NOVA_HOME/agents/<key>/IDENTITY.md`` with its columns
mapped to frontmatter. Builtin rows (``main``/``plan``) are exported only when
they carry overrides (model/provider/reasoning_effort/tools/workspace_dir);
otherwise the packaged builtin definition wins. The persona body is preserved
from an existing ``agents/<key>/IDENTITY.md`` when one is present.
``agent_parents`` edges are ignored (file-based agents have no parents). The
database file is backed up before anything is written, existing files are
never overwritten unless *force*, and the run is a no-op when the legacy
tables are gone.

Run as ``python -m nova.cli.migrate_agents_to_files [--force]``.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

from nova.config.agent_import import AGENT_KEY_RE

_BUILTIN_KEYS = frozenset({"main", "plan"})


def _is_ghost(row: dict[str, Any], home: Path) -> bool:
    """Whether *row* is a placeholder with no route and no persona body."""
    persona = home / "agents" / str(row["key"]) / "IDENTITY.md"
    has_persona = persona.is_file() and bool(
        persona.read_text(encoding="utf-8").strip()
    )
    return (
        str(row.get("name") or "") == str(row["key"])
        and not str(row.get("model") or "").strip()
        and not str(row.get("provider") or "").strip()
        and not has_persona
    )


def _tools(row: dict[str, Any]) -> list[str] | None:
    """Parse the legacy JSON ``tools`` column into a name list."""
    raw = row.get("tools")
    if not raw:
        return None
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None
    names = [str(name) for name in parsed if str(name).strip()]
    return names or None


def _builtin_has_overrides(row: dict[str, Any]) -> bool:
    """Whether a builtin row carries settings worth keeping as a user override."""
    return any(
        str(row.get(column) or "").strip()
        for column in (
            "model",
            "provider",
            "reasoning_effort",
            "tools",
            "workspace_dir",
        )
    )


def export_legacy_agent_rows(
    rows: list[dict[str, Any]], home: Path, *, force: bool = False
) -> dict[str, list[str]]:
    """Write legacy ``agents`` rows as user-scope definition files.

    A bare legacy persona file is migrated in place (frontmatter added, body
    kept). Anything that already carries frontmatter is a migrated definition
    and is left alone unless *force* asks for a re-merge.

    Args:
        rows: Legacy ``agents`` table rows as dicts.
        home: Nova home directory.
        force: Re-merge definitions that already carry frontmatter.

    Returns:
        ``{"exported": [...], "skipped": [...]}`` key lists.
    """
    from nova.agent.catalog import read_identity_body, render_definition

    exported: list[str] = []
    skipped: list[str] = []
    for row in rows:
        key = str(row["key"] or "")
        if not AGENT_KEY_RE.match(key):
            skipped.append(key)
            continue
        if key in _BUILTIN_KEYS and not _builtin_has_overrides(row):
            skipped.append(key)
            continue
        if _is_ghost(row, home):
            skipped.append(key)
            continue
        destination = home / "agents" / key / "IDENTITY.md"
        body = ""
        if destination.is_file():
            existing_text = destination.read_text(encoding="utf-8")
            if existing_text.lstrip().startswith("---") and not force:
                skipped.append(key)
                continue
            body = read_identity_body(destination)
        frontmatter: dict[str, Any] = {
            "name": str(row.get("name") or key),
            "description": str(row.get("description") or ""),
            "mode": str(row.get("mode") or "subagent"),
            "posture": str(row.get("posture") or "read_only"),
        }
        provider = str(row.get("provider") or "").strip()
        model = str(row.get("model") or "").strip()
        if provider and model:
            frontmatter["model"] = f"{provider}/{model}"
        elif model:
            frontmatter["model"] = model
        elif provider:
            frontmatter["provider"] = provider
        effort = row.get("reasoning_effort")
        if effort:
            frontmatter["reasoning_effort"] = str(effort)
        tools = _tools(row)
        if tools:
            frontmatter["tools"] = tools
        workspace = row.get("workspace_dir")
        if workspace:
            frontmatter["workspace_dir"] = str(workspace)
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.parent / f".{destination.name}.tmp"
        tmp.write_text(render_definition(frontmatter, body), encoding="utf-8")
        tmp.replace(destination)
        exported.append(key)
    return {"exported": exported, "skipped": skipped}


def migrate_agents_to_files(
    db_path: Path | None = None,
    home: Path | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Export legacy agent rows under *home* to definition files.

    Args:
        db_path: Legacy database path; defaults to ``<home>/nova.db``.
        home: Nova home directory; defaults to the current settings home.
        force: Overwrite existing definition files.

    Returns:
        Summary with ``exported``/``skipped`` key lists, ``backup`` path or
        None, and ``ran`` whether the legacy table was present.
    """
    if home is None:
        from nova.settings import get_settings

        home = get_settings().home
    database = db_path or (home / "nova.db")
    summary: dict[str, Any] = {
        "ran": False,
        "exported": [],
        "skipped": [],
        "backup": None,
    }
    if not database.is_file():
        return summary
    conn = sqlite3.connect(str(database))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'agents'"
            )
        }
        if "agents" not in tables:
            return summary
        summary["ran"] = True
        rows = [dict(row) for row in conn.execute("SELECT * FROM agents")]
    finally:
        conn.close()

    def _eligible(row: dict[str, Any]) -> bool:
        key = str(row["key"] or "")
        if not AGENT_KEY_RE.match(key):
            return False
        if key in _BUILTIN_KEYS and not _builtin_has_overrides(row):
            return False
        if _is_ghost(row, home):
            return False
        path = home / "agents" / key / "IDENTITY.md"
        if not path.is_file():
            return True
        return force or not path.read_text(encoding="utf-8").lstrip().startswith("---")

    pending = [row for row in rows if _eligible(row)]
    if pending:
        backup = database.with_name(f"{database.name}.bak-agents-{int(time.time())}")
        shutil.copy2(database, backup)
        summary["backup"] = str(backup)

    outcome = export_legacy_agent_rows(rows, home, force=force)
    summary["exported"] = outcome["exported"]
    summary["skipped"] = outcome["skipped"]
    return summary


def main() -> int:
    """CLI entry point: export legacy agents to files under ``$NOVA_HOME``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    summary = migrate_agents_to_files(force=args.force)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
