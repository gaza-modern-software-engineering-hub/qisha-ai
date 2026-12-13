"""S1-BL-017 first-batch contracts using only the F05-09 synthetic context.

Covers part of AC-046/229/231/249/251 and TP-017/143. The worker test targets
a proposed M06 pre-execution boundary with injected authority and effects.
"""

import json
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from qisha.modules.m00.local_environment import unique_object, validate_fixture
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import Action, Decision, FeatureFlags, Principal, Resource, authorize
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m05 import import_gate


AS_OF = datetime(2030, 1, 1, tzinfo=timezone.utc)
PROGRAM = "SYN-PROGRAM-A"
COHORT = "SYN-COHORT-A"
PURPOSE = "synthetic-l2-verification"
PREDICTIVE_VALUE = "0.9876"


def synthetic_context():
    path = ROOT / "tests/fixtures/f05_09/l2_synthetic.json"
    fixture = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    validate_fixture(fixture)
    tenant, account = fixture["tenants"][0], fixture["accounts"][0]
    return tenant, account["login_handle"]


class UploadPrivacyTests(unittest.TestCase):
    def setUp(self):
        tenant, actor = synthetic_context()
        tenant_id = tenant["tenant_id"]
        self.principal = Principal(tenant_id, actor, Role.ME_OFFICER, "SYN-SESSION-A", 1)
        self.batch = Resource(
            tenant_id, "R10", "SYN-BATCH-A", PROGRAM, COHORT, actor,
            "awaiting_upload", tenant["privacy_level"], created_by=actor,
        )
        assignments = Mock(spec_set=["assignments"])
        assignments.assignments.return_value = (
            StaffAssignmentView(
                tenant_id, actor, PROGRAM, COHORT, "import",
                AS_OF - timedelta(days=1), None, None,
            ),
        )
        self.audit = Mock()
        self.authorize = Mock(wraps=partial(
            authorize, as_of=AS_OF, features=FeatureFlags(False, False, False),
            assignments=assignments, assignment_duty="import", grant=None,
            resolve_audit_reference=None, fresh_step_up=True, authority_current=None,
            artifact_parties=None, eligible_reviewers=None, record_event=self.audit,
        ))
        self.writes = Mock(spec_set=["staging"])
        self.writes.staging.return_value = True
        self.fields = {
            "pseudo_id": {"classification": "required", "type": "pseudo_id"},
            "raw_score": {"classification": "required", "type": "decimal"},
            "privacy_level": {"classification": "session_bound", "type": "code"},
        }

    def upload(self, body, *, fields=None):
        self.read_upload = Mock(return_value=body)
        return import_gate.upload_file(
            principal=self.principal, batch=self.batch, purpose=PURPOSE,
            template={
                "id": "SYN-TEMPLATE-A", "status": "approved", "format": "csv",
                "max_bytes": 1024, "max_rows": 5, "max_columns": 5,
                "max_cell_chars": 64, "fields": self.fields if fields is None else fields,
            },
            media_type="text/csv", read_upload=self.read_upload,
            redaction_review_ref=None, resolve_review=Mock(),
            authorize_upload=self.authorize, writes=self.writes, as_of=AS_OF,
        )

    def test_assigned_officer_can_stage_l2_input(self):
        response = self.upload(b"pseudo_id,raw_score,privacy_level\nSYN-001,7.5,L2\n")

        self.authorize.assert_called_once_with(
            principal=self.principal, resource=self.batch, action=Action.CREATE, purpose=PURPOSE,
        )
        self.assertEqual(response["status"], 201)
        self.assertEqual(response["privacy_level"], "L2")
        self.writes.staging.assert_called_once()
        self.assertEqual(self.writes.staging.call_args.kwargs["rows"], (
            {"pseudo_id": "SYN-001", "raw_score": "7.5", "privacy_level": "L2"},
        ))

    def test_l3_request_is_denied_before_read_or_stage(self):
        self.batch = replace(self.batch, privacy_level="L3")
        response = self.upload(b"pseudo_id,raw_score,privacy_level\nSYN-001,7.5,L2\n")

        self.assertEqual(response, {"status": 403, "code": "forbidden"})
        self.read_upload.assert_not_called()
        self.writes.staging.assert_not_called()
        self.audit.assert_called_once()

    def test_l3_row_in_l2_request_rejects_entire_upload(self):
        response = self.upload(
            b"pseudo_id,raw_score,privacy_level\nSYN-001,7.5,L2\nSYN-002,8.5,L3\n"
        )

        self.assertEqual(response["status"], 422)
        self.assertEqual(response["rejection"]["reasons"][0]["code"], "IMP-REJ-PRIVACY-LEVEL")
        self.writes.staging.assert_not_called()
        self.assertNotIn("SYN-002", repr(response))

    def test_unassigned_scope_is_denied_before_read_or_stage(self):
        self.batch = replace(self.batch, cohort_id="SYN-UNASSIGNED-COHORT")
        response = self.upload(b"pseudo_id,raw_score,privacy_level\nSYN-001,7.5,L2\n")

        self.assertEqual(response["status"], 403)
        self.read_upload.assert_not_called()
        self.writes.staging.assert_not_called()

    def test_template_allowlist_cannot_admit_predictive_field(self):
        for header in ("confidence", "dropout_probability", "Model-Score", "suggestion"):
            with self.subTest(header=header):
                self.writes.reset_mock()
                fields = {**self.fields, header: {"classification": "optional", "type": "decimal"}}
                body = (
                    f"pseudo_id,raw_score,privacy_level,{header}\n"
                    f"SYN-001,7.5,L2,{PREDICTIVE_VALUE}\n"
                )
                with patch.object(
                    import_gate, "_cell_has_safe_shape", wraps=import_gate._cell_has_safe_shape,
                ) as process_cell:
                    response = self.upload(body.encode("ascii"), fields=fields)

                process_cell.assert_not_called()
                self.writes.staging.assert_not_called()
                self.assertEqual(response["status"], 422)
                self.assertEqual(response["rejection"]["reasons"], [{
                    "code": "IMP-REJ-PROHIBITED-FIELD",
                    "column_position": 4,
                    "permitted_header": None,
                }])
                self.assertNotIn(PREDICTIVE_VALUE, repr(response))
                self.assertNotIn(header, repr(response))


class WorkerPrivacyTests(unittest.TestCase):
    def setUp(self):
        tenant, _ = synthetic_context()
        self.tenant = tenant
        self.lease = "SYN-JOB-LEASE"
        self.job = {
            "job_id": "SYN-JOB-A", "tenant_id": tenant["tenant_id"],
            "privacy_level": tenant["privacy_level"], "data_kind": tenant["data_kind"],
            "payload": {"pseudo_id": "SYN-001", "raw_score": "7.5"},
        }
        self.authorize_lease = Mock(return_value=Decision.PERMIT)
        self.effects = Mock(spec_set=["process", "persist", "complete", "record_denial"])

    def run_job(self):
        try:
            boundary = import_module("qisha.modules.m06.worker_privacy")
        except ModuleNotFoundError as error:
            if error.name != "qisha.modules.m06.worker_privacy":
                raise
            self.fail("Red: the M06 worker privacy boundary is missing")
        return boundary.execute_job(
            job=self.job, tenant=self.tenant, lease=self.lease,
            authorize_lease=self.authorize_lease, process=self.effects.process,
            persist=self.effects.persist, complete=self.effects.complete,
            record_denial=self.effects.record_denial,
        )

    def assert_denied_before_effects(self):
        response = self.run_job()

        self.effects.process.assert_not_called()
        self.effects.persist.assert_not_called()
        self.effects.complete.assert_not_called()
        self.assertEqual(response["decision"], Decision.DENY)
        self.effects.record_denial.assert_called_once()
        for marker in ("SYN-001", PREDICTIVE_VALUE, "confidence", self.lease):
            self.assertNotIn(marker, repr(response))
            self.assertNotIn(marker, repr(self.effects.record_denial.call_args))

    def test_current_lease_allows_synthetic_l2_job(self):
        response = self.run_job()

        self.authorize_lease.assert_called_once_with(
            lease=self.lease, tenant_id=self.tenant["tenant_id"], job_id=self.job["job_id"],
        )
        self.assertEqual(response["decision"], Decision.PERMIT)
        scope = {"tenant_id": self.tenant["tenant_id"], "job_id": self.job["job_id"]}
        self.effects.process.assert_called_once_with(self.job["payload"], **scope)
        self.effects.persist.assert_called_once_with(
            self.effects.process.return_value, lease=self.lease, **scope,
        )
        self.effects.complete.assert_called_once_with(lease=self.lease, **scope)
        self.assertEqual(
            [call[0] for call in self.effects.mock_calls],
            ["process", "persist", "complete"],
        )

    def test_worker_rejects_l3_request_despite_current_lease(self):
        self.job["privacy_level"] = "L3"
        self.assert_denied_before_effects()

    def test_worker_rejects_predictive_payload_despite_current_lease(self):
        self.job["payload"]["confidence"] = PREDICTIVE_VALUE
        self.assert_denied_before_effects()

    def test_worker_rejects_l2_request_when_lease_authority_denies(self):
        self.authorize_lease.return_value = Decision.DENY
        self.assert_denied_before_effects()

    def test_worker_fails_closed_if_current_authority_is_unavailable(self):
        self.authorize_lease.side_effect = RuntimeError(self.lease)
        self.assert_denied_before_effects()

    def test_worker_rejects_foreign_tenant_before_authority_lookup(self):
        self.job["tenant_id"] = "SYN-ORG-B"
        self.assert_denied_before_effects()
        self.authorize_lease.assert_not_called()

    def test_worker_rejects_restricted_fields_inside_records(self):
        for field, value in (
            ("Model-Confidence", PREDICTIVE_VALUE),
            ("data_level", "L3"),
            ("tenant_id", "SYN-ORG-B"),
        ):
            with self.subTest(field=field):
                self.effects.reset_mock()
                self.job["payload"]["records"] = [{field: value}]
                self.assert_denied_before_effects()


if __name__ == "__main__":
    unittest.main()
