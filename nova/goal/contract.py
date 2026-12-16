"""Structured completion contract for session goals (Hermes-style five fields).

The contract names the single terminal outcome, what proves it, what must
not regress, where the work may go, and when the agent must stop and ask.
Every field is optional; an empty contract changes no prompt.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

MAX_CONTRACT_FIELD = 2000

_FIELDS = ("outcome", "verification", "constraints", "boundaries", "stop_when")

_ALIASES = {
    "outcome": "outcome",
    "verification": "verification",
    "verify": "verification",
    "verified by": "verification",
    "constraints": "constraints",
    "preserve": "constraints",
    "boundaries": "boundaries",
    "scope": "boundaries",
    "stop when": "stop_when",
    "blocked": "stop_when",
}


def _normalize_label(label: str) -> str | None:
    """Map a raw ``label:`` prefix to its contract field, or None."""
    return _ALIASES.get(label.strip().lower().replace("_", " "))


@dataclass(frozen=True)
class GoalContract:
    """Five optional completion criteria; empty strings mean unset."""

    outcome: str = ""
    verification: str = ""
    constraints: str = ""
    boundaries: str = ""
    stop_when: str = ""

    def to_dict(self) -> dict[str, str]:
        """Return every field (empty ones as ""), so the frontend sees one shape."""
        return {
            "outcome": self.outcome,
            "verification": self.verification,
            "constraints": self.constraints,
            "boundaries": self.boundaries,
            "stop_when": self.stop_when,
        }

    def is_empty(self) -> bool:
        """Whether no field carries a value."""
        return not (
            self.outcome
            or self.verification
            or self.constraints
            or self.boundaries
            or self.stop_when
        )

    def render_block(self) -> str:
        """Render the prompt block; empty fields are skipped, all-empty is ""."""
        if self.is_empty():
            return ""
        lines = ["Completion contract:"]
        if self.outcome:
            lines.append(f"- Outcome: {self.outcome}")
        if self.verification:
            lines.append(f"- Verification: {self.verification}")
        if self.constraints:
            lines.append(f"- Constraints: {self.constraints}")
        if self.boundaries:
            lines.append(f"- Boundaries: {self.boundaries}")
        if self.stop_when:
            lines.append(f"- Stop when: {self.stop_when}")
        return "\n".join(lines)


def parse_contract_lines(text: str) -> tuple[str, GoalContract]:
    """Split *text* into a headline and a contract from inline ``label: value`` lines.

    A line counts only when its pre-colon label (case-insensitive, leading
    spaces tolerated) is a known alias; any other ``word: ...`` line (for
    example "Fix bug: crash on save") stays in the headline. A repeated field
    appends its later values with a newline. Blank headline lines are folded,
    and when nothing remains the original text is kept as the headline with
    an empty contract so the objective never goes missing.
    """
    values: dict[str, list[str]] = {}
    kept: list[str] = []
    for line in text.splitlines():
        field: str | None = None
        value = ""
        if ":" in line:
            label, _, rest = line.partition(":")
            # A label is one short run of letters, spaces, and underscores;
            # anything else (a sentence that happens to hold a colon) is not.
            if label.strip() and all(
                char.isalpha() or char in (" ", "_") for char in label.strip()
            ):
                field = _normalize_label(label)
                value = rest.strip()
        if field is not None:
            values.setdefault(field, []).append(value)
        else:
            kept.append(line.strip())
    # Fold blank runs and drop leading/trailing blanks.
    folded: list[str] = []
    for line in kept:
        if not line:
            if folded and folded[-1] != "":
                folded.append("")
            continue
        folded.append(line)
    while folded and folded[-1] == "":
        folded.pop()
    headline = "\n".join(folded)
    if not headline:
        return text, GoalContract()
    return headline, GoalContract(
        **{name: "\n".join(values.get(name, [])) for name in _FIELDS}
    )


def contract_from_dict(data: Mapping[str, object]) -> GoalContract:
    """Build a contract from a mapping; unknown keys are the caller's 400.

    Raises:
        ValueError: When a key is unknown, a value is not a string, or a
            value runs past MAX_CONTRACT_FIELD characters.
    """
    values: dict[str, str] = {}
    for key, value in data.items():
        if key not in _FIELDS:
            raise ValueError(f"Unknown contract field: {key!r}.")
        if not isinstance(value, str):
            raise ValueError(f"Contract field {key!r} must be a string.")
        if len(value) > MAX_CONTRACT_FIELD:
            raise ValueError(
                f"Contract field {key!r} is limited to {MAX_CONTRACT_FIELD} "
                f"characters (got {len(value)})."
            )
        values[key] = value
    return GoalContract(**values)
