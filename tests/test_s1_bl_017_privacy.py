"""S1-BL-017 first-batch contracts using only the F05-09 synthetic context.

Covers part of AC-046/229/231/249/251 and TP-017/143. The worker test targets
a proposed M06 pre-execution boundary with injected authority and effects.
"""

import json
import sys
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, call, patch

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

    def test_normalized_predictive_aliases_are_rejected_before_rows(self):
        for header, approved in (
            ("Model.Score", True), ("ＲＩＳＫ．ＳＣＯＲＥ", False), ("risk‐score", False),
            ("Confi dence", False), ("تنبّؤ", False), ("درجة-الخطر", True),
            ("label_source", True), ("nlp_enabled", True), ("confi\u200bdence", False),
            ("confi\u034fdence", False),
        ):
            with self.subTest(header=header), patch.object(import_gate, "_cell_has_safe_shape") as shape:
                fields = {**self.fields, header: {"classification": "optional", "type": "decimal"}}
                response = self.upload(
                    f"pseudo_id,raw_score,privacy_level,{header}\nSYN-001,invalid,L2,0.9876\n".encode(),
                    fields=fields if approved else self.fields,
                )
                self.assertEqual(response["status"], 422)
                shape.assert_not_called()
                self.writes.staging.assert_not_called()
                self.assertNotIn(PREDICTIVE_VALUE, repr(response))

    def test_duplicate_normalized_and_invalid_utf8_headers_do_not_stage(self):
        for body in (
            "pseudo_id,PSEUDO-ID,raw_score,privacy_level\nSYN-001,SYN-002,7.5,L2\n".encode(),
            b"pseudo_id,raw_score,privacy_level,\xff\nSYN-001,7.5,L2,1\n",
        ):
            with self.subTest(body=body), patch.object(import_gate, "_cell_has_safe_shape") as shape:
                self.assertEqual(self.upload(body)["status"], 422)
                shape.assert_not_called()
                self.writes.staging.assert_not_called()

    def test_ordinary_measurement_fields_still_stage(self):
        fields = {**self.fields, "evidence_version": {"classification": "optional", "type": "code"}}
        response = self.upload(b"pseudo_id,raw_score,privacy_level,evidence_version\nSYN-001,7.5,L2,V1\n",
                               fields=fields)
        self.assertEqual(response["status"], 201)
        self.writes.staging.assert_called_once()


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
        for marker in ("SYN-001", PREDICTIVE_VALUE, "confidence", "SYN-JOB-LEASE"):
            self.assertNotIn(marker, repr(response))
            self.assertNotIn(marker, repr(self.effects.record_denial.call_args))

    def test_current_lease_allows_synthetic_l2_job(self):
        response = self.run_job()

        expected_authorization = call(
            lease=self.lease, tenant_id=self.tenant["tenant_id"], job_id=self.job["job_id"],
        )
        self.assertEqual(self.authorize_lease.call_args_list, [expected_authorization] * 3)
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

    def test_missing_malformed_and_rejected_lease_authority(self):
        class ForgedDecision:
            def __eq__(self, other):
                return True

        for lease, decision in ((None, Decision.PERMIT), ("", Decision.PERMIT),
                                ("bad\nlease", Decision.PERMIT), ("invisible\u034f", Decision.PERMIT),
                                ("SYN-JOB-LEASE", None),
                                ("SYN-JOB-LEASE", ForgedDecision()), ("SYN-EXPIRED", Decision.DENY),
                                ("SYN-REVOKED", Decision.DENY), ("SYN-STALE", Decision.DENY)):
            with self.subTest(lease=lease):
                self.effects.reset_mock()
                self.lease, self.authorize_lease.return_value = lease, decision
                self.assert_denied_before_effects()

    def test_lease_is_checked_against_the_requested_job(self):
        def authorize_scope(*, lease, tenant_id, job_id):
            return Decision.PERMIT if job_id == "SYN-OTHER-JOB" else Decision.DENY

        self.authorize_lease.side_effect = authorize_scope
        self.assert_denied_before_effects()
        self.authorize_lease.assert_called_once_with(
            lease=self.lease, tenant_id=self.tenant["tenant_id"], job_id=self.job["job_id"],
        )

    def test_withdrawal_after_process_prevents_persistence(self):
        self.authorize_lease.side_effect = [Decision.PERMIT, Decision.DENY]
        result = self.run_job()
        self.assertEqual(result, {"decision": "deny", "reason_code": "lease_denied"})
        self.effects.process.assert_called_once()
        self.effects.persist.assert_not_called()
        self.effects.complete.assert_not_called()
        self.effects.record_denial.assert_called_once_with(reason_code="lease_denied")

    def test_detached_snapshot_survives_authorizer_mutating_submitted_envelope(self):
        nested = {"records": [{"raw_score": "7.500"}]}
        self.job["payload"] = nested
        expected_job = self.job["job_id"]
        expected_tenant = self.tenant["tenant_id"]

        def mutate_submission(**scope):
            nested["records"][0]["confidence"] = PREDICTIVE_VALUE
            self.job["job_id"] = "SYN-OTHER-JOB"
            self.tenant["privacy_level"] = "L3"
            return Decision.PERMIT

        self.authorize_lease.side_effect = mutate_submission
        self.assertEqual(self.run_job(), {"decision": "permit"})
        self.effects.process.assert_called_once_with(
            {"records": [{"raw_score": "7.500"}]}, tenant_id=expected_tenant, job_id=expected_job,
        )
        self.assertEqual(self.authorize_lease.call_args_list, [
            call(tenant_id=expected_tenant, job_id=expected_job, lease=self.lease),
        ] * 3)

    def test_processing_or_authorization_cannot_mutate_validated_input_for_persistence(self):
        for where, field, value in (("process", "confidence", PREDICTIVE_VALUE),
                                    ("process", "raw_score", 1),
                                    ("authorize", "privacy.level", "L3")):
            with self.subTest(where=where, field=field):
                self.effects.reset_mock()
                self.authorize_lease.reset_mock()
                self.job["payload"] = {"records": [{"raw_score": True}]}
                captured = []

                def process(payload, **scope):
                    captured.append(payload)
                    if where == "process":
                        payload["records"][0][field] = value
                    return payload

                def authorize_now(**scope):
                    if where == "authorize" and captured:
                        captured[0]["records"][0][field] = value
                    return Decision.PERMIT

                self.effects.process.side_effect = process
                self.authorize_lease.side_effect = authorize_now
                self.assertEqual(self.run_job(), {"decision": "deny", "reason_code": "prohibited_job_input"})
                self.effects.persist.assert_not_called()
                self.effects.complete.assert_not_called()
                self.assertEqual(self.job["payload"], {"records": [{"raw_score": True}]})

    def test_malformed_payloads_never_reach_the_processor(self):
        cyclic = []
        cyclic.append(cyclic)
        deep = []
        for _ in range(40):
            deep = [deep]
        for value in (float("nan"), float("inf"), -float("inf"), 0.25, b"bytes", (1,), {1},
                      "\ud800", cyclic, deep, {"": "x"}, {"raw_score": 1, "RAW.SCORE": 2},
                      {"prediction\u034f": 1}, {"x\ufe0f": 1}, {"score\u200b": 1},
                      {"مؤشر": {"درجة–خطر": 1}}, {"privacy.level": "L3"},
                      {"data_kind": "REAL"}, {"synthetic": False}, {"tenant.code": "FOREIGN"},
                      {"tenant.id": "FOREIGN"}, {"tenаnt_id": "FOREIGN"}):
            with self.subTest(value=repr(value)):
                self.effects.reset_mock()
                self.job["payload"] = {"records": [value]}
                self.assert_denied_before_effects()

    def test_conflicting_tenant_or_job_evidence_precedes_callbacks(self):
        original_job, original_tenant = self.job, self.tenant
        for job, tenant in ((None, original_tenant), ({**original_job, "extra": True}, original_tenant),
                            ({**original_job, "job_id": "bad\ud800"}, original_tenant),
                            (original_job, {**original_tenant, "privacy_level": "L3"}),
                            (original_job, {**original_tenant, "data_kind": "REAL"}),
                            (original_job, {**original_tenant, "data_level": "L3"}),
                            (original_job, {**original_tenant, "label": "REAL"}),
                            (original_job, {**original_tenant, "synthetic": False}),
                            (original_job, {"tenant_id": original_tenant["tenant_id"]})):
            with self.subTest(job=job, tenant=tenant):
                self.effects.reset_mock()
                self.job, self.tenant = job, tenant
                self.assert_denied_before_effects()
                self.authorize_lease.assert_not_called()

    def test_failure_signals_roll_back_staged_effects_in_fixture_dispatcher(self):
        aborted = import_module("qisha.modules.m06.worker_privacy").WorkerJobAborted
        for phase in ("process", "persist", "complete", "authority", "audit"):
            with self.subTest(phase=phase):
                self.effects = Mock(spec_set=["process", "persist", "complete", "record_denial"])
                self.authorize_lease.side_effect = None
                pending, published = [], []

                def persist(*args, **scope):
                    pending.append("staged")
                    if phase == "persist":
                        raise RuntimeError("private record data")

                @contextmanager
                def transaction():
                    try:
                        yield
                    except BaseException:
                        pending.clear()
                        raise
                    else:
                        published.extend(pending)

                self.effects.persist.side_effect = persist
                if phase in ("process", "complete"):
                    getattr(self.effects, phase).side_effect = RuntimeError("private record data")
                if phase in ("authority", "audit"):
                    self.authorize_lease.side_effect = [Decision.PERMIT, Decision.PERMIT,
                                                        RuntimeError("private lease data")]
                if phase == "audit":
                    self.effects.record_denial.side_effect = RuntimeError("private audit data")
                codes = {"process": "processing_failed", "persist": "persistence_failed",
                         "complete": "completion_failed", "authority": "lease_unavailable",
                         "audit": "audit_unavailable"}
                with self.assertRaises(aborted) as failure, transaction():
                    self.run_job()
                self.assertEqual(str(failure.exception), codes[phase])
                self.assertEqual(pending, [])
                self.assertEqual(published, [])
                if phase != "complete":
                    self.effects.complete.assert_not_called()

    def test_commit_failure_remains_with_dispatcher_and_has_no_published_response(self):
        published = []

        @contextmanager
        def failing_commit():
            yield
            raise RuntimeError("synthetic commit failure")

        with self.assertRaisesRegex(RuntimeError, "^synthetic commit failure$"):
            with failing_commit():
                response = self.run_job()
            published.append(response)
        self.assertEqual(published, [])
        self.effects.persist.assert_called_once()
        self.effects.complete.assert_called_once()

    def test_denial_audit_failure_returns_fixed_safe_result(self):
        self.authorize_lease.return_value = Decision.DENY
        self.effects.record_denial.side_effect = RuntimeError("private audit data")
        self.assertEqual(self.run_job(), {"decision": "deny", "reason_code": "audit_unavailable"})
        self.effects.record_denial.assert_called_once_with(reason_code="lease_denied")
        self.effects.process.assert_not_called()
        self.effects.persist.assert_not_called()
        self.effects.complete.assert_not_called()
        self.effects.record_denial.side_effect = None
        self.effects.record_denial.return_value = False
        self.assertEqual(self.run_job(), {"decision": "deny", "reason_code": "audit_unavailable"})

    def test_explicit_effect_failure_cannot_report_success(self):
        aborted = import_module("qisha.modules.m06.worker_privacy").WorkerJobAborted
        for effect, code in (("persist", "persistence_failed"), ("complete", "completion_failed")):
            with self.subTest(effect=effect):
                self.effects.reset_mock(return_value=True)
                getattr(self.effects, effect).return_value = False
                with self.assertRaisesRegex(aborted, "^" + code + "$"):
                    self.run_job()
                if effect == "persist":
                    self.effects.complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
