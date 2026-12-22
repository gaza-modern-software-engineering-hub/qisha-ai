"""F05-06 upload gate checks with generated L2 fixtures only.

Exercises the proposed M05 upload entry point with the real M02 policy and
instrumented write ports. It needs no database, queue, cache or file service.
Local evidence for parts of W03 AC-105/208/228/229/234/254/257/264/307/310
and W04 API-I-02, TP-130 and TP-131. These checks cover the gate in isolation.
"""

import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import Action, FeatureFlags, Principal, Resource, authorize
from qisha.modules.m02.ports import StaffAssignmentView


NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
TENANT = "synthetic-l2-tenant"
PROGRAM = "synthetic-l2-program"
COHORT = "synthetic-l2-cohort"
UPLOADER = "synthetic-l2-uploader"
BATCH_ID = "synthetic-l2-batch"
TEMPLATE_ID = "synthetic-l2-template-v1"
PURPOSE = "synthetic-l2-import-verification"
REVIEW_ID = "a02a79a5-e68e-4c12-b825-3f4c741b5149"
PSEUDO_ID = "SYN-L2-913"
SCORE = "07.50"
FEEDBACK = "Synthetic L2 training feedback marker"
UNKNOWN_HEADER = "synthetic_private_note"
REDACTION_REASON = "IMP-REJ-REDACTION-EVIDENCE"
WRITE_PORTS = ("database", "staging", "audit", "log", "cache", "queue")
# Fixture-specific bounds for local coverage. OQ-09 operating values remain open.
FIXTURE_LIMITS = {"max_bytes": 1024, "max_rows": 10, "max_columns": 6, "max_cell_chars": 128}


def score_csv(extra_header=None):
    header, row = "pseudo_id,raw_score", f"{PSEUDO_ID},{SCORE}"
    if extra_header is not None:
        header += f",{extra_header}"
        row += ",SYNTHETIC-L2-WITHHOLD"
    return f"{header}\n{row}\n".encode("utf-8")


class ImportGateTests(unittest.TestCase):
    def setUp(self):
        try:
            module = import_module("qisha.modules.m05.import_gate")
        except ModuleNotFoundError as error:
            if error.name != "qisha.modules.m05.import_gate":
                raise
            self.fail("Red: M05 upload entry point import_gate.upload_file is missing")
        self.upload_file = module.upload_file
        self.template_content_sha256 = module.template_content_sha256
        self.principal = Principal(TENANT, UPLOADER, Role.ME_OFFICER, "synthetic-session", 1)
        self.batch = Resource(
            TENANT, "R10", BATCH_ID, PROGRAM, COHORT, UPLOADER,
            "awaiting_upload", "L2", created_by=UPLOADER,
        )
        self.assignments = Mock(spec_set=["assignments"])
        self.assignments.assignments.return_value = (
            StaffAssignmentView(
                TENANT, UPLOADER, PROGRAM, COHORT, "import",
                NOW - timedelta(days=1), None, None,
            ),
        )
        self.policy_events = []
        self.authorize_upload = Mock(wraps=partial(
            authorize, as_of=NOW, features=FeatureFlags(False, False, False),
            assignments=self.assignments, assignment_duty="import", grant=None,
            resolve_audit_reference=None, fresh_step_up=True,
            authority_current=None, artifact_parties=None, eligible_reviewers=None,
            record_event=self.policy_events.append,
        ))
        self.template = {
            **FIXTURE_LIMITS,
            "id": TEMPLATE_ID,
            "status": "approved",
            "format": "csv",
            "decimal_sep": ".",
            "fields": {
                "pseudo_id": {"classification": "required", "type": "pseudo_id"},
                "raw_score": {"classification": "required", "type": "decimal"},
            },
        }
        self.resolve_review = Mock(return_value=None)
        self.writes = Mock(spec_set=WRITE_PORTS)
        self.writes.staging.return_value = True

    def upload(self, body, *, review_ref=None, session_codes=None):
        def read_upload(max_bytes):
            self.authorize_upload.assert_called()
            self.assert_no_writes()
            return body[:max_bytes]

        self.read_upload = Mock(side_effect=read_upload)
        return self.upload_file(
            principal=self.principal, batch=self.batch, template=self.template,
            purpose=PURPOSE, media_type="text/csv", read_upload=self.read_upload,
            redaction_review_ref=review_ref, resolve_review=self.resolve_review,
            authorize_upload=self.authorize_upload, writes=self.writes, as_of=NOW,
            session_codes=session_codes,
        )

    def assert_no_writes(self):
        # Mock calls survive rollbacks and deletes and capture transient writes.
        self.assertEqual(self.writes.mock_calls, [])

    def assert_rejected(self, response, body, *, code, column_position):
        self.assert_no_writes()
        self.assertEqual(response["status"], 422)
        self.assertEqual(response["code"], "import_rejected")
        self.assertEqual(response["type"], "urn:qisha:problem:import_rejected")
        self.assertLessEqual(set(response), {
            "status", "code", "type", "title", "request_id", "rejection",
        })
        self.assertEqual(response["rejection"], {
            "source_sha256": sha256(body).hexdigest() if body is not None else None,
            "reasons": [{
                "code": code, "column_position": column_position,
                "permitted_header": None,
            }],
            "persisted": {"staged_records": 0, "quarantined": 0, "committed": 0},
        })
        serialized = repr(response)
        for marker in (
            PSEUDO_ID, SCORE, FEEDBACK, UNKNOWN_HEADER, "display_name",
            "Display-Name", "SYNTHETIC-L2-WITHHOLD", REVIEW_ID,
        ):
            self.assertNotIn(marker, serialized)

    def test_matching_file_reaches_staging_with_only_permitted_values(self):
        body = score_csv()
        response = self.upload(body)

        self.assertEqual(response["status"], 201)
        self.assertEqual(response["state"], "staged")
        self.assertEqual(response["source_sha256"], sha256(body).hexdigest())
        self.assertNotIn(PSEUDO_ID, repr(response))
        self.assertNotIn(SCORE, repr(response))
        self.authorize_upload.assert_called_with(
            principal=self.principal, resource=self.batch, action=Action.CREATE,
            purpose=PURPOSE,
        )
        self.resolve_review.assert_not_called()
        self.writes.staging.assert_called_once_with(
            batch_id=BATCH_ID, template_version_id=TEMPLATE_ID,
            template_sha256=self.template_content_sha256(self.template),
            source_sha256=sha256(body).hexdigest(),
            rows_read=1, trailing_blanks=0,
            rows=({"pseudo_id": PSEUDO_ID, "raw_score": SCORE},),
            header_order=["pseudo_id", "raw_score"],
        )
        self.assertNotIn(repr(body), repr(self.writes.mock_calls))

    def test_undeclared_header_rejects_whole_file_without_any_write(self):
        body = score_csv(UNKNOWN_HEADER)
        self.assert_rejected(
            self.upload(body), body,
            code="IMP-REJ-UNDECLARED-FIELD", column_position=3,
        )

    def test_prohibited_header_and_alias_win_over_erroneous_allowlist(self):
        for header in ("display_name", "Display-Name", "trainer_name", "اسم_المعلم_الكامل"):
            with self.subTest(header=header):
                self.template["fields"] = {
                    "pseudo_id": {"classification": "required", "type": "pseudo_id"},
                    "raw_score": {"classification": "required", "type": "decimal"},
                    header: {"classification": "optional", "type": "code"},
                }
                body = score_csv(header)
                self.assert_rejected(
                    self.upload(body), body,
                    code="IMP-REJ-PROHIBITED-FIELD", column_position=3,
                )

    def test_nonmatching_redaction_evidence_rejects_without_any_write(self):
        self.template["fields"]["feedback_text"] = {
            "classification": "required", "type": "text_redacted",
        }
        body = (
            f"pseudo_id,raw_score,feedback_text\n{PSEUDO_ID},{SCORE},{FEEDBACK}\n"
        ).encode("utf-8")
        valid_review = {
            "id": REVIEW_ID, "state": "VERIFIED",
            "content_sha256": sha256(body).hexdigest(),
            "tenant_id": TENANT, "program_id": PROGRAM, "cohort_id": COHORT,
            "group_id": None, "purpose": PURPOSE, "template_version_id": TEMPLATE_ID,
            "submitter_id": UPLOADER, "custodian_id": "synthetic-l2-custodian",
            "authority_current": True, "reviewed_at": NOW - timedelta(hours=1),
            "expires_at": NOW + timedelta(hours=1), "revoked_at": None,
        }
        for field, mismatch in (
            ("content_sha256", sha256(b"other synthetic L2 payload").hexdigest()),
            ("tenant_id", "synthetic-l2-foreign-tenant"),
            ("cohort_id", "synthetic-l2-other-cohort"),
            ("purpose", "synthetic-l2-other-purpose"),
            ("template_version_id", "synthetic-l2-template-v2"),
            ("custodian_id", UPLOADER),
            ("authority_current", False),
            ("expires_at", NOW),
            ("revoked_at", NOW),
        ):
            with self.subTest(evidence_field=field):
                self.resolve_review.reset_mock()
                self.resolve_review.return_value = {**valid_review, field: mismatch}
                self.assert_rejected(
                    self.upload(body, review_ref=REVIEW_ID),
                    body if field == "content_sha256" else None,
                    code=REDACTION_REASON, column_position=None,
                )
                self.resolve_review.assert_called_with(REVIEW_ID)
                if field != "content_sha256":
                    self.read_upload.assert_not_called()

        self.assert_rejected(
            self.upload(body), None, code=REDACTION_REASON, column_position=None,
        )
        self.read_upload.assert_not_called()

    def test_limits_fail_closed_and_bound_ingress(self):
        body = score_csv()
        for missing in FIXTURE_LIMITS:
            with self.subTest(missing=missing):
                self.template.pop(missing)
                self.assertEqual(self.upload(body)["status"], 409)
                self.read_upload.assert_not_called()
                self.template[missing] = FIXTURE_LIMITS[missing]
        self.template["max_bytes"] = len(body) - 1
        self.assertEqual(self.upload(body), {"status": 413, "code": "IMP-REJ-SIZE-LIMIT"})
        self.read_upload.assert_called_once_with(len(body))
        self.assert_no_writes()

    def test_row_column_and_header_cell_limits_reject_before_staging(self):
        for setting, limit, body, position in (
            ("max_rows", 1, score_csv() + b"\n", None),
            ("max_columns", 1, score_csv(), None),
            ("max_cell_chars", 8, score_csv(), 1),
            ("max_cell_chars", 10, score_csv().replace(SCORE.encode(), b"12345678901"), 2),
        ):
            with self.subTest(setting=setting, position=position):
                self.template.update(FIXTURE_LIMITS)
                self.template[setting] = limit
                self.assert_rejected(
                    self.upload(body), body, code="IMP-REJ-SIZE-LIMIT",
                    column_position=position,
                )

    def test_template_header_collision_fails_before_read(self):
        self.template["fields"]["Raw-Score"] = {"classification": "optional", "type": "decimal"}
        self.assertEqual(self.upload(score_csv())["status"], 409)
        self.read_upload.assert_not_called()
        self.assert_no_writes()

    def test_types_reject_unknown_enum_and_invalid_date_before_staging(self):
        body = score_csv("occasion")
        for field in (
            {"type": "enum", "values": ["pre", "post"]},
            {"type": "integer"},
            {"type": "iso8601_date"},
        ):
            with self.subTest(field=field):
                self.template["fields"]["occasion"] = {"classification": "optional", **field}
                payload = body if field["type"] == "enum" else body.replace(
                    b"SYNTHETIC-L2-WITHHOLD", b"1.5" if field["type"] == "integer" else b"2030-02-30",
                )
                self.assert_rejected(
                    self.upload(payload), payload, code="IMP-REJ-TYPED-ROW-CONTRACT",
                    column_position=3,
                )

    def test_scope_and_privacy_values_cannot_override_trusted_context(self):
        for header, code in (
            ("tenant_id", "IMP-REJ-TENANT-MISMATCH"),
            ("data_level", "IMP-REJ-PRIVACY-LEVEL"),
        ):
            with self.subTest(header=header):
                self.template["fields"][header] = {"classification": "session_bound", "type": "code"}
                payload = score_csv(header)
                self.assert_rejected(
                    self.upload(payload, session_codes={header: "SYNTHETIC-L2-WITHHOLD"}),
                    payload, code=code, column_position=3,
                )
                del self.template["fields"][header]

    def test_staging_requires_explicit_success(self):
        self.writes.staging.return_value = None
        self.assertEqual(
            self.upload(score_csv()), {"status": 503, "code": "staging_unavailable"},
        )

    def test_training_manager_is_denied_before_upload_is_read(self):
        self.principal = replace(self.principal, active_role=Role.TRAINING_MANAGER)
        response = self.upload(score_csv())
        self.assertEqual(response["status"], 403)
        self.assertNotIn("rejection", response)
        self.authorize_upload.assert_called()
        self.read_upload.assert_not_called()
        self.resolve_review.assert_not_called()
        self.assert_no_writes()

    def test_unassigned_me_officer_is_denied_before_upload_is_read(self):
        self.assignments.assignments.return_value = ()
        response = self.upload(score_csv())
        self.assertIn(response["status"], (403, 404))
        self.assertNotIn("rejection", response)
        self.authorize_upload.assert_called()
        self.read_upload.assert_not_called()
        self.resolve_review.assert_not_called()
        self.assert_no_writes()

    def test_assigned_me_officer_cannot_upload_to_another_creators_batch(self):
        other_actor = "synthetic-l2-other-uploader"
        self.batch = replace(self.batch, owner_id=other_actor, created_by=other_actor)
        response = self.upload(score_csv())
        self.assertIn(response["status"], (403, 404))
        self.assertNotIn("rejection", response)
        self.read_upload.assert_not_called()
        self.resolve_review.assert_not_called()
        self.assert_no_writes()


if __name__ == "__main__":
    unittest.main()
