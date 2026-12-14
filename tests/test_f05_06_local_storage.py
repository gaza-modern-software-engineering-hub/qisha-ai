"""F05-06 SQLite checks using generated L2 data.

Local evidence for AC-234/264/310 and TP-130 on pre-persistence rejection,
TP-131 on row reconciliation, and the staging rollback part of AC-275/TP-133.
S1-BL-029 adds staging audit checks for ADR-012, TP-029, AC-235 and AC-258.
"""

import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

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
        self.current_authority = True
        self.storage = LocalImportStorage(
            self.db, batch=self.batch, template_version_id=TEMPLATE_ID,
            purpose=PURPOSE, clock=lambda: NOW,
            authorize_current=lambda **scope: self._current_authorized(**scope),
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
            assignments=SimpleNamespace(assignments=lambda **_: (assignment,) if self.current_authority else ()),
            assignment_duty="import", grant=None, resolve_audit_reference=None,
            fresh_step_up=True, authority_current=None, artifact_parties=None,
            eligible_reviewers=None, record_event=[].append,
        )

    def _current_authorized(self, **scope):
        self.assertEqual(scope, {"batch_id": BATCH_ID, **self.storage.binding})
        return self._authorize(principal=self.principal, resource=self.batch,
                               action="C", purpose=PURPOSE).decision == "permit"

    def _upload(self, body, *, review_ref=None, resolve_review=None, read_upload=None, storage=None):
        storage = self.storage if storage is None else storage
        return upload_file(
            principal=self.principal, batch=self.batch, template=self.template,
            purpose=PURPOSE, media_type="text/csv", read_upload=read_upload or (lambda limit: body[:limit]),
            redaction_review_ref=review_ref,
            resolve_review=resolve_review or storage.resolve_review,
            authorize_upload=self._authorize, writes=storage, as_of=NOW,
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

    def _assert_no_committed_effects(self):
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(reader.execute("SELECT * FROM source_record").fetchall(), [])
            self.assertEqual(reader.execute(
                "SELECT state, source_sha256, rows_read, trailing_blanks FROM import_batch",
            ).fetchall(), [("awaiting_upload", None, None, None)])
            self.assertEqual(reader.execute("SELECT * FROM audit_event").fetchall(), [])
        self.assertFalse(self.db.in_transaction)

    def _stage_args(self):
        return {
            "batch_id": BATCH_ID, "template_version_id": TEMPLATE_ID,
            "template_sha256": template_content_sha256(self.template),
            "source_sha256": sha256(score_csv()).hexdigest(),
            "rows": [{"pseudo_id": PSEUDO_ID, "raw_score": SCORE}],
            "rows_read": 1, "trailing_blanks": 0,
        }

    def test_false_success_and_incomplete_or_mismatched_outcomes_are_rejected(self):
        def fabricated(**kwargs):
            return {key: kwargs[key] for key in (
                "tenant_id", "actor_id", "logical_key", "physical_attempt_id",
            )} | {"outcome": "succeeded"}

        for edits in ({"tenant_id": "other"}, {"actor_id": "other"}, {"logical_key": "other"},
                      {"physical_attempt_id": "old-attempt"}, {"reason_code": "authorization_denied"},
                      {"outcome": "denied"}, {}):
            with self.subTest(edits=edits):
                self.storage.run_audit_attempt = lambda **kwargs: fabricated(**kwargs) | edits
                self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        for malformed in (None, {}, {"outcome": "succeeded"}, {"outcome": "denied"}, ["succeeded"]):
            self.storage.run_audit_attempt = lambda **kwargs: malformed
            self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self._assert_no_committed_effects()

    def test_staging_rolled_back_before_runner_report_cannot_be_success(self):
        runner = self.storage.run_audit_attempt
        seen = []

        def rollback_then_lie(**kwargs):
            mutate = kwargs["mutate"]

            def rollback(sql):
                mutate(sql)
                seen.append(kwargs["physical_attempt_id"])
                raise RuntimeError("rollback after successful mutation callbacks")

            evidence = runner(**(kwargs | {"mutate": rollback}))
            evidence.pop("reason_code")
            return evidence | {"outcome": "succeeded"}

        self.storage.run_audit_attempt = rollback_then_lie
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self._assert_no_committed_effects()
        denial, _ = self._staging_audit_event(self.denial_path, "denial", reason_code="operation_unavailable")
        self.assertEqual(seen, [denial])

    def test_live_assignment_withdrawal_after_read_is_denied_under_begin_immediate(self):
        checks = []

        def current(**scope):
            checks.append(self.db.in_transaction)
            return self._current_authorized(**scope)

        def withdraw(limit):
            self.current_authority = False
            return score_csv()[:limit]

        self.storage.authorize_current = current
        self.assertEqual(self._upload(score_csv(), read_upload=withdraw), {"status": 409, "code": "conflict"})
        self.assertEqual(checks, [True])
        self._assert_no_committed_effects()
        self._staging_audit_event(self.denial_path, "denial", reason_code="authorization_denied")

    def test_malformed_transaction_authority_is_unavailable(self):
        self.storage.authorize_current = lambda **scope: {"decision": "permit"}
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self._assert_no_committed_effects()
        self._staging_audit_event(self.denial_path, "denial", reason_code="authorization_unavailable")

    def test_staging_prepares_detached_rows_before_the_runner(self):
        args = self._stage_args()
        runner = self.storage.run_audit_attempt

        def change_payload(**kwargs):
            args["rows"][0]["risk.score"] = "1"
            args["rows"][0]["raw_score"] = "9"
            return runner(**kwargs)

        self.storage.run_audit_attempt = change_payload
        self.assertTrue(self.storage.staging(**args))
        with closing(sqlite3.connect(self.db_path)) as reader:
            (content,) = reader.execute("SELECT cells FROM source_record").fetchone()
            self.assertEqual(json.loads(content), {"pseudo_id": PSEUDO_ID, "raw_score": SCORE})

    def test_direct_staging_rejects_untrusted_and_malformed_evidence_before_runner(self):
        self.storage.run_audit_attempt = Mock(side_effect=AssertionError("audit runner called"))
        for invalid in (
            {"source_sha256": "not-a-digest"}, {"template_sha256": None}, {"rows_read": True},
            {"rows": [{"risk.score": "1"}]}, {"rows": [{"tenant_id": "other"}]},
            {"rows": [{"privacy_level": "L3"}]}, {"rows": [{"a": "1", "A": "2"}]},
            {"rows": [{"value": 1}]}, {"rows": [{"value": "\ud800"}]},
            {"rows": [{}]}, {"expected_review": {"id": REVIEW_ID}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.storage.staging(**(self._stage_args() | invalid))
        self.storage.run_audit_attempt.assert_not_called()
        self._assert_no_committed_effects()

    def test_foreign_batch_identity_cannot_change_local_batch(self):
        self.assertIs(self.storage.staging(**(self._stage_args() | {"batch_id": "other-batch"})), False)
        self._assert_no_committed_effects()
        self._staging_audit_event(self.denial_path, "denial", reason_code="authorization_denied")

    def test_predictive_header_rejection_leaves_both_sqlite_stores_unchanged(self):
        self.template["fields"]["risk.score"] = {"classification": "optional", "type": "decimal"}
        self.db.execute("UPDATE import_batch SET template_sha256 = ?", (template_content_sha256(self.template),))
        before = self.db_path.read_bytes(), self.denial_path.read_bytes()
        response = self._upload(f"pseudo_id,raw_score,risk.score\n{PSEUDO_ID},{SCORE},0.9821\n".encode())
        self.assertEqual(response["rejection"]["reasons"][0]["code"], "IMP-REJ-PROHIBITED-FIELD")
        self.assertEqual((self.db_path.read_bytes(), self.denial_path.read_bytes()), before)
        self.assertNotIn(PSEUDO_ID, repr(response))
        self.assertNotIn("0.9821", repr(response))
        self.assertEqual(self.audit_gaps, [])

    def test_review_expiry_between_validation_and_staging_is_denied(self):
        body = f"pseudo_id,raw_score,feedback_text\n{PSEUDO_ID},{SCORE},{FEEDBACK}\n".encode()
        self._seed_review(body)
        self.storage.clock = lambda: NOW + timedelta(hours=2)
        self.assertEqual(self._upload(body, review_ref=REVIEW_ID)["status"], 422)
        self._assert_no_committed_effects()
        _, content = self._staging_audit_event(self.denial_path, "denial", reason_code="authorization_denied")
        self.assertNotIn(FEEDBACK, content)

    def test_actual_sqlite_effect_errors_and_automatic_rollback_survive_retry(self):
        trigger = "CREATE TRIGGER fail_effect BEFORE {event} ON {table} BEGIN SELECT RAISE({mode}, 'private SQLite failure'); END;"
        for event, table, mode in (("UPDATE", "import_batch", "ABORT"), ("INSERT", "source_record", "ABORT"),
                                   ("INSERT", "source_record", "ROLLBACK")):
            with self.subTest(table=table, mode=mode):
                self.db.execute(trigger.format(event=event, table=table, mode=mode))
                try:
                    self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
                    self._assert_no_committed_effects()
                finally:
                    self.db.execute("DROP TRIGGER fail_effect")
        self.assertEqual(self._upload(score_csv())["status"], 201)
        success, _ = self._staging_audit_event(self.db_path, "success")
        with closing(sqlite3.connect(self.denial_path)) as reader:
            self.assertEqual(verify_chain(reader, TENANT, "denial").seq, 3)
            events = reader.execute("SELECT physical_attempt_id, content FROM audit_event ORDER BY seq").fetchall()
            self.assertEqual(len({success, *(key for key, _ in events)}), 4)
            self.assertTrue(all("private SQLite failure" not in content for _, content in events))

    def test_deferred_constraint_failure_rolls_back_success_audit_and_staging(self):
        self.db.executescript("""
            CREATE TABLE parent(id INTEGER PRIMARY KEY);
            CREATE TABLE child(id INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER deferred_failure AFTER INSERT ON source_record BEGIN
                INSERT INTO child VALUES (99);
            END;
        """)
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self.assertIn("COMMIT", self.statements)
        self.assertIn("ROLLBACK", self.statements)
        self._assert_no_committed_effects()
        self._staging_audit_event(self.denial_path, "denial", reason_code="audit_unavailable")

    def test_denial_sink_failures_gap_and_prevent_staging(self):
        runner = self.storage.run_audit_attempt
        missing = self.denial_path.with_name("absent.sqlite")
        for change in ({"denial_path": missing}, {"denial_anchor": None},
                       {"denial_anchor": runner.keywords["success_anchor"]}):
            with self.subTest(change=change):
                self.storage.run_audit_attempt = partial(runner, **change)
                self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
                self._assert_no_committed_effects()
        self.assertFalse(missing.exists())
        self.assertEqual(len(self.audit_gaps), 3)
        self.assertEqual(len({gap["physical_attempt_id"] for gap in self.audit_gaps}), 3)
        for gap in self.audit_gaps:
            self.assertEqual(gap["code"], "audit_gap")
            self.assertEqual(set(gap), {"tenant_id", "actor_id", "logical_key", "physical_attempt_id", "outcome", "code"})
        self.storage.run_audit_attempt = partial(runner, denial_path=self.db_path)
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self._assert_no_committed_effects()
        self.assertEqual(len(self.audit_gaps), 3)

    def test_actual_denial_append_and_gap_reporter_failures_do_not_publish(self):
        runner = self.storage.run_audit_attempt
        with closing(sqlite3.connect(self.denial_path)) as writer:
            writer.execute("""CREATE TRIGGER fail_denial AFTER INSERT ON audit_event BEGIN
                              SELECT RAISE(FAIL, 'private denial error'); END""")
        self.storage.authorize_current = lambda **scope: False
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self.assertEqual(len(self.audit_gaps), 1)
        failing = Mock(side_effect=RuntimeError("private reporting error"))
        self.storage.run_audit_attempt = partial(runner, report_gap=failing)
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        failing.assert_called_once()
        self.assertEqual(failing.call_args.args[0]["code"], "audit_gap")
        self._assert_no_committed_effects()
        with closing(sqlite3.connect(self.denial_path)) as reader:
            self.assertEqual(verify_chain(reader, TENANT, "denial").seq, 0)

    def test_concurrent_requests_can_commit_only_one_stage_and_keep_the_success_event(self):
        barrier = Barrier(2, timeout=10)

        def stage():
            with closing(sqlite3.connect(self.db_path, isolation_level=None, timeout=10)) as writer:
                writer.execute("PRAGMA foreign_keys = ON")
                storage = LocalImportStorage(
                    writer, batch=self.batch, template_version_id=TEMPLATE_ID, purpose=PURPOSE,
                    clock=lambda: NOW, run_audit_attempt=self.storage.run_audit_attempt,
                    authorize_current=self._current_authorized,
                )
                barrier.wait()
                return self._upload(score_csv(), storage=storage)["status"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(stage) for _ in range(2)]
            self.assertCountEqual([future.result(timeout=25) for future in futures], [201, 409])
        success = self._staging_audit_event(self.db_path, "success")
        denial = self._staging_audit_event(self.denial_path, "denial", reason_code="authorization_denied")
        self.assertNotEqual(success[0], denial[0])
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM source_record").fetchone(), (1,))
            self.assertEqual(reader.execute("SELECT state FROM import_batch").fetchone(), ("staged",))
        self.assertEqual(self._upload(score_csv())["status"], 409)
        self.assertEqual(self._staging_audit_event(self.db_path, "success"), success)

    def test_row_factory_is_supported_by_committed_evidence_check(self):
        self.db.row_factory = sqlite3.Row
        self.assertEqual(self._upload(score_csv())["status"], 201)
        self._staging_audit_event(self.db_path, "success")

    def test_reconciliation_rolls_back_if_already_present_rows_conflict_with_batch_state(self):
        self.db.execute("INSERT INTO source_record VALUES (?, ?, 2, '{}')", (TENANT, BATCH_ID))
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        with closing(sqlite3.connect(self.db_path)) as reader:
            self.assertEqual(reader.execute("SELECT state FROM import_batch").fetchone(), ("awaiting_upload",))
            self.assertEqual(reader.execute("SELECT row_number, cells FROM source_record").fetchall(), [(2, "{}")])
            self.assertEqual(verify_chain(reader, TENANT, "success").seq, 0)
        self._staging_audit_event(self.denial_path, "denial", reason_code="operation_unavailable")

    def test_locked_independent_denial_sink_reports_gap_without_success(self):
        with closing(sqlite3.connect(self.denial_path, isolation_level=None)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
            finally:
                blocker.execute("ROLLBACK")
        self._assert_no_committed_effects()
        self.assertEqual([gap["code"] for gap in self.audit_gaps], ["audit_gap"])

    def test_corrupted_anchored_denial_chain_blocks_staging_and_reports_gap(self):
        runner = self.storage.run_audit_attempt
        self.storage.authorize_current = lambda **scope: False
        self.assertEqual(self._upload(score_csv())["status"], 409)
        with closing(sqlite3.connect(self.denial_path, isolation_level=None)) as writer:
            anchor = verify_chain(writer, TENANT, "denial")
            writer.executescript("DROP TRIGGER audit_no_update; UPDATE audit_event SET content = '{}';")
        self.storage.authorize_current = self._current_authorized
        self.storage.run_audit_attempt = partial(runner, denial_anchor=anchor)
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self._assert_no_committed_effects()
        self.assertEqual([gap["code"] for gap in self.audit_gaps], ["audit_gap"])

    def test_truncated_anchored_success_chain_blocks_staging(self):
        runner = self.storage.run_audit_attempt
        previous = runner(connection=self.db, tenant_id=TENANT, actor_id=UPLOADER,
                          logical_key="synthetic-prior-attempt", authorize=lambda: True, mutate=lambda sql: None)
        self.assertEqual(previous["outcome"], "succeeded")
        anchor = verify_chain(self.db, TENANT, "success")
        self.db.executescript("DROP TRIGGER audit_no_delete; DELETE FROM audit_event;")
        self.storage.run_audit_attempt = partial(runner, success_anchor=anchor)
        self.assertEqual(self._upload(score_csv()), {"status": 503, "code": "staging_unavailable"})
        self._assert_no_committed_effects()
        self._staging_audit_event(self.denial_path, "denial", reason_code="audit_unavailable")
