"""Learning rows for the in-memory repository."""

from __future__ import annotations

import re
from typing import Any

from nova.db.repository import LearningStore

_QUOTED_TERMS = re.compile(r'"((?:[^"]|"")+)"')


class InMemoryLearningMixin(LearningStore):
    """Learning-loop access for ``InMemoryRepository``."""

    _user_profiles: dict[str, str]
    _session_fts: list[dict[str, str]]

    async def get_user_profile(self, user_id: str) -> str | None:
        """Return the stored profile JSON for *user_id*, or None."""
        return self._user_profiles.get(user_id)

    async def save_user_profile(
        self, user_id: str, profile_json: str, updated_at: str
    ) -> None:
        """Upsert the profile JSON for *user_id*; *updated_at* is not kept."""
        self._user_profiles[user_id] = profile_json

    async def index_session_text(self, session_id: str, content: str) -> None:
        """Append a session text row to the in-memory index."""
        self._session_fts.append({"session_id": session_id, "content": content})

    async def search_session_text(
        self, query: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """Case-insensitive substring search; ``[]`` for a blank query.

        A quoted-AND MATCH expression (``"a" AND "b"``, the form the HTTP
        search endpoint builds) requires every quoted term to appear;
        anything else is matched as one literal needle, as before.
        """
        quoted = [term.replace('""', '"') for term in _QUOTED_TERMS.findall(query)]
        needles = (
            [term.lower() for term in quoted]
            if quoted
            else [query.strip().lower()] if query.strip() else []
        )
        if not needles or any(not needle for needle in needles) or limit <= 0:
            return []
        hits: list[dict[str, Any]] = []
        for row in self._session_fts:
            content = row["content"]
            lowered = content.lower()
            if any(needle not in lowered for needle in needles):
                continue
            index = lowered.find(needles[0])
            start = max(0, index - 20)
            snippet = content[start : index + len(needles[0]) + 20]
            hits.append(
                {"session_id": row["session_id"], "snippet": snippet, "rank": 0.0}
            )
            if len(hits) >= limit:
                break
        return hits
