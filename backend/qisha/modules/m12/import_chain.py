"""Canonical serialization for the PostgreSQL import audit stream."""

import hashlib
import json


IMPORT_CHAIN_TYPES = (
    "import.batch_created", "import.validation_started", "import.commit_requested",
    "import.staged", "import.rejected", "import.reimport_identical", "import.discarded",
    "import.validated", "import.committed", "import.commit_failed",
    "import.validation_failed", "import.denied",
)


def import_chain_hash(previous, tenant, event_id, event_type, actor, batch,
                      outcome, reason, versions, justification):
    """Compute the same link for current writes and internal verification."""
    serialized = json.dumps(
        [tenant, event_id, event_type, actor, batch, outcome, reason, versions, justification],
        separators=(",", ":"), sort_keys=True,
    )
    return hashlib.sha256(bytes.fromhex(previous) + serialized.encode()).hexdigest()
