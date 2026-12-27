"""Structured audit events with a local JSONL sink by default.

One append-only line per event under ``$NOVA_HOME/logs/audit.jsonl``. A sink
failure is logged and swallowed: an audit backend being down must never take a
turn or an approval down with it. Enterprise deployments install their own sink
(e.g. a SIEM exporter) through :func:`set_audit_sink`.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from nova.identity import Identity, current_identity

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuditEvent:
    """One auditable action.

    Attributes:
        event: Stable event name, e.g. ``approval.resolved``.
        tenant_id: Tenant the actor belongs to.
        user_id: Actor identifier.
        action: Action attempted.
        resource: Resource the action applied to.
        outcome: ``allowed``, ``denied``, ``error`` or empty.
        metadata: Extra structured detail.
        created_at: Epoch milliseconds when the event was recorded.
    """

    event: str
    tenant_id: str
    user_id: str
    action: str = ""
    resource: str = ""
    outcome: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serialisable event shape."""
        return {
            "event": self.event,
            "tenant_id": self.tenant_id,
            "user_id": self.user_id,
            "action": self.action,
            "resource": self.resource,
            "outcome": self.outcome,
            "metadata": self.metadata,
            "created_at": self.created_at,
        }


@runtime_checkable
class AuditSink(Protocol):
    """Destination for audit events."""

    def write(self, event: AuditEvent) -> None:
        """Persist one event."""
        ...


class JsonlAuditSink:
    """Append one JSON line per event to *path*."""

    def __init__(self, path: Path) -> None:
        """Store the target file path; no IO happens here."""
        self.path = Path(path)

    def write(self, event: AuditEvent) -> None:
        """Append *event* as one JSON line; failures are logged, never raised."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            log.warning("audit write failed for %s", self.path, exc_info=True)


class NullAuditSink:
    """Drop every event (useful for tests and opt-out deployments)."""

    def write(self, event: AuditEvent) -> None:
        """Discard *event*."""
        return


_sink: AuditSink | None = None


def default_audit_sink() -> AuditSink:
    """Return the community default sink under the Nova logs directory."""
    from nova.settings import nova_home

    return JsonlAuditSink(nova_home() / "logs" / "audit.jsonl")


def get_audit_sink() -> AuditSink:
    """Return the installed sink, or the default local JSONL sink."""
    return _sink if _sink is not None else default_audit_sink()


def set_audit_sink(sink: AuditSink | None) -> None:
    """Install an audit sink, or ``None`` to restore the local JSONL sink."""
    global _sink
    _sink = sink


def record_audit(
    event: str,
    *,
    action: str = "",
    resource: str = "",
    outcome: str = "",
    metadata: dict[str, Any] | None = None,
    identity: Identity | None = None,
) -> AuditEvent:
    """Build an audit event from the current identity and write it.

    Args:
        event: Stable event name.
        action: Action attempted.
        resource: Resource the action applied to.
        outcome: Outcome classification.
        metadata: Extra structured detail.
        identity: Actor override; defaults to the current identity.

    Returns:
        The event that was recorded, even when the sink failed.
    """
    actor = identity or current_identity()
    audit_event = AuditEvent(
        event=event,
        tenant_id=actor.tenant_id,
        user_id=actor.user_id,
        action=action,
        resource=resource,
        outcome=outcome,
        metadata=dict(metadata or {}),
        created_at=int(time.time() * 1000),
    )
    try:
        get_audit_sink().write(audit_event)
    except Exception:
        log.warning("audit sink failed for %s", event, exc_info=True)
    return audit_event


__all__ = [
    "AuditEvent",
    "AuditSink",
    "JsonlAuditSink",
    "NullAuditSink",
    "default_audit_sink",
    "get_audit_sink",
    "record_audit",
    "set_audit_sink",
]
