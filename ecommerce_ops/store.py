"""Idempotency, append-only audit log, and the human-review queue.

Shopify retries webhooks; n8n can re-run executions. The same event ID must
never reserve stock or queue a review twice. In production this store is a
database table with a unique constraint on ``event_id`` — the interface is
the same.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True)
class AuditEntry:
    at: datetime
    event_id: str
    action: str
    detail: str


@dataclass
class EventStore:
    _seen: set[str] = field(default_factory=set)
    audit_log: list[AuditEntry] = field(default_factory=list)
    review_queue: list[dict] = field(default_factory=list)

    def claim(self, event_id: str) -> bool:
        """Return True the first time an event ID is seen, False on replay."""
        if event_id in self._seen:
            self.audit(event_id, "duplicate_ignored", "webhook replay; no state changed")
            return False
        self._seen.add(event_id)
        return True

    def audit(self, event_id: str, action: str, detail: str,
              at: datetime | None = None) -> None:
        self.audit_log.append(AuditEntry(
            at=at or datetime.now(timezone.utc), event_id=event_id,
            action=action, detail=detail))

    def queue_review(self, item: dict) -> None:
        self.review_queue.append(item)
