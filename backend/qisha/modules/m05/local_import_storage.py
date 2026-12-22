"""File-backed SQLite staging adapter for the local F05-06 L2 verification."""

import json
from datetime import datetime
from types import MappingProxyType
from uuid import uuid4

from ..m12.contracts import AuditOutcome
from .import_gate import (
    TemplateVersionMismatch,
    _CODE,
    _CONTEXT_HEADERS,
    _SHA256_HEX,
    _UNSUPPORTED_CONTEXT_KEYS,
    _confusable_header,
    _header_key,
    _prohibited,
    _resolve_verified_review,
)


class LocalImportStorage:
    """Bind an idle, request-owned SQLite connection to one authorized L2 batch.

    The caller binds the F05-07 M12 attempt runner to its independent denial
    store, trusted checkpoints and gap reporter. The runner owns the primary
    transaction for the review-authority check, staging writes and success audit.
    The request-bound current-authority port supplies the existing M02 decision
    as an affirmative boolean using current actor and scope evidence. It runs
    inside BEGIN IMMEDIATE. Authority stored elsewhere is a trusted snapshot
    and is not locked by SQLite.
    """

    def __init__(
        self, connection, *, batch, template_version_id, purpose, clock,
        run_audit_attempt, authorize_current,
    ):
        if batch.privacy_level != "L2" or batch.resource_type != "R10":
            raise ValueError("Local staging requires an L2 import batch")
        self.connection = connection
        self.clock = clock
        self.run_audit_attempt = run_audit_attempt
        self.authorize_current = authorize_current
        self.batch_id = batch.resource_id
        self.binding = MappingProxyType({
            "tenant_id": batch.tenant_id, "program_id": batch.program_id,
            "cohort_id": batch.cohort_id, "group_id": batch.group_id,
            "submitter_id": batch.created_by, "template_version_id": template_version_id,
            "purpose": purpose,
        })

    def resolve_review(self, reference):
        cursor = self.connection.execute(
            """SELECT review_id AS id, tenant_id, program_id, cohort_id, group_id,
                      submitter_id, template_version_id, purpose, custodian_id,
                      content_sha256, state, authority_current, reviewed_at,
                      expires_at, revoked_at
               FROM redaction_review WHERE tenant_id = ? AND review_id = ?""",
            (self.binding["tenant_id"], reference),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        review = dict(zip((column[0] for column in cursor.description), row))
        review["authority_current"] = review["authority_current"] == 1
        for key in ("reviewed_at", "expires_at"):
            review[key] = datetime.fromisoformat(review[key])
        return review

    def staging(
        self, *, batch_id, template_version_id, template_sha256, source_sha256,
        rows, rows_read, trailing_blanks, expected_review=None,
        header_order=None,
    ):
        if (
            type(rows) not in (list, tuple)
            or type(rows_read) is not int or type(trailing_blanks) is not int
            or trailing_blanks < 0 or rows_read != len(rows) + trailing_blanks
            or any(type(digest) is not str or not _SHA256_HEX.fullmatch(digest)
                   for digest in (template_sha256, source_sha256))
            or type(batch_id) is not str or type(template_version_id) is not str
        ):
            raise ValueError("Invalid staging row contract")
        if header_order is not None and (
                type(header_order) not in (list, tuple)
                or any(type(h) is not str or not _CODE.fullmatch(h)
                       for h in header_order)
                or len(set(header_order)) != len(header_order)):
            raise ValueError("Invalid staging header order")
        rows = self._serialize_rows(tuple(rows))
        if expected_review is not None:
            if (type(expected_review) is not dict
                    or any(type(key) is not str for key in expected_review)
                    or expected_review.keys() != self.binding.keys() | {"id", "content_sha256", "custodian_id"}
                    or any(type(value) is not str and not (key == "group_id" and value is None)
                           for key, value in expected_review.items())):
                raise ValueError("Invalid redaction evidence")
            expected_review = expected_review.copy()

        attempt = {
            "tenant_id": self.binding["tenant_id"],
            "actor_id": self.binding["submitter_id"],
            "logical_key": self.batch_id,
            "physical_attempt_id": uuid4().hex,
        }
        template_mismatch = False
        authorized = None
        mutated = False

        def authorize_staging():
            nonlocal template_mismatch, authorized
            if not self.connection.in_transaction or authorized is not None:
                raise RuntimeError("staging_unavailable")
            try:
                authorized = batch_id == self.batch_id and self._can_stage(
                    template_version_id, template_sha256, source_sha256, expected_review,
                )
            except TemplateVersionMismatch:
                template_mismatch = True
                authorized = False
            return authorized

        def stage_rows(sql):
            nonlocal mutated
            if authorized is not True or mutated or not self.connection.in_transaction:
                raise RuntimeError("staging_unavailable")
            updated = sql.execute(
                """UPDATE import_batch SET state = 'staged', source_sha256 = ?,
                          rows_read = ?, trailing_blanks = ?
                   WHERE tenant_id = ? AND batch_id = ?""",
                (source_sha256, rows_read, trailing_blanks, self.binding["tenant_id"], self.batch_id),
            )
            inserted = sql.executemany(
                """INSERT INTO source_record (tenant_id, batch_id, row_number, cells)
                   VALUES (?, ?, ?, ?)""",
                (
                    (self.binding["tenant_id"], self.batch_id, number,
                     cells)
                    for number, cells in enumerate(rows, 1)
                ),
            )
            if updated.rowcount != 1 or inserted.rowcount != len(rows):
                raise RuntimeError("Staging effects did not reconcile")
            if not self._staging_matches(sql, attempt["tenant_id"], source_sha256,
                                         rows_read, trailing_blanks, rows):
                raise RuntimeError("Staging effects did not reconcile")
            mutated = True

        outcome = self.run_audit_attempt(
            connection=self.connection,
            **attempt,
            authorize=authorize_staging,
            mutate=stage_rows,
        )
        if (type(outcome) is not dict or self.connection.in_transaction
                or any(type(key) is not str or type(value) is not str for key, value in outcome.items())
                or any(outcome.get(key) != expected for key, expected in attempt.items())):
            raise RuntimeError("staging_unavailable")
        if (outcome.keys() == attempt.keys() | {"outcome"}
                and outcome["outcome"] == AuditOutcome.SUCCEEDED.value and mutated):
            if self._verify_committed_attempt(attempt, source_sha256, rows_read, trailing_blanks, rows):
                return True
        if (outcome == {**attempt, "outcome": AuditOutcome.DENIED.value,
                        "reason_code": "authorization_denied"} and authorized is False and not mutated):
            if template_mismatch:
                raise TemplateVersionMismatch
            return False
        raise RuntimeError("staging_unavailable")

    def _serialize_rows(self, rows):
        context = {_header_key(header): ("L2" if field == "privacy_level" else self.binding[field])
                   for header, field in _CONTEXT_HEADERS.items()}
        serialized, fields = [], None
        for row in rows:
            if type(row) is not dict or not row:
                raise ValueError("Invalid staging row contract")
            row = row.copy()
            normalized = set()
            for header, value in row.items():
                if (type(header) is not str or type(value) is not str or not _CODE.fullmatch(header)
                        or _confusable_header(header) or _prohibited(header, {})):
                    raise ValueError("Invalid staging row contract")
                key = _header_key(header)
                if (not key or key in normalized or key in _UNSUPPORTED_CONTEXT_KEYS
                        or (key in context and value != context[key])):
                    raise ValueError("Invalid staging row contract")
                normalized.add(key)
                value.encode("utf-8")
            if fields is not None and fields != row.keys():
                raise ValueError("Invalid staging row contract")
            fields = row.keys()
            serialized.append(json.dumps(row, ensure_ascii=False))
        return tuple(serialized)

    def _verify_committed_attempt(self, attempt, digest, rows_read, trailing_blanks, rows):
        # The trusted M12 runner owns transaction and chain verification. These
        # reads bind its answer to this attempt's visible effects and event.
        event = self.connection.execute(
            "SELECT content FROM audit_event WHERE tenant_id = ? AND physical_attempt_id = ?",
            (attempt["tenant_id"], attempt["physical_attempt_id"]),
        ).fetchone()
        if event is None:
            return False
        content = json.loads(event[0])
        expected = {key: value for key, value in attempt.items() if key != "tenant_id"}
        expected["outcome"] = AuditOutcome.SUCCEEDED.value
        if (type(content) is not dict or content.keys() != expected.keys() | {"occurred_at"}
                or any(content[key] != value for key, value in expected.items())
                or datetime.fromisoformat(content["occurred_at"]).utcoffset() is None):
            return False
        return self._staging_matches(self.connection, attempt["tenant_id"], digest, rows_read,
                                     trailing_blanks, rows)

    def _staging_matches(self, sql, tenant_id, digest, rows_read, trailing_blanks, rows):
        scope = (tenant_id, self.batch_id)
        staged = sql.execute(
            """SELECT state, source_sha256, rows_read, trailing_blanks FROM import_batch
               WHERE tenant_id = ? AND batch_id = ?""", scope,
        ).fetchone()
        if staged is None or tuple(staged) != ("staged", digest, rows_read, trailing_blanks):
            return False
        records = sql.execute(
            """SELECT row_number, cells FROM source_record WHERE tenant_id = ? AND batch_id = ?
               ORDER BY row_number""", scope,
        ).fetchall()
        return [tuple(record) for record in records] == list(enumerate(rows, 1))

    def _can_stage(self, template_version_id, template_sha256, digest, expected_review):
        batch = self.connection.execute(
            """SELECT template_version_id, template_sha256, requires_review FROM import_batch
               WHERE tenant_id = :tenant_id AND batch_id = :batch_id
                 AND program_id = :program_id AND cohort_id = :cohort_id
                 AND group_id IS :group_id AND submitter_id = :submitter_id
                 AND purpose = :purpose
                 AND privacy_level = 'L2' AND state = 'awaiting_upload'""",
            {**self.binding, "batch_id": self.batch_id},
        ).fetchone()
        if batch is None:
            return False
        stored_template_version_id, stored_template_sha256, requires_review = batch
        if (template_version_id != stored_template_version_id
                or template_version_id != self.binding["template_version_id"]
                or template_sha256 != stored_template_sha256):
            raise TemplateVersionMismatch
        if bool(requires_review) != (expected_review is not None):
            return False
        current = self.authorize_current(batch_id=self.batch_id, **self.binding)
        if type(current) is not bool:
            raise RuntimeError("staging_unavailable")
        if not current:
            return False
        if expected_review is not None and (
            expected_review["content_sha256"] != digest
            or any(expected_review[key] != value for key, value in self.binding.items())
            or _resolve_verified_review(self.resolve_review, expected_review, self.clock()) is None
        ):
            return False
        return True
