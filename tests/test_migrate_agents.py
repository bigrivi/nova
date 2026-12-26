"""Legacy DB agents export to definition files (migrate_agents_to_files)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from nova.cli.migrate_agents_to_files import migrate_agents_to_files


def _legacy_db(home):
    home.mkdir(parents=True, exist_ok=True)
    db_path = home / "nova.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE agents (key TEXT PRIMARY KEY, name TEXT NOT NULL,"
            " description TEXT DEFAULT '', model TEXT NOT NULL,"
            " provider TEXT NOT NULL, reasoning_effort TEXT, tools TEXT,"
            " workspace_dir TEXT, mode TEXT DEFAULT 'primary',"
            " posture TEXT DEFAULT 'full', created_at INTEGER NOT NULL,"
            " updated_at INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE agent_parents (child_key TEXT NOT NULL,"
            " parent_key TEXT NOT NULL, created_at INTEGER NOT NULL,"
            " PRIMARY KEY (child_key, parent_key))"
        )
        conn.execute(
            "INSERT INTO agents VALUES ('main', 'Nova', '', '', '', NULL, NULL,"
            " NULL, 'primary', 'full', 1, 1)"
        )
        conn.execute(
            "INSERT INTO agents VALUES ('helper-bot', 'Helper', 'a helper',"
            " 'm1', 'p1', 'high', '[\"read\", \"grep\"]', '/ws', 'subagent',"
            " 'read_only', 1, 1)"
        )
        conn.execute(
            "INSERT INTO agents VALUES ('ghost-bot', 'ghost-bot', '', '', '',"
            " NULL, NULL, NULL, 'primary', 'full', 1, 1)"
        )
        conn.execute("INSERT INTO agent_parents VALUES ('helper-bot', 'main', 1)")
    return db_path


def test_exports_non_ghost_rows_and_backs_up(tmp_path) -> None:
    home = tmp_path / ".nova"
    db_path = _legacy_db(home)
    persona = home / "agents" / "helper-bot" / "IDENTITY.md"

    summary = migrate_agents_to_files(db_path=db_path, home=home)

    assert summary["ran"] is True
    assert summary["exported"] == ["helper-bot"]
    assert "main" in summary["skipped"]
    assert "ghost-bot" in summary["skipped"]
    assert summary["backup"] and Path(summary["backup"]).is_file()
    text = persona.read_text(encoding="utf-8")
    assert "name: Helper" in text
    assert "model: p1/m1" in text
    assert "reasoning_effort: high" in text
    assert "- read" in text
    assert "workspace_dir: /ws" in text
    assert not (home / "agents" / "ghost-bot").exists()

    # A forced re-export preserves an edited persona body.
    persona.write_text(
        text.replace("name: Helper", "name: Helper") + "Body kept.\n", encoding="utf-8"
    )
    migrate_agents_to_files(db_path=db_path, home=home, force=True)
    assert "Body kept." in persona.read_text(encoding="utf-8")


def test_bare_legacy_persona_is_migrated_in_place(tmp_path) -> None:
    home = tmp_path / ".nova"
    db_path = _legacy_db(home)
    persona = home / "agents" / "helper-bot" / "IDENTITY.md"
    persona.parent.mkdir(parents=True, exist_ok=True)
    persona.write_text("You are the legacy helper persona.\n", encoding="utf-8")

    summary = migrate_agents_to_files(db_path=db_path, home=home)

    assert summary["exported"] == ["helper-bot"]
    text = persona.read_text(encoding="utf-8")
    assert text.startswith("---")
    assert "mode: subagent" in text
    assert "posture: read_only" in text
    assert "You are the legacy helper persona." in text


def test_builtin_row_with_overrides_is_exported_as_user_override(tmp_path) -> None:
    home = tmp_path / ".nova"
    db_path = _legacy_db(home)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE agents SET model='m9', provider='p9', posture='full'"
            " WHERE key='main'"
        )

    summary = migrate_agents_to_files(db_path=db_path, home=home)

    assert "main" in summary["exported"]
    text = (home / "agents" / "main" / "IDENTITY.md").read_text(encoding="utf-8")
    assert "model: p9/m9" in text
    assert "mode: primary" in text


def test_rerun_is_idempotent_and_missing_table_is_noop(tmp_path) -> None:
    home = tmp_path / ".nova"
    db_path = _legacy_db(home)
    first = migrate_agents_to_files(db_path=db_path, home=home)
    assert first["exported"] == ["helper-bot"]

    second = migrate_agents_to_files(db_path=db_path, home=home)
    assert second["exported"] == []
    assert "helper-bot" in second["skipped"]

    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE agents")
    third = migrate_agents_to_files(db_path=db_path, home=home)
    assert third["ran"] is False
