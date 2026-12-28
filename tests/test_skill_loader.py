from __future__ import annotations

from pathlib import Path

import pytest
from novakit.skills.scanner import SkillParseError, load_skill_document

from nova.skills.service import SkillService
from nova.tools.edit import edit
from nova.tools.write import write


def _write_skill(
    skills_dir: Path,
    dir_name: str,
    *,
    name: str,
    description: str,
    compatibility: str = "",
    allowed_tools: str = "[read, bash]",
    extra_frontmatter: str = "",
    body: str = "# Skill\n\nDo work.\n",
) -> Path:
    skill_dir = skills_dir / dir_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "---",
        f"name: {name}",
        f"description: {description}",
    ]
    if compatibility:
        lines.append(f"compatibility: {compatibility}")
    lines.append(f"allowed-tools: {allowed_tools}")
    if extra_frontmatter:
        lines.extend(extra_frontmatter.splitlines())
    lines.append("---")
    lines.append("")
    lines.append(body.rstrip("\n"))
    lines.append("")
    content = "\n".join(lines)
    path = skill_dir / "SKILL.md"
    path.write_text(content, encoding="utf-8")
    return path


def test_load_skill_document_parses_frontmatter_with_regex(tmp_path):
    skills_dir = tmp_path / "skills"
    skill_md_path = _write_skill(
        skills_dir,
        "code-review",
        name="code-review",
        description="Review code for bugs first.",
        compatibility="python>=3.11",
        allowed_tools='["read", "grep"]',
        extra_frontmatter="metadata:\n  author: ignored\n  version: ignored",
        body="# Code Review\n\nFocus on correctness.\n",
    )

    document = load_skill_document(skill_md_path, skills_dir=skills_dir)

    assert document.name == "code-review"
    assert document.description == "Review code for bugs first."
    assert document.compatibility == "python>=3.11"
    assert document.allowed_tools == ("read", "grep")
    assert document.body_content == "# Code Review\n\nFocus on correctness.\n"
    assert document.raw_content.startswith("---\nname: code-review\n")


def test_load_skill_document_requires_frontmatter_block(tmp_path):
    skills_dir = tmp_path / "skills"
    skill_dir = skills_dir / "invalid"
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md_path = skill_dir / "SKILL.md"
    skill_md_path.write_text("# Missing frontmatter\n", encoding="utf-8")

    with pytest.raises(SkillParseError):
        load_skill_document(skill_md_path, skills_dir=skills_dir)


def test_skill_service_scans_valid_skills_only(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir, "code-review", name="code-review", description="Review code."
    )
    (skills_dir / "missing-skill-md").mkdir(parents=True, exist_ok=True)
    bad_dir = skills_dir / "bad-frontmatter"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "SKILL.md").write_text("# nope\n", encoding="utf-8")

    service = SkillService(skills_dir)
    summaries = service.scan_skills()

    assert [summary.name for summary in summaries] == ["code-review"]
    assert summaries[0].description == "Review code."
    assert summaries[0].path == str((skills_dir / "code-review").resolve())


def test_skill_service_migrates_legacy_versioned_skills(tmp_path):
    skills_dir = tmp_path / "skills"
    legacy_dir = skills_dir / "codebase-recon"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy = legacy_dir / "SKILL.md"
    legacy.write_text(
        "version: 6\n\n# Codebase Recon\n\n"
        "Turn an unfamiliar repo into a map.\n\n## Flow\n\nRun read-only commands.\n",
        encoding="utf-8",
    )

    service = SkillService(skills_dir)
    summaries = service.scan_skills()

    assert [(s.name, s.description) for s in summaries] == [
        ("codebase-recon", "Turn an unfamiliar repo into a map.")
    ]
    text = legacy.read_text(encoding="utf-8")
    assert text.startswith(
        "---\nname: codebase-recon\n"
        "description: Turn an unfamiliar repo into a map.\n"
        "version: 6\n---\n\n# Codebase Recon\n"
    )
    assert "## Flow\n\nRun read-only commands." in text
    # A second scan finds the same content and does not rewrite the file.
    service.scan_skills()
    assert legacy.read_text(encoding="utf-8") == text


def test_skill_service_migrates_legacy_version_before_frontmatter(tmp_path):
    skills_dir = tmp_path / "skills"
    skill_dir = skills_dir / "textual-tui-verification"
    skill_dir.mkdir(parents=True, exist_ok=True)
    legacy = skill_dir / "SKILL.md"
    legacy.write_text(
        "version: 1\n\n---\nname: textual-tui-verification\n"
        "description: Verify Textual apps headlessly.\n---\n\n"
        "# Textual TUI Verification\n\nUse for TUI checks.\n",
        encoding="utf-8",
    )

    service = SkillService(skills_dir)
    summaries = service.scan_skills()

    assert [(s.name, s.description) for s in summaries] == [
        ("textual-tui-verification", "Verify Textual apps headlessly.")
    ]
    text = legacy.read_text(encoding="utf-8")
    assert text.startswith(
        "---\nname: textual-tui-verification\n"
        "description: Verify Textual apps headlessly.\n"
        "version: 1\n---\n\n# Textual TUI Verification\n"
    )
    assert text.count("name: textual-tui-verification") == 1


def test_skill_service_migrates_legacy_skill_with_bullet_body(tmp_path):
    skills_dir = tmp_path / "skills"
    skill_dir = skills_dir / "bullet-skill"
    skill_dir.mkdir(parents=True, exist_ok=True)
    legacy = skill_dir / "SKILL.md"
    legacy.write_text(
        "version: 2\n\n# Bullet Skill\n\n## When to use\n\n"
        "- First bullet line.\n\n## Notes\n\nPlain prose line.\n",
        encoding="utf-8",
    )

    service = SkillService(skills_dir)
    summaries = service.scan_skills()

    assert [(s.name, s.description) for s in summaries] == [
        ("bullet-skill", "Plain prose line.")
    ]
    assert "- First bullet line." in legacy.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_write_tool_does_not_rescan_skill_catalog_automatically(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir, "code-review", name="code-review", description="Review code."
    )
    service = SkillService(skills_dir)
    service.scan_skills()

    assert [skill.name for skill in service.list_skills()] == ["code-review"]

    result = await write(
        content="---\nname: incident\n"
        "description: Handle incidents.\n"
        "allowed-tools: [read]\n"
        "---\n\n# Incident\n\nRespond fast.\n",
        filePath=str(skills_dir / "incident" / "SKILL.md"),
    )

    assert result.success is True
    assert [skill.name for skill in service.list_skills()] == ["code-review"]
    service.scan_skills()
    assert [skill.name for skill in service.list_skills()] == [
        "code-review",
        "incident",
    ]


@pytest.mark.asyncio
async def test_edit_tool_does_not_rescan_skill_catalog_automatically(tmp_path):
    skills_dir = tmp_path / "skills"
    skill_md_path = _write_skill(
        skills_dir,
        "code-review",
        name="code-review",
        description="Review code.",
    )
    service = SkillService(skills_dir)
    service.scan_skills()

    result = await edit(
        filePath=str(skill_md_path),
        oldString="description: Review code.",
        newString="description: Review code for bugs first.",
    )

    assert result.success is True
    summaries = service.list_skills()
    assert summaries[0].description == "Review code."
    service.scan_skills()
    summaries = service.list_skills()
    assert summaries[0].description == "Review code for bugs first."
