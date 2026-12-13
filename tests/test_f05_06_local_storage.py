"""F05-06 SQLite checks using generated L2 data.

Local evidence for AC-234/264/310 and TP-130 on pre-persistence rejection,
TP-131 on row reconciliation, and the staging rollback part of AC-275/TP-133.
S1-BL-029 adds staging audit checks for ADR-012, TP-029, AC-235 and AC-258.
"""

import json
import sqlite3
import unittest
from contextlib import closing
from datetime import timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from test_f05_06_import_gate import (
    BATCH_ID, COHORT, FEEDBACK, FIXTURE_LIMITS, NOW, PROGRAM, PSEUDO_ID, PURPOSE,
    REDACTION_REASON, REVIEW_ID, SCORE, TEMPLATE_ID, TENANT, UNKNOWN_HEADER,
    UPLOADER, score_csv,
)

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import FeatureFlags, Principal, Resource, authorize
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m05.import_gate import template_content_sha256, upload_file
from qisha.modules.m05.local_import_storage import LocalImportStorage
from qisha.modules.m12.audit_chain import initialize_chain, run_local_audited, verify_chain


_SCHEMA = """
CREATE TABLE import_batch (
    tenant_id TEXT NOT NULL, batch_id TEXT NOT NULL, program_id TEXT NOT NULL,
    cohort_id TEXT NOT NULL, group_id TEXT, submitter_id TEXT NOT NULL,
    template_version_id TEXT NOT NULL, template_sha256 TEXT NOT NULL, purpose TEXT NOT NULL,
    privacy_level TEXT NOT NULL CHECK (privacy_level = 'L2'),
    requires_review INTEGER NOT NULL DEFAULT 0 CHECK (requires_review IN (0, 1)),
    state TEXT NOT NULL DEFAULT 'awaiting_upload', source_sha256 TEXT,
    rows_read INTEGER, trailing_blanks INTEGER,
    PRIMARY KEY (tenant_id, batch_id)
);
CREATE TABLE redaction_review (
    tenant_id TEXT NOT NULL, review_id TEXT NOT NULL, program_id TEXT NOT NULL,
    cohort_id TEXT NOT NULL, group_id TEXT, submitter_id TEXT NOT NULL,
    template_version_id TEXT NOT NULL, purpose TEXT NOT NULL,
    custodian_id TEXT NOT NULL, content_sha256 TEXT NOT NULL,
    state TEXT NOT NULL, authority_current INTEGER NOT NULL,
    reviewed_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT,
    PRIMARY KEY (tenant_id, review_id)
);
CREATE TABLE source_record (
    tenant_id TEXT NOT NULL, batch_id TEXT NOT NULL, row_number INTEGER NOT NULL,
    cells TEXT NOT NULL, PRIMARY KEY (tenant_id, batch_id, row_number),
    FOREIGN KEY (tenant_id, batch_id) REFERENCES import_batch (tenant_id, batch_id)
);
"""
_DML = ("INSERT", "UPDATE", "DELETE", "REPLACE")


class LocalImportStorageTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory(prefix="qisha-f05-06-l2-"))
        self.db_path = Path(temp) / "synthetic.sqlite"
        self.db = self.enterContext(closing(
            sqlite3.connect(self.db_path, isolation_level=None),
        ))
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(_SCHEMA)
        self.principal = Principal(TENANT, UPLOADER, Role.ME_OFFICER, "synthetic-session", 1)
        self.batch = Resource(
            TENANT, "R10", BATCH_ID, PROGRAM, COHORT, UPLOADER,
            "awaiting_upload", "L2", created_by=UPLOADER,
        )
        self.denial_path = self.db_path.with_name("staging-denials.sqlite")
        initialize_chain(self.db)
        success_anchor = verify_chain(self.db, TENANT, "success")
        with closing(sqlite3.connect(self.denial_path)) as denials:
            initialize_chain(denials)
            denial_anchor = verify_chain(denials, TENANT, "denial")
        self.audit_gaps = []
        self.storage = LocalImportStorage(
            self.db, batch=self.batch, template_version_id=TEMPLATE_ID,
            purpose=PURPOSE, clock=lambda: NOW,
            run_audit_attempt=partial(
                run_local_audited, denial_path=self.denial_path,
                success_anchor=success_anchor, denial_anchor=denial_anchor,
                report_gap=self.audit_gaps.append,
            ),
        )
        self.template = {
            **FIXTURE_LIMITS,
            "id": TEMPLATE_ID, "status": "approved", "format": "csv",
            "fields": {
                "pseudo_id": {"classification": "required", "type": "pseudo_id"},
                "raw_score": {"classification": "required", "type": "decimal"},
            },
        }
        self.db.execute(
            """INSERT INTO import_batch (
                   tenant_id, batch_id, program_id, cohort_id, submitter_id,
                   template_version_id, template_sha256, purpose, privacy_level
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'L2')""",
            (TENANT, BATCH_ID, PROGRAM, COHORT, UPLOADER, TEMPLATE_ID,
             template_content_sha256(self.template), PURPOSE),
        )
        self.statements = []
        self.db.set_trace_callback(self.statements.append)

    def _authorize(self, **request):
        assignment = StaffAssignmentView(
            TENANT, UPLOADER, PROGRAM, COHORT, "import", NOW - timedelta(days=1), None, None,
        )
        return authorize(
            **request, as_of=NOW, features=FeatureFlags(False, False, False),
            assignments=SimpleNamespace(assignments=lambda **_: (assignment,)),
            assignment_duty="import", grant=None, resolve_audit_reference=None,
            fresh_step_up=True, authority_current=None, artifact_parties=None,
            eligible_reviewers=None, record_event=[].append,
        )

    def _upload(self, body, *, review_ref=None, resolve_review=None):
        return upload_file(
            principal=self.principal, batch=self.batch, template=self.template,
            purpose=PURPOSE, media_type="text/csv", read_upload=lambda limit: body[:limit],
            redaction_review_ref=review_ref,
            resolve_review=resolve_review or self.storage.resolve_review,
            authorize_upload=self._authorize, writes=self.storage, as_of=NOW,
        )

    def _seed_review(self, body):
        self.template["fields"]["feedback_text"] = {
            "classification": "required", "type": "text_redacted",
        }
        self.db.execute(
            "UPDATE import_batch SET requires_review = 1, template_sha256 = ?",
            (template_content_sha256(self.template),),
        )
        self.db.execute(
            """INSERT INTO redaction_review VALUES (
                   ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, 'VERIFIED', 1, ?, ?, NULL
               )""",
            (
                TENANT, REVIEW_ID, PROGRAM, COHORT, UPLOADER, TEMPLATE_ID, PURPOSE,
                "synthetic-l2-custodian", sha256(body).hexdigest(),
                (NOW - timedelta(minutes=5)).isoformat(),
                (NOW + timedelta(hours=1)).isoformat(),
            ),
        )

    def _assert_no_staging(self):
        self.assertEqual(
            self.db.execute("SELECT state, source_sha256 FROM import_batch").fetchall(),
            [("awaiting_upload", None)],
        )
        self.assertEqual(self.db.execute("SELECT * FROM source_record").fetchall(), [])
        self.assertFalse(any(sql.lstrip().upper().startswith(_DML) for sql in self.statements))
        self.assertFalse(self.db.in_transaction)
        self.assertFalse(self.db_path.with_suffix(".sqlite-journal").exists())

    def test_rejected_uploads_leave_the_database_byte_identical(self):
        denial_before = self.denial_path.read_bytes()
        review_body = f"pseudo_id,raw_score,feedback_text\n{PSEUDO_ID},{SCORE},{FEEDBACK}\n".encode()
        for body, code, review_ref in (
            (score_csv(UNKNOWN_HEADER), "IMP-REJ-UNDECLARED-FIELD", None),
            (score_csv("display_name"), "IMP-REJ-PROHIBITED-FIELD", None),
            (review_body.replace(b"marker", b"changed"), REDACTION_REASON, REVIEW_ID),
        ):
            with self.subTest(code=code):
                if review_ref:
                    self._seed_review(review_body)
                before = self.db_path.read_bytes()
                self.statements.clear()
                response = self._upload(body, review_ref=review_ref)
                self.assertEqual(response["status"], 422)
                self.assertEqual(response["rejection"]["reasons"][0]["code"], code)
                self.assertEqual(response["rejection"]["source_sha256"], sha256(body).hexdigest())
                self._assert_no_staging()
                self.assertEqual(verify_chain(self.db, TENANT, "success").seq, 0)
                self.assertEqual(self.denial_path.read_bytes(), denial_before)
                self.assertEqual(self.audit_gaps, [])
                self.assertFalse(any(sql.upper() == "BEGIN IMMEDIATE" for sql in self.statements))
                self.assertEqual(self.db_path.read_bytes(), before)

    def test_csv_valid_for_a_different_template_cannot_stage(self):
        alternate_template_id = "synthetic-l2-template-v2"
        self.template["id"] = alternate_template_id
        self.template["fields"][UNKNOWN_HEADER] = {
            "classification": "optional", "type": "code",
        }
        body = score_csv(UNKNOWN_HEADER)
        before = self.db_path.read_bytes()

        response = self._upload(body)

        self.assertEqual(response["status"], 422)
        self.assertEqual(response["code"], "import_rejected")
        self.assertEqual(response["rejection"], {
            "source_sha256": sha256(body).hexdigest(),
            "reasons": [{
                "code": "IMP-REJ-TEMPLATE-MISMATCH", "column_position": None,
                "permitted_header": None,
            }],
            "persisted": {"staged_records": 0, "quarantined": 0, "committed": 0},
        })
        for marker in (TEMPLATE_ID, alternate_template_id, PSEUDO_ID, UNKNOWN_HEADER):
            self.assertNotIn(marker, repr(response))
        begin = self.statements.index("BEGIN IMMEDIATE")
        rollback = self.statements.index("ROLLBACK", begin)
        self.assertTrue(any(
            "SELECT template_version_id" in sql for sql in self.statements[begin:rollback]
        ))
        self._assert_no_staging()
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_changed_template_content_with_same_id_cannot_stage(self):
        self.template["fields"][UNKNOWN_HEADER] = {"classification": "optional", "type": "code"}
        before = self.db_path.read_bytes()
        response = self._upload(score_csv(UNKNOWN_HEADER))
        self.assertEqual(response["status"], 422)
        self.assertEqual(
            response["rejection"]["reasons"][0]["code"], "IMP-REJ-TEMPLATE-MISMATCH",
        )
        self._assert_no_staging()
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_staging_reconciles_internal_and_trailing_blank_rows(self):
        body = f"pseudo_id,raw_score\n{PSEUDO_ID},{SCORE}\n\nSYN-L2-914,0\n\n".encode()
        self.assertEqual(self._upload(body)["status"], 201)
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(
                reader.execute("SELECT rows_read, trailing_blanks FROM import_batch").fetchone(),
                (4, 1),
            )
            rows = reader.execute("SELECT row_number, cells FROM source_record ORDER BY row_number")
            self.assertEqual([(number, json.loads(cells)) for number, cells in rows], [
                (1, {"pseudo_id": PSEUDO_ID, "raw_score": SCORE}),
                (2, {"pseudo_id": "", "raw_score": ""}),
                (3, {"pseudo_id": "SYN-L2-914", "raw_score": "0"}),
            ])

    def test_partial_insert_rolls_back_when_an_effect_is_suppressed(self):
        self.db.executescript("""
            CREATE TRIGGER synthetic_skip_second_row BEFORE INSERT ON source_record
            WHEN NEW.row_number = 2 BEGIN SELECT RAISE(IGNORE); END;
        """)
        before = self.db_path.read_bytes()
        response = self._upload(score_csv() + b"SYN-L2-914,0\n")
        self.assertEqual(response, {"status": 503, "code": "staging_unavailable"})
        self.assertIn("ROLLBACK", self.statements)
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(reader.execute("SELECT * FROM source_record").fetchall(), [])
            self.assertEqual(reader.execute(
                "SELECT state, source_sha256, rows_read, trailing_blanks FROM import_batch",
            ).fetchall(), [("awaiting_upload", None, None, None)])
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_revocation_after_gate_checks_prevents_staging_inside_transaction(self):
        body = f"pseudo_id,raw_score,feedback_text\n{PSEUDO_ID},{SCORE},{FEEDBACK}\n".encode()
        self._seed_review(body)
        self.statements.clear()
        gate_reads = 0
        revoked_image = None

        def resolve_then_revoke(reference):
            nonlocal gate_reads, revoked_image
            evidence = self.storage.resolve_review(reference)
            gate_reads += 1
            if gate_reads == 2:
                # Return the gate's previous snapshot after another connection
                # commits the revocation, just before entering the staging port.
                with closing(sqlite3.connect(self.db_path, isolation_level=None)) as revoker:
                    changed = revoker.execute(
                        """UPDATE redaction_review SET revoked_at = ?, state = 'REVOKED'
                           WHERE tenant_id = ? AND review_id = ? AND revoked_at IS NULL""",
                        (NOW.isoformat(), TENANT, reference),
                    )
                    self.assertEqual(changed.rowcount, 1)
                revoked_image = self.db_path.read_bytes()
            return evidence

        response = self._upload(body, review_ref=REVIEW_ID, resolve_review=resolve_then_revoke)

        self.assertEqual(gate_reads, 2)
        self.assertEqual(response["status"], 422)
        self.assertEqual(response["rejection"]["reasons"][0]["code"], REDACTION_REASON)
        begin = self.statements.index("BEGIN IMMEDIATE")
        rollback = self.statements.index("ROLLBACK", begin)
        self.assertTrue(any(
            "FROM redaction_review" in sql for sql in self.statements[begin:rollback]
        ))
        self.assertNotIn(FEEDBACK, repr(response))
        self._assert_no_staging()
        self.assertEqual(self.db_path.read_bytes(), revoked_image)
        self._staging_audit_event(self.denial_path, "denial", reason_code="authorization_denied")

    def test_valid_review_allows_only_vetted_rows_and_digest_to_be_committed(self):
        body = f"pseudo_id,raw_score,feedback_text\n{PSEUDO_ID},{SCORE},{FEEDBACK}\n".encode()
        self._seed_review(body)
        self.statements.clear()
        response = self._upload(body, review_ref=REVIEW_ID)

        self.assertEqual(response["status"], 201)
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(
                reader.execute("SELECT state, source_sha256 FROM import_batch").fetchall(),
                [("staged", sha256(body).hexdigest())],
            )
            (row,) = reader.execute("SELECT cells FROM source_record").fetchone()
            self.assertEqual(json.loads(row), {
                "pseudo_id": PSEUDO_ID, "raw_score": SCORE, "feedback_text": FEEDBACK,
            })
            self.assertNotIn(body, self.db_path.read_bytes())
        begin = self.statements.index("BEGIN IMMEDIATE")
        commit = self.statements.index("COMMIT", begin)
        self.assertTrue(any(
            "FROM redaction_review" in sql for sql in self.statements[begin:commit]
        ))

    def _staging_audit_event(self, path, stream, *, reason_code=None):
        with closing(sqlite3.connect(path)) as reader:
            self.assertEqual(verify_chain(reader, TENANT, stream).seq, 1)
            (tenant, attempt, content), = reader.execute(
                "SELECT tenant_id, physical_attempt_id, content FROM audit_event",
            ).fetchall()
        event = json.loads(content)
        expected = {
            "actor_id": UPLOADER,
            "logical_key": BATCH_ID,
            "physical_attempt_id": attempt,
            "outcome": "succeeded" if stream == "success" else "denied",
        }
        if reason_code is not None:
            expected["reason_code"] = reason_code
        self.assertEqual(tenant, TENANT)
        self.assertTrue("occurred_at" in event, "Audit timestamp is missing")
        del event["occurred_at"]
        self.assertTrue(event == expected, "Audit content must contain only minimal references")
        return attempt, content

    def test_staging_and_m12_success_share_one_transaction(self):
        body = score_csv()

        response = self._upload(body)

        self.assertEqual(response["status"], 201)
        _, content = self._staging_audit_event(self.db_path, "success")
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(reader.execute(
                "SELECT state, source_sha256 FROM import_batch",
            ).fetchone(), ("staged", sha256(body).hexdigest()))
            (cells,) = reader.execute("SELECT cells FROM source_record").fetchone()
            self.assertEqual(json.loads(cells), {"pseudo_id": PSEUDO_ID, "raw_score": SCORE})
        controls = [statement for statement in self.statements
                    if statement in {"BEGIN IMMEDIATE", "COMMIT", "ROLLBACK"}]
        self.assertEqual(controls, ["BEGIN IMMEDIATE", "COMMIT"])
        begin = self.statements.index("BEGIN IMMEDIATE")
        commit = self.statements.index("COMMIT")
        within = self.statements[begin + 1:commit]
        for statement in ("UPDATE import_batch", "INSERT INTO source_record", "INSERT INTO audit_event"):
            self.assertTrue(any(statement in sql for sql in within), statement)
        for marker in (body.decode(), PSEUDO_ID, SCORE, "synthetic-session"):
            self.assertFalse(marker in content, "Success audit exposed synthetic request data")

    def test_staging_rollback_denial_survives_a_successful_retry(self):
        body = score_csv() + b"SYN-L2-914,0\n"
        self.db.executescript("""
            CREATE TRIGGER synthetic_fail_second_row BEFORE INSERT ON source_record
            WHEN NEW.row_number = 2 BEGIN
                SELECT RAISE(ABORT, 'synthetic-l2-private-storage-error');
            END;
        """)

        failed = self._upload(body)

        self.assertEqual(failed, {"status": 503, "code": "staging_unavailable"})
        self.assertIn("ROLLBACK", self.statements)
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(verify_chain(reader, TENANT, "success").seq, 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM source_record").fetchone(), (0,))
            self.assertEqual(reader.execute(
                "SELECT state, source_sha256 FROM import_batch",
            ).fetchone(), ("awaiting_upload", None))
        denial = self._staging_audit_event(self.denial_path, "denial", reason_code="operation_unavailable")
        for marker in (body.decode(), PSEUDO_ID, SCORE, "SYN-L2-914", "synthetic-session",
                       "synthetic-l2-private-storage-error"):
            self.assertFalse(marker in denial[1], "Denial audit exposed synthetic request data")
        self.db.execute("DROP TRIGGER synthetic_fail_second_row")

        retried = self._upload(body)

        self.assertEqual(retried["status"], 201)
        success_id, _ = self._staging_audit_event(self.db_path, "success")
        self.assertNotEqual(success_id, denial[0])
        self.assertTrue(
            self._staging_audit_event(self.denial_path, "denial", reason_code="operation_unavailable")
            == denial,
            "Retry changed the first attempt's committed denial",
        )

    def test_failed_m12_success_append_rolls_back_staging_and_partial_audit(self):
        self.db.executescript("""
            CREATE TRIGGER synthetic_fail_success_audit AFTER INSERT ON audit_event BEGIN
                SELECT RAISE(FAIL, 'synthetic-l2-private-audit-error');
            END;
        """)

        response = self._upload(score_csv())

        self.assertEqual(response, {"status": 503, "code": "staging_unavailable"})
        self.assertIn("ROLLBACK", self.statements)
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(reader.execute(
                "SELECT state, source_sha256, rows_read, trailing_blanks FROM import_batch",
            ).fetchone(), ("awaiting_upload", None, None, None))
            self.assertEqual(reader.execute("SELECT count(*) FROM source_record").fetchone(), (0,))
            self.assertEqual(verify_chain(reader, TENANT, "success").seq, 0)
        _, content = self._staging_audit_event(self.denial_path, "denial", reason_code="audit_unavailable")
        self.assertFalse("synthetic-l2-private-audit-error" in content, "Audit exposed sink details")
