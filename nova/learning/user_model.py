"""User profile modeling across sessions."""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from novakit.llm.provider import Done, Error, TextDelta

if TYPE_CHECKING:
    import aiosqlite
    from novakit.llm.provider import LLMProvider

    from nova.db.repository import LearningStore
    from nova.learning.skill_extractor import EditSignal, TurnContext

log = logging.getLogger(__name__)

MAX_RENDER_CHARS = 500

#: Cap for stored preferences; the lowest (confidence, evidence) entries are
#: evicted first. This replaces the previous oldest-first policy: a preference
#: seen repeatedly carries more signal than one glimpsed once, however old.
MAX_PREFERENCES = 20

#: Deterministic confidence ladder, derived from the evidence count only.
#: An LLM self-reported confidence would be uncalibrated and incomparable
#: across models, so it is never trusted here.
CONFIDENCE_BASE = 0.35
CONFIDENCE_STEP = 0.15
CONFIDENCE_MAX = 0.95

#: At or above this confidence a preference renders as enforced; below it the
#: render marks the line tentative so the model treats it as a hint.
ENFORCED_CONFIDENCE = 0.65

#: Confidence given to preferences migrated from the legacy plain-string list.
MIGRATED_CONFIDENCE = 0.5

#: Categories a preference may carry. ``general`` is the fallback class.
PREFERENCE_CATEGORIES = (
    "cli",
    "testing",
    "style",
    "architecture",
    "tools",
    "workflow",
    "general",
)

#: Ordered (category, substrings) heuristic table for ``classify_preference``.
#: First match wins, so more specific categories precede broader ones
#: (``pytest`` is testing even when launched through ``uv``).
_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "testing",
        (
            "pytest",
            "unittest",
            "vitest",
            "jest",
            "test framework",
            "assert",
            "unit test",
        ),
    ),
    (
        "architecture",
        (
            "architect",
            "decoupl",
            "layered",
            "layer",
            "interface",
            "modular",
            "module boundary",
            "separation of concerns",
        ),
    ),
    (
        "style",
        (
            "indent",
            "4-space",
            "tab",
            "spacing",
            "naming",
            "format",
            "lint",
            "ruff",
            "line length",
        ),
    ),
    (
        "cli",
        (
            "pnpm",
            "npm",
            "yarn",
            "cargo",
            "pip",
            "uv run",
            "bun ",
            "command line",
            "cli",
        ),
    ),
    ("tools", ("editor", "vscode", "vim", "neovim", "ide ", "tool")),
    (
        "workflow",
        ("workflow", "first", "then", "before merging", "checklist", "step-by-step"),
    ),
)

#: Cap for one preference string; the model is asked for short phrases.
MAX_PREF_CHARS = 200

#: Input budget for the extraction prompt.
MAX_REQUEST_CHARS = 2000
MAX_EDIT_CHARS = 3000

_USER_MODEL_PROMPT = """\
Infer durable user preferences from this turn. A preference is a stable fact
about how the user wants work done (style, workflow, tools), not what the
task was about.

User messages:
{requests}

File edits this turn (unified diffs):
{edits}

Reply with ONLY JSON: {{"preferences": ["...", ...]}} -- one short phrase
per preference (for example "prefers 4-space indentation"). An empty list
when nothing generalizable happened. No prose.
"""


@dataclass(frozen=True)
class Preference:
    """One structured preference entry with its evidence trail.

    Attributes:
        text: The preference statement in short-phrase form.
        category: One of ``PREFERENCE_CATEGORIES``.
        confidence: Deterministic ladder value in ``[0.35, 0.95]``.
        evidence: How many times this preference has been observed.
    """

    text: str
    category: str = "general"
    confidence: float = CONFIDENCE_BASE
    evidence: int = 1


def classify_preference(text: str) -> str:
    """Classify *text* into a preference category by keyword heuristic.

    This is a deterministic substring table (case-insensitive), not a model:
    the same text always lands in the same category, and unknown text falls
    back to ``general``.

    Args:
        text: Preference statement to classify.

    Returns:
        One of ``PREFERENCE_CATEGORIES``.
    """
    lowered = text.lower()
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(keyword in lowered for keyword in keywords):
            return category
    return "general"


def _confidence_for(evidence: int) -> float:
    """Map an evidence count onto the confidence ladder.

    Args:
        evidence: Observation count (1-based).

    Returns:
        ``min(0.95, round(0.35 + 0.15 * (evidence - 1), 2))``.
    """
    return min(
        CONFIDENCE_MAX, round(CONFIDENCE_BASE + CONFIDENCE_STEP * (evidence - 1), 2)
    )


def _preference_key(text: str) -> str:
    """Normalize *text* for duplicate detection.

    Args:
        text: Preference statement.

    Returns:
        Lowercased text with whitespace collapsed and trailing periods cut.
    """
    return " ".join(text.lower().split()).rstrip(".").strip()


def merge_preference(prefs: list[Preference], text: str) -> list[Preference]:
    """Merge one observed preference *text* into *prefs*, purely.

    A normalized-key hit bumps that entry's evidence and recomputes its
    confidence from the ladder, keeping its original text and category.
    A miss appends a new entry at base confidence.

    Args:
        prefs: Existing structured preferences (not mutated).
        text: Newly observed preference statement.

    Returns:
        A new list with the observation folded in.
    """
    cleaned = text.strip()
    if not cleaned:
        return list(prefs)
    key = _preference_key(cleaned)
    out: list[Preference] = []
    hit = False
    for pref in prefs:
        if _preference_key(pref.text) == key:
            hit = True
            evidence = pref.evidence + 1
            pref = Preference(
                text=pref.text,
                category=pref.category,
                confidence=_confidence_for(evidence),
                evidence=evidence,
            )
        out.append(pref)
    if not hit:
        out.append(
            Preference(
                text=cleaned,
                category=classify_preference(cleaned),
                confidence=CONFIDENCE_BASE,
                evidence=1,
            )
        )
    return out


def trim_preferences(prefs: list[Preference]) -> list[Preference]:
    """Cap *prefs* at ``MAX_PREFERENCES``, evicting the weakest entries.

    Eviction order is ``(confidence, evidence)`` ascending: the least
    corroborated preferences go first, regardless of age.

    Args:
        prefs: Structured preferences, possibly over the cap.

    Returns:
        At most ``MAX_PREFERENCES`` entries, survivor order preserved.
    """
    if len(prefs) <= MAX_PREFERENCES:
        return list(prefs)
    ranked = sorted(
        range(len(prefs)), key=lambda i: (prefs[i].confidence, prefs[i].evidence)
    )
    evicted = set(ranked[: len(prefs) - MAX_PREFERENCES])
    return [p for i, p in enumerate(prefs) if i not in evicted]


def _migrate_preference(item: str | dict[str, Any]) -> Preference | None:
    """Coerce one stored preference item into a ``Preference``.

    Legacy storage held bare strings; those migrate at ``MIGRATED_CONFIDENCE``
    with their category classified fresh. Dict items are read as stored.

    Args:
        item: A legacy string or a structured dict from ``profile_json``.

    Returns:
        The structured entry, or None for items carrying no text.
    """
    if isinstance(item, str):
        text = item.strip()
        if not text:
            return None
        return Preference(
            text=text,
            category=classify_preference(text),
            confidence=MIGRATED_CONFIDENCE,
            evidence=1,
        )
    text = str(item.get("text", "")).strip()
    if not text:
        return None
    category = str(item.get("category") or classify_preference(text))
    try:
        confidence = float(item.get("confidence", MIGRATED_CONFIDENCE))
    except (TypeError, ValueError):
        confidence = MIGRATED_CONFIDENCE
    try:
        evidence = int(item.get("evidence", 1))
    except (TypeError, ValueError):
        evidence = 1
    return Preference(
        text=text,
        category=category if category in PREFERENCE_CATEGORIES else "general",
        confidence=confidence,
        evidence=max(1, evidence),
    )


def render_taste_markdown(profile: UserProfile) -> str:
    """Render *profile* as the ``taste.md`` export grouped by category.

    The database is the source of truth; this markdown is a derived,
    human-readable view exported on every save.

    Args:
        profile: Profile to render.

    Returns:
        Markdown text headed ``# Taste``.
    """
    lines = ["# Taste", ""]
    by_category: dict[str, list[Preference]] = {}
    for pref in profile.preferences:
        by_category.setdefault(pref.category, []).append(pref)
    for category in sorted(by_category):
        lines.append(f"## {category}")
        lines.append("")
        for pref in sorted(
            by_category[category], key=lambda p: (-p.confidence, -p.evidence)
        ):
            lines.append(
                f"- {pref.text} (confidence: {pref.confidence:.2f}, "
                f"evidence: {pref.evidence})"
            )
        lines.append("")
    return "\n".join(lines)


@dataclass
class UserProfile:
    user_id: str
    preferences: list[Preference] = field(default_factory=list)
    working_style: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _profile_from_json(user_id: str, profile_json: str) -> UserProfile:
    """Parse a stored profile JSON string into a ``UserProfile``."""
    data = json.loads(profile_json)
    stored = data.get("preferences", [])
    preferences = (
        [
            pref
            for pref in (_migrate_preference(item) for item in stored)
            if pref is not None
        ]
        if isinstance(stored, list)
        else []
    )
    return UserProfile(
        user_id=user_id,
        preferences=preferences,
        working_style=data.get("working_style", ""),
        extra=data.get("extra", {}),
    )


class UserModel:
    def __init__(
        self,
        db_path: str = "",
        llm: LLMProvider | None = None,
        model: str = "",
        taste_md_path: str = "",
        *,
        data_source: LearningStore | None = None,
    ) -> None:
        self.db_path = db_path
        self.llm = llm
        self.model = model
        #: Export view path; empty disables the taste.md side-effect.
        self.taste_md_path = taste_md_path
        #: When set, profiles live in the data source instead of aiosqlite.
        self.data_source = data_source
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        if self.data_source is not None:
            return
        import aiosqlite

        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute(
            "CREATE TABLE IF NOT EXISTS user_profiles "
            "(user_id TEXT PRIMARY KEY, profile_json TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        await self._conn.commit()

    async def _connection(self):
        if self._conn is None:
            await self.connect()
        assert self._conn is not None
        return self._conn

    async def close(self) -> None:
        if self.data_source is not None:
            return
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def load(self, user_id: str) -> UserProfile:
        """Load the stored profile, or an empty one for unknown users.

        Args:
            user_id: User the profile belongs to.

        Returns:
            The stored profile, or an empty profile when none was saved.
        """
        if self.data_source is not None:
            profile_json = await self.data_source.get_user_profile(user_id)
            if profile_json is None:
                return UserProfile(user_id=user_id)
            return _profile_from_json(user_id, profile_json)
        connection = await self._connection()
        cursor = await connection.execute(
            "SELECT profile_json FROM user_profiles WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return UserProfile(user_id=user_id)
        return _profile_from_json(user_id, row["profile_json"])

    async def update(self, user_id: str, turn: TurnContext) -> None:
        """Extract stable preferences from one turn and persist them.

        A no-op when the turn wrote no files or no LLM is configured: there
        is nothing to learn from, and a placeholder string would only pollute
        the profile. Each extracted phrase is folded in with
        ``merge_preference`` (repeats raise evidence/confidence); the profile
        is then capped by evicting the lowest-confidence entries, not the
        oldest -- a behavior change from the former oldest-first policy.

        Args:
            user_id: User the learned preferences belong to.
            turn: Finished turn with messages and observed file edits.
        """
        edits = list(turn.edits or [])
        if not edits or self.llm is None:
            return
        prompt = _USER_MODEL_PROMPT.format(
            requests=_user_requests(turn) or "- (none)",
            edits=_summarize_edits(edits) or "- (none)",
        )
        try:
            raw = await self._complete(prompt, turn.session_id)
        except Exception as e:
            log.warning("user model extraction failed: %s", e)
            return
        prefs = _parse_preferences(raw)
        if not prefs:
            return
        profile = await self.load(user_id)
        merged = profile.preferences
        for pref in prefs:
            merged = merge_preference(merged, pref)
        profile.preferences = trim_preferences(merged)
        await self._save(user_id, profile)

    async def record_preference(self, user_id: str, text: str) -> Preference:
        """Record one explicitly stated preference and persist it.

        Args:
            user_id: User the preference belongs to.
            text: Preference statement, typically the user's own instruction.

        Returns:
            The resulting entry (new or evidence-bumped), before any
            cap eviction.

        Raises:
            ValueError: *text* is empty.
        """
        if not text.strip():
            raise ValueError("preference text must not be empty")
        profile = await self.load(user_id)
        profile.preferences = merge_preference(profile.preferences, text)
        key = _preference_key(text)
        entry = next(
            (p for p in profile.preferences if _preference_key(p.text) == key),
            Preference(text=text.strip(), category=classify_preference(text)),
        )
        profile.preferences = trim_preferences(profile.preferences)
        await self._save(user_id, profile)
        return entry

    async def _save(self, user_id: str, profile: UserProfile) -> None:
        """Persist *profile* for *user_id* and refresh the taste.md export.

        The database is the source of truth; the markdown file (when
        ``taste_md_path`` is set) is a derived view, so an export failure is
        logged and swallowed rather than failing the save.

        Args:
            user_id: User the profile belongs to.
            profile: Profile to store.
        """
        import datetime

        profile_json = json.dumps(
            {
                "preferences": [asdict(p) for p in profile.preferences],
                "working_style": profile.working_style,
                "extra": profile.extra,
            }
        )
        updated_at = datetime.datetime.now(datetime.UTC).isoformat()
        if self.data_source is not None:
            await self.data_source.save_user_profile(user_id, profile_json, updated_at)
        else:
            connection = await self._connection()
            await connection.execute(
                "INSERT INTO user_profiles(user_id, profile_json, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
                "profile_json=excluded.profile_json, updated_at=excluded.updated_at",
                (user_id, profile_json, updated_at),
            )
            await connection.commit()
        if self.taste_md_path:
            try:
                await asyncio.to_thread(
                    Path(self.taste_md_path).write_text,
                    render_taste_markdown(profile),
                    encoding="utf-8",
                )
            except OSError as e:
                log.warning("taste.md export failed: %s", e)

    async def _complete(self, prompt: str, session_id: str) -> str:
        """Run the extraction prompt against the configured LLM.

        Args:
            prompt: Fully rendered preference-extraction prompt.
            session_id: Session tag passed through for provider tracing.

        Returns:
            The model's reply text.

        Raises:
            RuntimeError: The provider reported an error event.
        """
        llm = self.llm
        if llm is None:
            return ""
        chunks: list[str] = []
        final = ""
        async for ev in llm.chat_stream(
            [{"role": "user", "content": prompt}],
            model=self.model or "gpt-4o",
            session_id=session_id,
        ):
            if isinstance(ev, TextDelta):
                chunks.append(ev.content)
            elif isinstance(ev, Done):
                final = ev.content or ""
                break
            elif isinstance(ev, Error):
                raise RuntimeError(ev.message)
        return "".join(chunks) or final

    def render(self, profile: UserProfile) -> str:
        """Render *profile* as prompt context, bounded by ``MAX_RENDER_CHARS``.

        Preferences render strongest first (confidence, then evidence), so
        truncation keeps the best-supported entries; sub-threshold entries
        are marked ``(tentative)``.

        Args:
            profile: Profile to render.

        Returns:
            The rendered text truncated to the character budget, or "" when
            the profile holds nothing worth injecting.
        """
        if not profile.preferences and not profile.working_style:
            return ""
        lines = ["[User model]"]
        ordered = sorted(
            profile.preferences, key=lambda p: (-p.confidence, -p.evidence)
        )
        for p in ordered:
            suffix = "" if p.confidence >= ENFORCED_CONFIDENCE else " (tentative)"
            lines.append(f"- {p.text}{suffix}")
        if profile.working_style:
            lines.append(f"- {profile.working_style}")
        text = "\n".join(lines)
        if len(text) > MAX_RENDER_CHARS:
            text = text[:MAX_RENDER_CHARS]
        return text


def _user_requests(turn: TurnContext) -> str:
    """Return the turn's user messages joined and bounded.

    Args:
        turn: Finished turn to read messages from.

    Returns:
        The joined user utterances, truncated to ``MAX_REQUEST_CHARS``.
    """
    text = "\n".join(
        str(m.get("content", ""))
        for m in turn.messages
        if m.get("role") == "user" and m.get("content")
    )
    return text[:MAX_REQUEST_CHARS]


def _summarize_edits(edits: list[EditSignal]) -> str:
    """Render per-file unified diffs bounded by ``MAX_EDIT_CHARS``.

    Args:
        edits: Observed file writes, oldest first.

    Returns:
        The joined diff summary, truncated to the character budget.
    """
    parts: list[str] = []
    for edit in edits[:MAX_PREFERENCES]:
        name = edit.path.rsplit("/", 1)[-1] or edit.path
        old = (edit.old_text or "").splitlines(keepends=True)
        new = (edit.new_text or "").splitlines(keepends=True)
        diff = "".join(
            difflib.unified_diff(
                old, new, fromfile=f"a/{name}", tofile=f"b/{name}", n=2
            )
        )
        parts.append(f"--- {edit.path}\n{diff[:600]}")
    return "\n".join(parts)[:MAX_EDIT_CHARS]


def _parse_preferences(raw: str) -> list[str]:
    """Parse the extraction reply into clean preference strings.

    Accepts `{"preferences": [...]}` (or a bare JSON list), falling back to
    one preference per bullet/numbered line for models that ignore the format.

    Args:
        raw: Raw model reply text.

    Returns:
        Deduplicated preferences in reply order, bounded in count and length.
    """
    text = (raw or "").strip()
    if not text:
        return []
    parsed = _parse_json_block(text)
    if parsed is not None:
        items = parsed if isinstance(parsed, list) else parsed.get("preferences", [])
        if isinstance(items, list):
            return _clean([str(item) for item in items])
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^(\s*[-*•]\s*|\s*\d+[.)]\s*)", "", line).strip()
        if line and not line.startswith("{") and not line.startswith("["):
            lines.append(line)
    return _clean(lines)


def _parse_json_block(text: str) -> dict | list | None:
    """Parse *text* as JSON, tolerating fences and surrounding prose.

    Args:
        text: Raw model reply text.

    Returns:
        The decoded value, or None when it holds no JSON.
    """
    candidate = text
    if candidate.startswith("```"):
        candidate = candidate.strip("`").strip()
        if candidate.lower().startswith("json"):
            candidate = candidate[4:].strip()
    try:
        decoded = json.loads(candidate)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}|\[.*\]", candidate, re.DOTALL)
        if not match:
            return None
        try:
            decoded = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return decoded if isinstance(decoded, (dict, list)) else None


def _clean(items: list[str]) -> list[str]:
    """Strip, drop empties, and dedupe *items* keeping first-seen order.

    Args:
        items: Candidate preference strings.

    Returns:
        At most ``MAX_PREFERENCES`` entries of ``MAX_PREF_CHARS`` each.
    """
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        item = item.strip()[:MAX_PREF_CHARS].strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out[:MAX_PREFERENCES]
