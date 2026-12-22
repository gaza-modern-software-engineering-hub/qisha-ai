"""F05-01: M14 deletion hook contract.

M14 coordinates lifecycle deletion through injected adapters.
Data-owning modules remain responsible for their own records.

A request object is NOT authorization to delete.
M14 must verify an effective approved retention schedule,
authorization, tenant scope and audit requirements before invocation.
The composition root registers injected hooks by owning module and supported
category. M14 selects only the registered owner and rejects missing or
ambiguous matches. The owner retains responsibility for its own data.
For jobs, the runtime contract requires current authority and the active
lease fence at effects and completion.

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
    """Verification evidence from the registered owner, not authorization."""

    tenant_id: str
    category: str
    job_id: str
    module_id: str
    verification_ref: str
    schedule_version_ref: str


class OwnedDataDeletionHook(Protocol):
    """Injected port implemented by a data-owning module."""

    def delete_expired(
        self, *, request: DeletionRequest
    ) -> DeletionReceipt:
        """Return evidence for an authorized request within the owner's scope.

        M14 must match the receipt to the request's tenant, category, job and
        approved schedule version, and to the registered owner. A missing or
        mismatched receipt cannot be accepted as completion.
        """
        ...


def create_lifecycle_app(service, **bindings):
    """Construct the API-RT-01/02/04 surface from trusted bindings."""
    from .lifecycle_http import create_lifecycle_app as _create

    return _create(service, **bindings)


def create_jobs_app(service, **bindings):
    """Construct the API-M-10 job status surface."""
    from .jobs_http import create_jobs_app as _create

    return _create(service, **bindings)


def readiness_matrix():
    from .jobs import readiness_matrix as _matrix
    return _matrix()


def acceptance_matrix():
    from .verification import acceptance_matrix as _matrix
    return _matrix()


def owner_gate(matrix, **bindings):
    from .verification import owner_gate as _gate
    return _gate(matrix, **bindings)


def verify_rtm(rows, ac_evidence, historical_ids):
    from .verification import verify_rtm as _verify
    return _verify(rows, ac_evidence, historical_ids)
