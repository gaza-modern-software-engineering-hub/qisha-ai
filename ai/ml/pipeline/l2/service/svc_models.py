"""Typed request and response bodies. Request bodies forbid unknown fields, so a tenant, principal or role can never be supplied in one."""
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

import svc_paths  # noqa: F401

Ident = str


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Open(BaseModel):
    """Responses: the documented fields are guaranteed; further domain fields may be added without breaking clients."""
    model_config = ConfigDict(extra="allow", protected_namespaces=())


class InstitutionConfigIn(Body):
    domains: list[str] = Field(min_length=1, max_length=5)
    objectives: list[str] = Field(min_length=1, max_length=10)
    prediction_offset_days: float = Field(ge=0)


class RecordIn(Body):
    entity: str = Field(max_length=40)
    record: dict[str, Any]


class RecordBatchIn(Body):
    items: list[RecordIn] = Field(min_length=1, max_length=5000)


class OutcomeIn(Body):
    record: dict[str, Any]


class DatasetIn(Body):
    offset_days: Optional[float] = Field(default=None, ge=0)
    label_known_at: Optional[float] = Field(default=None, ge=0)


class Partition(Body):
    dev_cutoff: float
    eval_from: float
    eval_to: float


class TrainingIn(Body):
    dataset_ids: list[Ident] = Field(min_length=1, max_length=20)
    strategy: str = Field(default="AUTO", max_length=60)
    partition: Partition
    reason: str = Field(default="", max_length=200)
    kind: Literal["initial", "retraining"] = "initial"
    baseline_ids: list[Ident] = Field(default_factory=list, max_length=5)


class EvaluationIn(Body):
    dataset_ids: list[Ident] = Field(min_length=1, max_length=20)
    partition: Partition


class ReviewIn(Body):
    decision: Literal["APPROVE", "REJECT", "ACTIVATE", "RETIRE", "ROLLBACK", "REVOKE"]
    note: str = Field(default="", max_length=200)


class RevocationIn(Body):
    scope: Literal["learners", "sources", "datasets"]
    ids: list[Ident] = Field(min_length=1, max_length=10000)
    reason: str = Field(max_length=40)


class DeletionIn(Body):
    category: Literal["ml.learner_data"]
    job_id: Ident = Field(min_length=1, max_length=96)
    schedule_version_ref: Ident = Field(min_length=1, max_length=96)


class LearnerQuery(Body):
    learner_id: Ident = Field(max_length=64)
    course_id: Ident = Field(max_length=64)
    as_of: float = Field(ge=0)


class ErrorDetail(BaseModel):
    code: str
    category: str
    message: str
    retryable: bool
    correlation_id: str


class ErrorBody(BaseModel):
    error: ErrorDetail


class IngestOut(Open):
    result: str


class BatchOut(Open):
    counts: dict[str, int]


class DatasetOut(Open):
    status: str
    manifest: dict[str, Any]


class ReadinessOut(Open):
    state: str
    reasons: list[str]


class AvailabilityOut(Open):
    objective: str
    state: str
    available: bool
    model_version: Optional[str] = None
    reasons: list[str]


class PredictionOut(Open):
    objective: str
    readiness_state: str
    model_version: Optional[str] = None
    measurements: dict[str, Any]
    prediction: Optional[dict[str, Any]] = None


class JobOut(Open):
    job_id: str
    kind: str
    state: str
    attempts: int
    failure_reason: Optional[str] = None
    request_id: Optional[str] = None
    version: Optional[str] = None
    decision: Optional[str] = None


class ReviewOut(Open):
    version: str
    state: str
    active: Optional[str] = None
    simulated: bool
