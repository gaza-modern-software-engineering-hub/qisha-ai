"""Controlled I-12 and I-13 request contracts for the guarded local profile."""

from dataclasses import dataclass, field
from json import loads
from re import fullmatch
from uuid import UUID

from .reasons import validate_operator_reason


class QuarantineError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class QuarantineCommand:
    version: int
    replay_key: str | None
    decision: str | None
    accepted_record_id: str | None
    reason_code: str
    reason_note: str | None = field(repr=False)


_RESOLUTION_CODES = {
    "accept_record": "source_record_verified",
    "reject_all": "no_source_record_verified",
}
_ESCALATION_CODE = "further_independent_review_needed"


def _closed_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("invalid UUID")
    return value


def parse_quarantine_command(environ, operation):
    """Validate the closed request after authentication and unsafe-request checks."""
    if operation not in ("resolve", "escalate"):
        raise ValueError("unknown quarantine operation")

    if "HTTP_IF_MATCH" not in environ:
        raise QuarantineError(428, "precondition_required")
    tag = fullmatch(r'"([1-9][0-9]{0,17})"', environ["HTTP_IF_MATCH"])
    if tag is None:
        raise QuarantineError(412, "precondition_failed")

    declared_length = environ.get("CONTENT_LENGTH", "")
    if environ.get("QUERY_STRING"):
        raise QuarantineError(400, "unknown_parameter")
    if (environ.get("HTTP_TRANSFER_ENCODING")
            or not fullmatch(r"[0-9]{1,10}", declared_length)):
        raise QuarantineError(400, "malformed_request")
    length = int(declared_length)
    if length > 65536:
        raise QuarantineError(413, "payload_too_large")
    if environ.get("CONTENT_TYPE", "").partition(";")[0].strip().lower() != "application/json":
        raise QuarantineError(415, "unsupported_media_type")

    try:
        raw = environ["wsgi.input"].read(length)
        if len(raw) != length:
            raise ValueError("incomplete body")
        body = loads(raw.decode("utf-8"), object_pairs_hook=_closed_object)
    except (KeyError, RecursionError, ValueError):
        raise QuarantineError(400, "malformed_request") from None

    try:
        if type(body) is not dict:
            raise ValueError("expected object")
        replay_key = (_uuid(environ["HTTP_IDEMPOTENCY_KEY"])
                      if "HTTP_IDEMPOTENCY_KEY" in environ else None)
        decision = accepted_record_id = None
        if operation == "resolve":
            decision = body.get("decision")
            if decision == "accept_record" and body.keys() == {
                "decision", "accepted_record_id", "reason",
            }:
                accepted_record_id = _uuid(body["accepted_record_id"])
            elif decision != "reject_all" or body.keys() != {"decision", "reason"}:
                raise ValueError("invalid resolution payload")
            expected_code = _RESOLUTION_CODES[decision]
        else:
            if body.keys() != {"reason"}:
                raise ValueError("invalid escalation payload")
            expected_code = _ESCALATION_CODE
        reason_code, reason_note = validate_operator_reason(expected_code, body["reason"])
    except ValueError:
        raise QuarantineError(422, "validation_failed") from None

    return QuarantineCommand(
        version=int(tag[1]),
        replay_key=replay_key,
        decision=decision,
        accepted_record_id=accepted_record_id,
        reason_code=reason_code,
        reason_note=reason_note,
    )
