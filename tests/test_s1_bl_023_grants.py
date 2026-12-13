"""L2 synthetic HTTP acceptance tests for S1-BL-023 (W04-03 A-12/A-14/A-16).

Fixture UUIDs are derived from local labels and all scenario data is generated
here. The provisional create_grants_handler binding takes server-side fixture
inputs and returns a callable taking method, path, headers and decoded JSON.
The binding must exercise real grant workflows and policy; an absent binding
fails Red. There is no substitute grant endpoint or policy in this suite.
"""

import importlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from uuid import NAMESPACE_URL, UUID, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.authority import AuthorityScope, IndependentAuthority
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m12.atomic import run_audited
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome


ORIGIN = "https://qisha.example.test"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
START = NOW - timedelta(minutes=5)
END = NOW + timedelta(hours=2)
GRANTS = "/api/v1/grants"
REASON = "synthetic_access_governance"
RAW_MARKER = "L2 synthetic feedback excluded from the teaching projection"


def synthetic_id(label):
    return str(uuid5(NAMESPACE_URL, f"{ORIGIN}/s1-bl-023/{label}"))


TENANT_A, TENANT_B = map(synthetic_id, ("tenant-a", "tenant-b"))
PROGRAM, COHORT = map(synthetic_id, ("program", "cohort"))
GROUP, OTHER_GROUP = map(synthetic_id, ("group-1", "group-2"))
REQUESTER, TRAINER, APPROVER, OTHER_APPROVER, FOREIGN_APPROVER = map(
    synthetic_id, ("requester", "trainer", "approver", "other-approver", "foreign-approver")
)
UNBOUND_APPROVER = synthetic_id("unbound-approver")
ME, MANAGER, REVIEW_GRANTEE = map(synthetic_id, ("me", "manager", "review-grantee"))
RUN, OTHER_RUN, FOREIGN_RUN, UNKNOWN_RUN = map(
    synthetic_id, ("run", "other-run", "foreign-run", "unknown-run")
)
SCOPE = {"program_id": PROGRAM, "cohort_id": COHORT, "group_id": GROUP}
OTHER_SCOPE = {**SCOPE, "group_id": OTHER_GROUP}


class GrantContractTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.audit = []
        self.fail_approval_audit = False
        self.handler = None
        self.password = token_urlsafe(24)
        self.factor = token_urlsafe(24)
        roles = (
            (TENANT_A, REQUESTER, Role.ORG_ADMIN),
            (TENANT_A, TRAINER, Role.TRAINER),
            (TENANT_A, ME, Role.ME_OFFICER),
            (TENANT_A, MANAGER, Role.TRAINING_MANAGER),
            (TENANT_A, REVIEW_GRANTEE, Role.EXPERT_APPROVER),
            (TENANT_A, APPROVER, Role.EXPERT_APPROVER),
            (TENANT_A, OTHER_APPROVER, Role.EXPERT_APPROVER),
            (TENANT_A, UNBOUND_APPROVER, Role.EXPERT_APPROVER),
            (TENANT_B, FOREIGN_APPROVER, Role.EXPERT_APPROVER),
        )
        self.identities = {
            (tenant, user): session.Identity(tenant, user, role, 1)
            for tenant, user, role in roles
        }
        self.assigned_roles = {
            (tenant, user): frozenset({role}) for tenant, user, role in roles
        }
        for user in (REQUESTER, TRAINER):
            self.assigned_roles[TENANT_A, user] |= {Role.EXPERT_APPROVER}

        # The requester and grantee have Expert assignments as well. Their
        # conflict must be detected by person even after a real role switch.
        expert_scopes = (
            (TENANT_A, APPROVER, GROUP),
            (TENANT_A, REQUESTER, GROUP),
            (TENANT_A, TRAINER, GROUP),
            (TENANT_A, OTHER_APPROVER, OTHER_GROUP),
            (TENANT_A, UNBOUND_APPROVER, GROUP),
            (TENANT_B, FOREIGN_APPROVER, GROUP),
        )
        self.authorities = {
            (tenant, user): IndependentAuthority(
                tenant_id=tenant,
                user_id=user,
                role=Role.EXPERT_APPROVER,
                scope=AuthorityScope(institution_wide=False, scope_refs=frozenset({group})),
                valid_from=START,
                valid_until=END,
                revoked_at=None,
                delegated_by=synthetic_id(f"delegator-{tenant}"),
                approval_reference=synthetic_id(f"authority-{user}"),
                independent=True,
                auth_epoch=1,
            )
            for tenant, user, group in expert_scopes
        }
        assignment_rows = [(t, u, g, "reviewer") for t, u, g in expert_scopes]
        assignment_rows.extend((TENANT_A, TRAINER, group, "trainer") for group in (GROUP, OTHER_GROUP))
        self.staff_assignments = tuple(
            StaffAssignmentView(tenant_id=tenant, user_id=user, program_id=PROGRAM,
                                cohort_id=COHORT if user != UNBOUND_APPROVER else None,
                                group_id=group if user != UNBOUND_APPROVER else None,
                                duty=duty,
                                valid_from=START, valid_until=END, revoked_at=None)
            for tenant, user, group, duty in assignment_rows
        )
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(
                idle_lifetime=timedelta(minutes=10),
                absolute_lifetime=timedelta(hours=1),
                pre_session_lifetime=timedelta(minutes=2),
                reauthentication_window=timedelta(minutes=1),
                mfa_option=session.MfaOption.TOTP,
                http_only=True,
                secure=True,
                same_site="Strict",
                same_site_exception=None,
                allowed_origins=frozenset({ORIGIN}),
                allow_referer_fallback=False,
                referer_fallback_reference=None,
            ),
            clock=lambda: self.now,
            current_identity=lambda tenant, user: self.identities.get((tenant, user)),
            authenticate=self._authenticate,
            reauthenticate_identity=lambda identity, password: password == self.password,
            verify_factor=lambda identity, option, proof: proof == self.factor,
            record_event=self._record_audit,
            assigned_roles=lambda identity: self.assigned_roles[identity.tenant_id, identity.user_id],
        )
        self.requester = self._sign_in(TENANT_A, REQUESTER)
        self.trainer = self._sign_in(TENANT_A, TRAINER)

    def _authenticate(self, handle, password):
        if password == self.password:
            return self.identities.get(tuple(handle.split("/", 1)))
        return None

    def _record_audit(self, event):
        self.assertIsInstance(event, AuditEvent)
        if self.fail_approval_audit and event.event_type == "grant.approved":
            raise OSError("Synthetic approval audit sink unavailable")
        self.audit.append(event)

    def _proof(self, issued):
        return session.RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

    def _sign_in(self, tenant, user):
        pre = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre.identifier, handle=f"{tenant}/{user}",
            password=self.password, proof=self._proof(pre),
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            result = self.sessions.complete_mfa(
                result.session.identifier, self.factor, self._proof(result.session)
            )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def _step_up(self, issued):
        result = self.sessions.reauthenticate(
            issued.identifier, self.password, self._proof(issued), factor_proof=self.factor
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        self.assertTrue(self.sessions.has_fresh_step_up(result.session.identifier))
        return result.session

    def _as_expert(self, tenant, user):
        issued = self._step_up(self._sign_in(tenant, user))
        identity = self.sessions.current(issued.identifier)
        if identity.role is Role.EXPERT_APPROVER:
            return issued
        switched = self.sessions.switch_role(
            issued.identifier, Role.EXPERT_APPROVER, self._proof(issued), factor_proof=self.factor
        )
        self.assertIs(switched.status, session.SessionStatus.ACTIVE)
        self.assertEqual(switched.identity.user_id, user)
        # M01 compares the session role with the current server-side identity.
        self.identities[tenant, user] = switched.identity
        self.assertEqual(self.sessions.current(switched.session.identifier), switched.identity)
        self.assertTrue(self.sessions.has_fresh_step_up(switched.session.identifier))
        return switched.session

    def _send(self, method, path, actor, *, headers=None, body=None):
        if self.handler is None:
            module = "qisha.modules.m02.grants_http"
            try:
                adapter = importlib.import_module(module)
            except ModuleNotFoundError as error:
                if error.name != module:
                    raise
                raise self.failureException(
                    "Red: no grant HTTP binding for A-12/A-14/A-16 and M-05."
                ) from None
            factory = getattr(adapter, "create_grants_handler", None)
            self.assertTrue(callable(factory), "Red: create_grants_handler is missing.")
            # Each entry seeds one L2 result plus deliberately excluded source data.
            runs = {
                (tenant, run): {
                    "scope": scope.copy(),
                    "data_level": "L2",
                    "results": [{
                        "membership_id": synthetic_id(f"membership-{run}"),
                        "in_E": True,
                        "in_V": True,
                        "raw_feedback": RAW_MARKER,
                    }],
                }
                for tenant, run, scope in (
                    (TENANT_A, RUN, SCOPE), (TENANT_A, OTHER_RUN, OTHER_SCOPE),
                    (TENANT_B, FOREIGN_RUN, SCOPE),
                )
            }
            self.handler = factory(
                sessions=self.sessions,
                clock=lambda: self.now,
                identities=self.identities,
                tenant_data_levels={TENANT_A: "L2", TENANT_B: "L2"},
                staff_assignments=self.staff_assignments,
                current_authority=lambda tenant, user: self.authorities.get((tenant, user)),
                # Explicit test-only authority for A-16; role alone does not confer it.
                current_revocation_authority=lambda tenant, user: (
                    self.authorities.get((tenant, user))
                    if (tenant, user) == (TENANT_A, APPROVER) else None
                ),
                calculation_runs=runs,
                reason_codes=frozenset({REASON}),
                run_audited=run_audited,
                record_audit=self._record_audit,
            )
            self.addCleanup(self.handler.close)
        request_headers = {
            "Accept-Language": "en",
            "Cookie": f"__Host-qisha_session={actor.identifier}",
        }
        if method == "POST":
            request_headers.update({
                "Content-Type": "application/json", "X-CSRF-Token": actor.csrf_token,
                "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin",
            })
        request_headers.update(headers or {})
        status, response_headers, payload = self.handler(method, path, request_headers, body)
        return status, {name.lower(): value for name, value in response_headers.items()}, payload

    def _request_grant(self, grant_type="TEACH", grantee=TRAINER, *, key="request-key",
                       extra=None):
        body = {
            "grant_type": grant_type, "grantee_user_id": grantee, "scope": SCOPE.copy(),
            "valid_from": START.isoformat().replace("+00:00", "Z"),
            "valid_to": END.isoformat().replace("+00:00", "Z"), "reason": {"code": REASON},
        }
        body.update(extra or {})
        return self._send(
            "POST", GRANTS, self.requester,
            headers={"Idempotency-Key": synthetic_id(key)}, body=body,
        )

    def _get_grant(self, grant_id, actor=None):
        status, headers, body = self._send("GET", f"{GRANTS}/{grant_id}", actor or self.requester)
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("etag"))
        return headers["etag"], body

    def _assert_grant_unchanged(self, etag, before):
        current_etag, after = self._get_grant(before["id"])
        self.assertEqual(current_etag, etag)
        for field in ("id", "state", "version", "approved_by", "audit_ref"):
            self.assertEqual(after.get(field), before.get(field), field)

    def _reviewable_grant(self):
        status, _, body = self._request_grant()
        self.assertEqual(status, 201)
        self.assertEqual(str(UUID(body["id"])), body["id"])
        etag, grant = self._get_grant(body["id"])
        self.assertEqual(grant["state"], "AWAITING_DECISION")
        return etag, grant

    def _decide(self, action, actor, grant_id, etag):
        return self._send(
            "POST", f"{GRANTS}/{grant_id}/{action}", actor,
            headers={"If-Match": etag}, body={"reason": {"code": REASON}},
        )

    def _read_results(self, run=RUN):
        return self._send("GET", f"/api/v1/calculation-runs/{run}/individual-results", self.trainer)

    def _event(self, event_type, actor, grant_id, since):
        events = [event for event in self.audit[since:] if event.event_type == event_type]
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event.outcome, AuditOutcome.SUCCEEDED)
        self.assertEqual((event.tenant_id, event.actor_id, event.resource_id),
                         (TENANT_A, actor, grant_id))
        return event

    def _assert_denial_audited(self, since, actor, tenant=TENANT_A):
        events = [event for event in self.audit[since:] if event.outcome is AuditOutcome.DENIED]
        self.assertTrue(events, "The denied HTTP attempt needs a durable audit outcome.")
        for event in events:
            self.assertEqual((event.tenant_id, event.actor_id), (tenant, actor))
            self.assertTrue(event.reason_code)
            self.assertNotIn(RAW_MARKER, repr(event))

    def _assert_forbidden_results(self, run=RUN):
        since = len(self.audit)
        status, _, body = self._read_results(run)
        self.assertEqual((status, body["code"]), (403, "forbidden"))
        self.assertNotIn("data", body)
        self.assertNotIn(RAW_MARKER, repr(body))
        self._assert_denial_audited(since, TRAINER)

    def _approve(self, reviewer, grant_id, etag):
        since = len(self.audit)
        status, _, body = self._decide("approve", reviewer, grant_id, etag)
        self.assertEqual(status, 200)
        self.assertEqual((body["id"], body["state"], body["approved_by"]),
                         (grant_id, "ACTIVE", APPROVER))
        event = self._event("grant.approved", APPROVER, grant_id, since)
        self.assertEqual(body["audit_ref"], event.event_id)
        return body

    def test_scoped_grant_request_does_not_enable_access(self):
        since = len(self.audit)
        status, _, body = self._request_grant()
        self.assertEqual(status, 201)
        self.assertEqual((body["grant_type"], body["grantee_user_id"], body["scope"]),
                         ("TEACH", TRAINER, SCOPE))
        self.assertEqual(body["purpose_code"], "TEACHING_SUPPORT")
        self.assertIn(body["state"], {"REQUESTED", "AWAITING_DECISION"})
        self.assertIsNone(body.get("audit_ref"))
        self._assert_forbidden_results()
        status, headers, replay = self._request_grant()
        self.assertEqual((status, replay["id"]), (201, body["id"]))
        self.assertEqual(headers.get("idempotent-replayed"), "true")
        self._event("grant.requested", REQUESTER, body["id"], since)

        # Remove the only qualifying reviewer before creating a fresh request.
        # The requester and trainer are conflicted, and the other Experts
        # remain assigned only in the wrong group or tenant.
        isolated = type(self)(self._testMethodName)
        self.addCleanup(isolated.doCleanups)
        isolated.setUp()
        del isolated.authorities[TENANT_A, APPROVER]
        # Read persisted state through A-11/A-13 while the pending
        # response status for the write operation is still unsettled.
        isolated._request_grant()
        status, _, listed = isolated._send(
            "GET", f"{GRANTS}?grantee_user_id={TRAINER}", isolated.requester
        )
        self.assertEqual(status, 200)
        self.assertEqual([grant["state"] for grant in listed["data"]], ["PENDING_APPROVER"])
        grant_id = listed["data"][0]["id"]
        isolated.now += timedelta(minutes=2)
        _, grant = isolated._get_grant(grant_id)
        self.assertEqual(grant["state"], "PENDING_APPROVER")
        self.assertIsNone(grant.get("audit_ref"))
        isolated._assert_forbidden_results()
        self.assertFalse(any(event.event_type == "grant.approved" for event in isolated.audit))

    def test_independent_approval_enables_only_the_granted_scope(self):
        etag, pending = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        approved = self._approve(reviewer, pending["id"], etag)
        current_etag, current = self._get_grant(pending["id"])
        self.assertNotEqual(current_etag, etag)
        self.assertEqual((current["state"], current["audit_ref"]), ("ACTIVE", approved["audit_ref"]))

        status, _, body = self._read_results()
        self.assertEqual(status, 200)
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(body["data"][0]["membership_id"], synthetic_id(f"membership-{RUN}"))
        self.assertEqual(body["data"][0]["projection"], "P-TEACH-MIN")
        self.assertNotIn("raw_feedback", body["data"][0])
        self.assertNotIn(RAW_MARKER, repr(body))
        self._assert_forbidden_results(OTHER_RUN)

        foreign_status, foreign_headers, foreign_body = self._read_results(FOREIGN_RUN)
        absent_status, absent_headers, absent_body = self._read_results(UNKNOWN_RUN)
        self.assertEqual((foreign_status, absent_status), (404, 404))
        self.assertEqual(foreign_body["code"], "not_found")
        self.assertNotIn("etag", foreign_headers)
        self.assertNotIn("etag", absent_headers)
        self.assertEqual(foreign_headers["content-type"], absent_headers["content-type"])
        self.assertEqual(len(foreign_body["request_id"]), len(absent_body["request_id"]))
        self.assertEqual({k: v for k, v in foreign_body.items() if k != "request_id"},
                         {k: v for k, v in absent_body.items() if k != "request_id"})

    def test_self_or_out_of_scope_approval_is_denied(self):
        etag, pending = self._reviewable_grant()
        grant_id = pending["id"]
        cases = (
            ("OrgAdmin", TENANT_A, REQUESTER, False, 403, "forbidden"),
            ("requester as Expert", TENANT_A, REQUESTER, True, 403, "separation_of_duties"),
            ("grantee as Expert", TENANT_A, TRAINER, True, 403, "separation_of_duties"),
            ("other group", TENANT_A, OTHER_APPROVER, True, 404, "not_found"),
            ("delegated group without staff binding", TENANT_A, UNBOUND_APPROVER,
             True, 404, "not_found"),
            ("other tenant", TENANT_B, FOREIGN_APPROVER, True, 404, "not_found"),
        )
        for label, tenant, user, as_expert, expected_status, code in cases:
            with self.subTest(label=label):
                original_identity = self.identities[tenant, user]
                try:
                    actor = (self._as_expert(tenant, user) if as_expert
                             else self._step_up(self._sign_in(tenant, user)))
                    since = len(self.audit)
                    status, headers, body = self._decide("approve", actor, grant_id, etag)
                finally:
                    self.identities[tenant, user] = original_identity
                self.assertEqual((status, body.get("code")), (expected_status, code))
                self.assertNotIn("etag", headers)
                self.assertNotIn("audit_ref", body)
                self._assert_denial_audited(since, user, tenant)
                self.assertFalse(any(event.event_type == "grant.approved" for event in self.audit[since:]))
                self._assert_grant_unchanged(etag, pending)

    def test_independent_rejection_is_final_and_never_enables_teaching_access(self):
        etag, pending = self._reviewable_grant()
        grant_id = pending["id"]
        outsider = self._as_expert(TENANT_A, OTHER_APPROVER)
        self.assertEqual(self._decide("reject", outsider, grant_id, etag)[0], 404)
        reviewer = self._sign_in(TENANT_A, APPROVER)
        status, _, problem = self._decide("reject", reviewer, grant_id, etag)
        self.assertEqual((status, problem["code"]), (403, "reauth_required"))
        reviewer = self._step_up(reviewer)
        self.assertEqual(self._decide("reject", reviewer, grant_id, '"stale"')[0], 412)
        self._assert_grant_unchanged(etag, pending)

        since = len(self.audit)
        status, headers, body = self._decide("reject", reviewer, grant_id, etag)
        self.assertEqual((status, body.get("state")), (200, "REJECTED"))
        self.assertIsNone(body["approved_by"])
        self.assertIsNone(body["audit_ref"])
        self._event("grant.rejected", APPROVER, grant_id, since)
        current_etag = headers["etag"]
        self.assertNotEqual(current_etag, etag)
        self.assertEqual(self._decide("approve", reviewer, grant_id, current_etag)[0], 409)
        self._assert_forbidden_results()

    def test_non_teach_grant_lifecycles_use_canonical_types_roles_and_purposes(self):
        reviewer = self._as_expert(TENANT_A, APPROVER)
        cases = (
            ("QUALITY", ME, Role.ME_OFFICER, "QUALITY_ASSURANCE"),
            ("REVIEW", REVIEW_GRANTEE, Role.EXPERT_APPROVER, "REVIEW_DECISION"),
            ("TM_INDIVIDUAL", MANAGER, Role.TRAINING_MANAGER, "PROGRAM_MANAGEMENT"),
            ("DELEGATED_REVIEW", ME, Role.ME_OFFICER, "REVIEW_DECISION"),
            ("EXPORT", ME, Role.ME_OFFICER, "AGGREGATE_EXPORT"),
        )
        for grant_type, subject, role, purpose in cases:
            with self.subTest(grant_type=grant_type):
                since = len(self.audit)
                status, _, grant = self._request_grant(grant_type, subject, key=grant_type)
                self.assertEqual(status, 201)
                self.assertEqual((grant["grant_type"], grant["grantee_role"], grant["purpose_code"]),
                                 (grant_type, role.value, purpose))
                self._event("grant.requested", REQUESTER, grant["id"], since)
                etag, _ = self._get_grant(grant["id"], reviewer)
                since = len(self.audit)
                status, headers, active = self._decide("approve", reviewer, grant["id"], etag)
                self.assertEqual((status, active["state"]), (200, "ACTIVE"))
                event = self._event("grant.approved", APPROVER, grant["id"], since)
                self.assertEqual(active["audit_ref"], event.event_id)

                grantee = self._sign_in(TENANT_A, subject)
                status, _, listed = self._send("GET", f"{GRANTS}?grant_type={grant_type}", grantee)
                self.assertEqual(status, 200)
                self.assertEqual([item["id"] for item in listed["data"]], [grant["id"]])
                self.assertEqual(self._read_results()[0], 403)
                since = len(self.audit)
                status, _, revoked = self._decide("revoke", reviewer, grant["id"], headers["etag"])
                self.assertEqual((status, revoked["state"]), (200, "REVOKED"))
                self._event("grant.revoked", APPROVER, grant["id"], since)

    def test_grant_request_cannot_change_type_or_purpose_or_widen_a_role(self):
        self.assertEqual(self._request_grant("QUALITY", ME)[0], 201)
        self.assertEqual(self._request_grant("EXPORT", ME)[0], 409)
        self.assertEqual(self._request_grant("QUALITY", TRAINER, key="wrong-role")[0], 403)
        self.assertEqual(self._request_grant("EXPORT", REQUESTER, key="org-admin")[0], 403)
        self.assertEqual(self._request_grant("SENSITIVE_ROLE", ME, key="role-path")[0], 403)
        status, _, body = self._request_grant(
            "QUALITY", ME, key="purpose", extra={"purpose_code": "AGGREGATE_EXPORT"}
        )
        self.assertEqual((status, body["code"]), (422, "validation_failed"))

    def test_revocation_denies_the_very_next_use_in_the_same_session(self):
        etag, pending = self._reviewable_grant()
        grant_id = pending["id"]
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self._approve(reviewer, grant_id, etag)
        self.assertEqual(self._read_results()[0], 200)

        etag, _ = self._get_grant(grant_id, reviewer)
        self.now += timedelta(seconds=1)
        since = len(self.audit)
        status, _, body = self._decide("revoke", reviewer, grant_id, etag)
        self.assertEqual((status, body["state"]), (200, "REVOKED"))
        revoke_event = self._event("grant.revoked", APPROVER, grant_id, since)
        self.assertEqual(revoke_event.occurred_at, self.now)
        # Same session identifier, still active, at the exact committed cutoff.
        self.assertIsNotNone(self.sessions.current(self.trainer.identifier))
        self._assert_forbidden_results()

    def test_approval_audit_failure_rolls_back_activation(self):
        etag, pending = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        since = len(self.audit)
        self.fail_approval_audit = True
        try:
            status, _, body = self._decide("approve", reviewer, pending["id"], etag)
        finally:
            self.fail_approval_audit = False
        self.assertIn((status, body["code"]), {(500, "internal_error"), (503, "unavailable")})
        self.assertNotIn("audit_ref", body)
        self.assertNotIn("Synthetic approval audit sink unavailable", repr(body))
        self._assert_denial_audited(since, APPROVER)
        self.assertFalse(any(event.event_type == "grant.approved" for event in self.audit[since:]))
        self._assert_grant_unchanged(etag, pending)
        self._assert_forbidden_results()


if __name__ == "__main__":
    unittest.main()
