"""File-backed SQLite staging adapter for the local F05-06 L2 verification."""

import json
from datetime import datetime

from ..m12.contracts import AuditOutcome
from .import_gate import TemplateVersionMismatch, _resolve_verified_review


class LocalImportStorage:
    """Bind an idle, request-owned SQLite connection to one authorized L2 batch.

    The caller binds the F05-07 M12 attempt runner to its independent denial
    store, trusted checkpoints and gap reporter. The runner owns the primary
    transaction for the review-authority check, staging writes and success audit.
    """

    def __init__(
        self, connection, *, batch, template_version_id, purpose, clock,
        run_audit_attempt,
    ):
        if batch.privacy_level != "L2" or batch.resource_type != "R10":
            raise ValueError("Local staging requires an L2 import batch")
        self.connection = connection
        self.clock = clock
        self.run_audit_attempt = run_audit_attempt
        self.batch_id = batch.resource_id
        self.binding = {
            "tenant_id": batch.tenant_id, "program_id": batch.program_id,
            "cohort_id": batch.cohort_id, "group_id": batch.group_id,
            "submitter_id": batch.created_by, "template_version_id": template_version_id,
            "purpose": purpose,
        }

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
    ):
        if (
            type(rows) not in (list, tuple)
            or type(rows_read) is not int or type(trailing_blanks) is not int
            or trailing_blanks < 0 or rows_read != len(rows) + trailing_blanks
            or any(
                type(row) is not dict or any(
                    type(header) is not str or type(value) is not str
                    for header, value in row.items()
                )
                for row in rows
            )
        ):
            raise ValueError("Invalid staging row contract")
        template_mismatch = False

        def authorize_staging():
            nonlocal template_mismatch
            try:
                return batch_id == self.batch_id and self._can_stage(
                    template_version_id, template_sha256, source_sha256, expected_review,
                )
            except TemplateVersionMismatch:
                template_mismatch = True
                return False

        def stage_rows(sql):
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
                     json.dumps(cells, ensure_ascii=False))
                    for number, cells in enumerate(rows, 1)
                ),
            )
            if updated.rowcount != 1 or inserted.rowcount != len(rows):
                raise RuntimeError("Staging effects did not reconcile")

        outcome = self.run_audit_attempt(
            connection=self.connection,
            tenant_id=self.binding["tenant_id"],
            actor_id=self.binding["submitter_id"],
            logical_key=self.batch_id,
            authorize=authorize_staging,
            mutate=stage_rows,
        )
        if outcome["outcome"] == AuditOutcome.SUCCEEDED.value:
            return True
        if outcome.get("reason_code") == "authorization_denied":
            if template_mismatch:
                raise TemplateVersionMismatch
            return False
        raise RuntimeError("staging_unavailable")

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
        if expected_review is None:
            return True
        if (
            expected_review.get("content_sha256") != digest
            or any(expected_review.get(key) != value for key, value in self.binding.items())
        ):
            return False
        return _resolve_verified_review(
            self.resolve_review, expected_review, self.clock(),
        ) is not None
