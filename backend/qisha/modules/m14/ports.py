"""F05-01: M14 deletion hook contract.

M14 coordinates lifecycle deletion through injected adapters.
Data-owning modules remain responsible for their own records.

A request object is NOT authorization to delete.
M14 must verify an effective approved retention schedule,
authorization, tenant scope and audit requirements before invocation.

No deletion, database access or ledger writing is implemented here.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DeletionRequest:
    tenant_id: str
    category: str
    job_id: str
    schedule_version_ref: str


@dataclass(frozen=True)
class DeletionReceipt:
    tenant_id: str
    category: str
    job_id: str
    module_id: str
    verification_ref: str


class OwnedDataDeletionHook(Protocol):
    """Injected port implemented by a data-owning module."""

    def delete_expired(
        self, *, request: DeletionRequest
    ) -> DeletionReceipt:
        """Delete authorized scoped data and return a verification reference."""
        ...
