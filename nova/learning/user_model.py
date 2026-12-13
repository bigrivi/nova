"""User profile modeling across sessions."""

from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from novakit.llm.provider import Done, Error, TextDelta

if TYPE_CHECKING:
    import aiosqlite
    from novakit.llm.provider import LLMProvider

    from nova.learning.skill_extractor import EditSignal, TurnContext

log = logging.getLogger(__name__)

MAX_RENDER_CHARS = 500

#: Cap for stored preferences; oldest entries yield to newer ones.
MAX_PREFERENCES = 20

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


@dataclass
class UserProfile:
    user_id: str
    preferences: list[str] = field(default_factory=list)
    working_style: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class UserModel:
    def __init__(
        self,
        db_path: str,
        llm: LLMProvider | None = None,
        model: str = "",
    ) -> None:
        self.db_path = db_path
        self.llm = llm
        self.model = model
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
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
        connection = await self._connection()
        cursor = await connection.execute(
            "SELECT profile_json FROM user_profiles WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return UserProfile(user_id=user_id)
        data = json.loads(row["profile_json"])
        return UserProfile(
            user_id=user_id,
            preferences=data.get("preferences", []),
            working_style=data.get("working_style", ""),
            extra=data.get("extra", {}),
        )

    async def update(self, user_id: str, turn: TurnContext) -> None:
        """Extract stable preferences from one turn and persist them.

        A no-op when the turn wrote no files or no LLM is configured: there
        is nothing to learn from, and a placeholder string would only pollute
        the profile. New preferences are appended deduplicated, oldest first,
        keeping at most ``MAX_PREFERENCES`` entries.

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
        before = len(profile.preferences)
        known = set(profile.preferences)
        for pref in prefs:
            if pref not in known:
                known.add(pref)
                profile.preferences.append(pref)
        if len(profile.preferences) == before:
            return
        profile.preferences = profile.preferences[-MAX_PREFERENCES:]
        await self._save(user_id, profile)

    async def _save(self, user_id: str, profile: UserProfile) -> None:
        """Persist *profile* for *user_id*.

        Args:
            user_id: User the profile belongs to.
            profile: Profile to store.
        """
        import datetime

        connection = await self._connection()
        await connection.execute(
            "INSERT INTO user_profiles(user_id, profile_json, updated_at) "
            "VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
            "profile_json=excluded.profile_json, updated_at=excluded.updated_at",
            (
                user_id,
                json.dumps(
                    {
                        "preferences": profile.preferences,
                        "working_style": profile.working_style,
                        "extra": profile.extra,
                    }
                ),
                datetime.datetime.now(datetime.UTC).isoformat(),
            ),
        )
        await connection.commit()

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

        Args:
            profile: Profile to render.

        Returns:
            The rendered text truncated to the character budget, or "" when
            the profile holds nothing worth injecting.
        """
        if not profile.preferences and not profile.working_style:
            return ""
        lines = ["[User model]"]
        for p in profile.preferences:
            lines.append(f"- {p}")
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
