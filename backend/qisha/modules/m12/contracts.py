"""M12 audit contract consumed by local authentication and policy spikes.

This is a contract only. Durable storage, hash chaining, anchoring and
retention are outside this remediation. The field set follows W03-04 section 7
and deliberately has no free-text, credential, token or resource-value field,
so callers cannot place raw sensitive content in an event through this type.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol, Sequence


class AuditOutcome(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PERMITTED = "permitted"
    DENIED = "denied"


def _identified(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def _token(value):
    """A reference token, not free text: printable ASCII with no whitespace."""
    return (_identified(value) and len(value) <= 256 and value.isascii()
            and not any(char.isspace() for char in value)
            and any(char.isalnum() for char in value))


@dataclass(frozen=True, kw_only=True)
class AuditEvent:
    """Minimal sanitized event; references replace rationale text and values."""

    event_id: str
    occurred_at: datetime
    event_type: str
    tenant_id: str | None
    actor_id: str | None
    actor_role: str | None
    resource_type: str | None
    resource_id: str | None
    action: str
    outcome: AuditOutcome
    reason_code: str | None
    policy_version: str | None
    reference: str | None
    before_reference: str | None
    after_reference: str | None
    coi_result: str | None
    versions: tuple[str, ...] = ()
    justification_ref: str | None = None

    def __post_init__(self):
        if not _token(self.event_id) or not _token(self.event_type):
            raise ValueError("An audit event requires a printable event identifier and type")
        if not _token(self.action):
            raise ValueError("An audit event requires a printable action")
        if not isinstance(self.outcome, AuditOutcome):
            raise ValueError("An audit event requires a known outcome")
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError("Audit time must be timezone-aware")
        if (self.actor_id is None) != (self.actor_role is None):
            raise ValueError("Actor identifier and actor role must be supplied together")
        if self.outcome in (AuditOutcome.DENIED, AuditOutcome.FAILED) and not _token(self.reason_code):
            raise ValueError("A failed or denied event requires a coded reason")
        for value in (self.tenant_id, self.actor_id, self.actor_role, self.resource_type,
                      self.resource_id, self.reason_code, self.policy_version,
                      self.reference, self.before_reference, self.after_reference,
                      self.coi_result, self.justification_ref):
            if value is not None and not _token(value):
                raise ValueError("Audit references must be printable, whitespace-free identifiers")
        versions = tuple(self.versions)
        if any(not _token(value) for value in versions):
            raise ValueError("Audit version references must be printable identifiers")
        object.__setattr__(self, "versions", versions)


class AuditRecorder(Protocol):
    """Injected append port. The local implementation remains in memory."""

    def append(self, event: AuditEvent) -> None:
        """Persist one event or raise. Callers fail closed on success events."""
        ...


def append_all(recorder: AuditRecorder | None, events: Sequence[AuditEvent]) -> None:
    """Small helper for adapters; storage behaviour stays with the recorder."""
    if recorder is None:
        raise ValueError("An audit recorder is required")
    for event in events:
        recorder.append(event)
