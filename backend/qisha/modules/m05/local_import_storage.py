"""File-backed SQLite staging adapter for the local F05-06 L2 verification."""

import json
from datetime import datetime

from .import_gate import TemplateVersionMismatch, _resolve_verified_review


class LocalImportStorage:
    """Bind an idle, request-owned SQLite connection to one authorized L2 batch.

    The local schema is installed by the integration suite. All evidence and
    authority changes must use the same database, including revocation from
    another connection. BEGIN IMMEDIATE then makes the evidence read and
    staging one ordered operation with respect to those changes.
    """

    def __init__(self, connection, *, batch, template_version_id, purpose, clock):
        if batch.privacy_level != "L2" or batch.resource_type != "R10":
            raise ValueError("Local staging requires an L2 import batch")
        self.connection = connection
        self.clock = clock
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
        self, *, batch_id, template_version_id, source_sha256, rows, expected_review=None,
    ):
        if batch_id != self.batch_id:
            return False
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            if not self._can_stage(template_version_id, source_sha256, expected_review):
                self.connection.execute("ROLLBACK")
                return False
            self.connection.execute(
                """UPDATE import_batch SET state = 'staged', source_sha256 = ?
                   WHERE tenant_id = ? AND batch_id = ?""",
                (source_sha256, self.binding["tenant_id"], self.batch_id),
            )
            self.connection.executemany(
                """INSERT INTO source_record (tenant_id, batch_id, row_number, cells)
                   VALUES (?, ?, ?, ?)""",
                (
                    (self.binding["tenant_id"], self.batch_id, number,
                     json.dumps(cells, ensure_ascii=False))
                    for number, cells in enumerate(rows, 1)
                ),
            )
            self.connection.execute("COMMIT")
            return True
        except BaseException:
            if self.connection.in_transaction:
                self.connection.execute("ROLLBACK")
            raise

    def _can_stage(self, template_version_id, digest, expected_review):
        batch = self.connection.execute(
            """SELECT template_version_id, requires_review FROM import_batch
               WHERE tenant_id = :tenant_id AND batch_id = :batch_id
                 AND program_id = :program_id AND cohort_id = :cohort_id
                 AND group_id IS :group_id AND submitter_id = :submitter_id
                 AND purpose = :purpose
                 AND privacy_level = 'L2' AND state = 'awaiting_upload'""",
            {**self.binding, "batch_id": self.batch_id},
        ).fetchone()
        if batch is None:
            return False
        stored_template_version_id, requires_review = batch
        if (template_version_id != stored_template_version_id
                or template_version_id != self.binding["template_version_id"]):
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
