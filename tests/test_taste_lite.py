"""Taste-lite: structured preferences above the plain-string profile."""

from __future__ import annotations

import pytest

from nova.learning.loop import LearningLoop
from nova.learning.tools import LearningTools
from nova.learning.user_model import (
    MAX_PREFERENCES,
    Preference,
    UserModel,
    UserProfile,
    classify_preference,
    merge_preference,
)
from nova.settings import LearningSettings


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("uses pnpm for installs", "cli"),
        ("runs cargo test via the cli", "cli"),
        ("writes pytest tests with assert", "testing"),
        ("prefers 4-space indentation", "style"),
        ("keeps modules decoupled behind a clear interface", "architecture"),
        ("edits in vscode", "tools"),
        ("checks first, then commits", "workflow"),
        ("likes terse answers", "general"),
    ],
)
def test_classify_preference_table(text, expected):
    assert classify_preference(text) == expected


def test_merge_confidence_ladder_caps_at_max():
    prefs: list[Preference] = []
    seen = []
    for _ in range(8):
        prefs = merge_preference(prefs, "uses tabs")
        seen.append((prefs[0].evidence, prefs[0].confidence))
    assert seen == [
        (1, 0.35),
        (2, 0.50),
        (3, 0.65),
        (4, 0.80),
        (5, 0.95),
        (6, 0.95),
        (7, 0.95),
        (8, 0.95),
    ]


def test_merge_normalizes_case_spacing_and_trailing_period():
    prefs = merge_preference([], "Uses   Tabs.")
    prefs = merge_preference(prefs, "uses tabs")
    assert len(prefs) == 1
    assert prefs[0].evidence == 2
    assert prefs[0].confidence == 0.50


def test_merge_keeps_original_category_on_hit():
    prefs = merge_preference([], "prefers pytest")
    assert prefs[0].category == "testing"
    prefs = merge_preference(prefs, "PREFERS PYTEST")
    assert prefs[0].category == "testing"
    assert prefs[0].text == "prefers pytest"


def test_merge_is_pure():
    prefs = [Preference(text="uses tabs")]
    merged = merge_preference(prefs, "uses git")
    assert [p.text for p in prefs] == ["uses tabs"]
    assert [p.text for p in merged] == ["uses tabs", "uses git"]


def test_render_orders_by_confidence_and_marks_tentative():
    um = UserModel(":memory:")
    profile = UserProfile(
        user_id="u1",
        preferences=[
            Preference(text="weak hint", confidence=0.35, evidence=1),
            Preference(text="strong rule", confidence=0.80, evidence=4),
            Preference(text="mid rule", confidence=0.65, evidence=3),
        ],
    )
    lines = um.render(profile).splitlines()
    assert lines[1] == "- strong rule"
    assert lines[2] == "- mid rule"
    assert lines[3] == "- weak hint (tentative)"


@pytest.mark.asyncio
async def test_legacy_string_preferences_migrate_and_round_trip(tmp_path):
    um = UserModel(str(tmp_path / "test.db"))
    await um.connect()
    try:
        profile = await um.load("u1")
        profile.preferences = [Preference(text="placeholder")]
        await um._save("u1", profile)
        # Rewrite the stored blob in the legacy shape, as pre-migration rows sit.
        import json

        conn = await um._connection()
        await conn.execute(
            "UPDATE user_profiles SET profile_json = ? WHERE user_id = 'u1'",
            (
                json.dumps(
                    {
                        "preferences": ["uses tabs", "prefers pytest"],
                        "working_style": "",
                        "extra": {},
                    }
                ),
            ),
        )
        await conn.commit()

        loaded = await um.load("u1")
        assert loaded.preferences == [
            Preference(text="uses tabs", category="style", confidence=0.5, evidence=1),
            Preference(
                text="prefers pytest", category="testing", confidence=0.5, evidence=1
            ),
        ]

        await um._save("u1", loaded)
        cursor = await conn.execute(
            "SELECT profile_json FROM user_profiles WHERE user_id = 'u1'"
        )
        row = await cursor.fetchone()
        stored = json.loads(row["profile_json"])["preferences"]
        assert stored[0]["confidence"] == 0.5
        assert stored[1]["category"] == "testing"
        assert await um.load("u1") == loaded
    finally:
        await um.close()


@pytest.mark.asyncio
async def test_record_over_cap_evicts_lowest_confidence(tmp_path):
    um = UserModel(str(tmp_path / "test.db"))
    await um.connect()
    try:
        strong = await um.record_preference("u1", "strong rule")
        for _ in range(4):
            strong = await um.record_preference("u1", "strong rule")
        for i in range(MAX_PREFERENCES):
            await um.record_preference("u1", f"weak filler {i}")
        profile = await um.load("u1")
        assert len(profile.preferences) == MAX_PREFERENCES
        texts = [p.text for p in profile.preferences]
        assert "strong rule" in texts
        # Exactly one of the MAX_PREFERENCES weak fillers was evicted.
        assert sum(t.startswith("weak filler") for t in texts) == MAX_PREFERENCES - 1
        assert strong.confidence == 0.95
    finally:
        await um.close()


@pytest.mark.asyncio
async def test_taste_md_export_groups_by_category(tmp_path):
    taste_path = tmp_path / "taste.md"
    um = UserModel(str(tmp_path / "test.db"), taste_md_path=str(taste_path))
    await um.connect()
    try:
        await um.record_preference("u1", "uses tabs for indentation")
        await um.record_preference("u1", "uses tabs for indentation")
        await um.record_preference("u1", "writes pytest tests")
    finally:
        await um.close()
    content = taste_path.read_text(encoding="utf-8")
    assert content.startswith("# Taste")
    assert "## style" in content
    assert "## testing" in content
    assert "- uses tabs for indentation (confidence: 0.50, evidence: 2)" in content
    assert "- writes pytest tests (confidence: 0.35, evidence: 1)" in content


@pytest.mark.asyncio
async def test_record_preference_tool_writes_when_enabled(tmp_path):
    # Arrange
    loop = LearningLoop(
        LearningSettings(enabled=True, user_model_enabled=True),
        tmp_path / "skills",
        str(tmp_path / "test.db"),
    )
    await loop.start()
    try:
        tools = LearningTools(learning_loop=loop, agent_key="main")
        # Act
        result = await tools.record_preference("prefers pytest")
        again = await tools.record_preference("prefers pytest.")
        # Assert
        assert result.success
        assert "confidence: 0.35" in result.content
        assert again.success
        assert "confidence: 0.50" in again.content
        profile = await loop._user_model.load("main")
        assert [p.text for p in profile.preferences] == ["prefers pytest"]
        assert profile.preferences[0].evidence == 2
    finally:
        await loop.stop()


@pytest.mark.asyncio
async def test_record_preference_tool_refused_when_disabled(tmp_path):
    # Arrange
    loop = LearningLoop(
        LearningSettings(enabled=True, user_model_enabled=False),
        tmp_path / "skills",
        str(tmp_path / "test.db"),
    )
    tools = LearningTools(learning_loop=loop, agent_key="main")
    # Act
    result = await tools.record_preference("prefers pytest")
    # Assert
    assert not result.success
    assert "user_model_enabled" in (result.error or "")
