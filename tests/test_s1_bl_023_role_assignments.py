"""Synthetic L2 contracts for W04-03 A-07/A-08/A-10 and C-SESS-04.

The authorized reviewer tests obtain the validator from the local ledger
fixture. How reviewers receive a per-assignment HTTP validator is open.
"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from secrets import token_urlsafe
from uuid import NAMESPACE_URL, UUID, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.authority import AuthorityScope, IndependentAuthority
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m02.role_assignment_ledger import RoleAssignmentLedger
from qisha.modules.m02.role_assignments_http import create_role_assignments_handler
from qisha.modules.m12.atomic import run_audited
from qisha.modules.m12.contracts import AuditOutcome


ORIGIN = "https://qisha.example.test"
ASSIGNMENTS = "/api/v1/role-assignments"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
START = NOW - timedelta(minutes=5)
END = NOW + timedelta(hours=1)
REASON = "synthetic_role_governance"
TARGET_ROLE = Role.ME_OFFICER


def synthetic_id(label):
    return str(uuid5(NAMESPACE_URL, f"{ORIGIN}/s1-bl-023/batch-2/{label}"))


TENANT, FOREIGN_TENANT, PROGRAM, COHORT, GROUP, OTHER_GROUP = map(
    synthetic_id, ("tenant", "foreign-tenant", "program", "cohort", "group", "other-group")
)
REQUESTER, SUBJECT, REVIEWER, OTHER_REVIEWER = map(
    synthetic_id, ("requester", "subject", "reviewer", "other-reviewer")
)
SCOPE = {"program_id": PROGRAM, "cohort_id": COHORT, "group_id": GROUP}


class RoleAssignmentContractTests(unittest.TestCase):
    def setUp(self):
        self.audit = []
        self.fail_revocation_audit = False
        self.revocation_authority_confirmed = True
        self.password = token_urlsafe(24)
        self.factor = token_urlsafe(24)
        initial_roles = {
            REQUESTER: Role.ORG_ADMIN,
            SUBJECT: Role.TRAINER,
            REVIEWER: Role.EXPERT_APPROVER,
            OTHER_REVIEWER: Role.EXPERT_APPROVER,
        }
        self.identities = {
            (tenant, user): session.Identity(tenant, user, role, 1)
            for tenant in (TENANT, FOREIGN_TENANT) for user, role in initial_roles.items()
        }
        bootstrap_roles = {
            (tenant, user): frozenset({role, Role.EXPERT_APPROVER})
            for tenant in (TENANT, FOREIGN_TENANT) for user, role in initial_roles.items()
        }
        reviewer_groups = {
            REVIEWER: GROUP,
            OTHER_REVIEWER: OTHER_GROUP,
            REQUESTER: GROUP,
            SUBJECT: GROUP,
        }
        authorities = {
            (tenant, user): IndependentAuthority(
                tenant_id=tenant, user_id=user, role=Role.EXPERT_APPROVER,
                scope=AuthorityScope(institution_wide=False, scope_refs=frozenset({group})),
                valid_from=START, valid_until=END, revoked_at=None,
                delegated_by=synthetic_id("delegator"),
                approval_reference=synthetic_id(f"authority-{user}"),
                independent=True, auth_epoch=1,
            )
            for tenant in (TENANT, FOREIGN_TENANT) for user, group in reviewer_groups.items()
        }
        staff_assignments = tuple(
            StaffAssignmentView(
                tenant_id=tenant, user_id=user, program_id=PROGRAM, cohort_id=COHORT,
                group_id=group, duty="reviewer", valid_from=START, valid_until=END,
                revoked_at=None,
            )
            for tenant in (TENANT, FOREIGN_TENANT) for user, group in reviewer_groups.items()
        )
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(
                idle_lifetime=timedelta(minutes=10), absolute_lifetime=timedelta(hours=1),
                pre_session_lifetime=timedelta(minutes=2),
                reauthentication_window=timedelta(minutes=1),
                mfa_option=session.MfaOption.TOTP, http_only=True, secure=True,
                same_site="Strict", same_site_exception=None, allowed_origins=frozenset({ORIGIN}),
                allow_referer_fallback=False, referer_fallback_reference=None,
            ),
            clock=lambda: NOW,
            current_identity=lambda tenant, user: self.identities.get((tenant, user)),
            authenticate=self._authenticate,
            reauthenticate_identity=lambda identity, password: password == self.password,
            verify_factor=lambda identity, option, proof: proof == self.factor,
            record_event=self.audit.append,
            assigned_roles=lambda identity: self.handler.assigned_roles(identity),
        )
        self.ledger = RoleAssignmentLedger(run_audited, self._record_audit)
        self.addCleanup(self.ledger.close)
        self.handler = create_role_assignments_handler(
            sessions=self.sessions, clock=lambda: NOW, identities=self.identities,
            tenant_data_levels={TENANT: "L2", FOREIGN_TENANT: "L2"}, bootstrap_roles=bootstrap_roles,
            staff_assignments=staff_assignments,
            current_authority=lambda tenant, user: authorities.get((tenant, user)),
            # A-10 requires separately confirmed authority. This fixture grants
            # it only to the scoped independent reviewer under test.
            current_revocation_authority=lambda tenant, user: (
                authorities.get((tenant, user))
                if self.revocation_authority_confirmed and (tenant, user) == (TENANT, REVIEWER)
                else None
            ),
            reason_codes=frozenset({REASON}), ledger=self.ledger,
        )
        self.requester = self._sign_in(REQUESTER)

    def _record_audit(self, event):
        if self.fail_revocation_audit and event.event_type == "role.revoked":
            raise OSError("Synthetic revocation audit sink unavailable")
        self.audit.append(event)

    def _local_validator(self, assignment_id):
        # The fixture reads the committed row directly. There is no HTTP
        # reviewer validator delivery contract in this slice.
        row = self.ledger.get(TENANT, assignment_id)
        return f'"{row["id"]}:{row["version"]}"'

    def _authenticate(self, handle, password):
        if password == self.password:
            return self.identities.get(tuple(handle.split("/", 1)))
        return None

    def _proof(self, issued):
        return session.RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

    def _sign_in(self, user, *, tenant=TENANT):
        pre = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre.identifier, handle=f"{tenant}/{user}",
            password=self.password, proof=self._proof(pre)
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            issued = result.session
            result = self.sessions.complete_mfa(issued.identifier, self.factor, self._proof(issued))
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def _step_up(self, issued):
        result = self.sessions.reauthenticate(
            issued.identifier, self.password, self._proof(issued), factor_proof=self.factor
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        self.assertTrue(self.sessions.has_fresh_step_up(result.session.identifier))
        return result.session

    def _switch_role(self, issued, role):
        result = self.sessions.switch_role(
            issued.identifier, role, self._proof(issued), factor_proof=self.factor
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        self.assertIs(result.identity.role, role)
        # M01's trusted current-identity lookup follows the explicit role switch.
        self.identities[TENANT, result.identity.user_id] = result.identity
        self.assertEqual(self.sessions.current(result.session.identifier), result.identity)
        return result.session

    def _send(self, method, path, actor, *, headers=None, body=None):
        request_headers = {
            "Accept-Language": "en", "Cookie": f"__Host-qisha_session={actor.identifier}",
        }
        if method == "POST":
            request_headers.update({
                "Content-Type": "application/json", "X-CSRF-Token": actor.csrf_token,
                "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin",
            })
        request_headers.update(headers or {})
        status, response_headers, payload = self.handler(method, path, request_headers, body)
        return status, {name.lower(): value for name, value in response_headers.items()}, payload

    def _assert_role_unavailable(self):
        identity = self.identities[TENANT, SUBJECT]
        self.assertNotIn(TARGET_ROLE, self.handler.assigned_roles(identity))

    def _request_assignment(self, requester=None):
        status, _, body = self._send(
            "POST", ASSIGNMENTS, requester or self.requester,
            headers={"Idempotency-Key": synthetic_id("request")},
            body={
                "subject_user_id": SUBJECT, "role": TARGET_ROLE.value, "scope": SCOPE.copy(),
                "scope_level": "S", "valid_to": END.isoformat().replace("+00:00", "Z"),
                "reason": {"code": REASON},
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(str(UUID(body["id"])), body["id"])
        self.assertEqual(body["state"].lower(), "awaiting_decision")
        return body

    def _decide(self, action, actor, assignment_id, etag):
        return self._send(
            "POST", f"{ASSIGNMENTS}/{assignment_id}/{action}", actor,
            headers={} if etag is None else {"If-Match": etag}, body={"reason": {"code": REASON}},
        )

    def _event(self, event_type, actor, assignment_id, since):
        events = [event for event in self.audit[since:] if event.event_type == event_type]
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertIs(event.outcome, AuditOutcome.SUCCEEDED)
        self.assertEqual((event.tenant_id, event.actor_id, event.resource_id),
                         (TENANT, actor, assignment_id))
        return event

    def _approve(self, reviewer, assignment_id, etag):
        since = len(self.audit)
        status, _, body = self._decide("approve", reviewer, assignment_id, etag)
        self.assertEqual(status, 200)
        self.assertEqual((body["id"], body["state"].lower()), (assignment_id, "active"))
        event = self._event("role.granted", REVIEWER, assignment_id, since)
        self.assertEqual(body["audit_ref"], event.event_id)
        self.assertNotEqual(self._local_validator(assignment_id), etag)

    def _assert_denied_approval(self, actor, actor_id, assignment_id, etag, statuses):
        since = len(self.audit)
        status, _, _ = self._decide("approve", actor, assignment_id, etag)
        self.assertIn(status, statuses)
        self.assertFalse(any(event.event_type == "role.granted" for event in self.audit[since:]))
        self.assertTrue(any(
            event.outcome is AuditOutcome.DENIED and event.actor_id == actor_id
            and event.tenant_id == TENANT and event.reason_code
            for event in self.audit[since:]
        ))
        self._assert_role_unavailable()

    def test_org_admin_request_records_pending_assignment_without_activating_role(self):
        self._assert_role_unavailable()
        since = len(self.audit)
        assignment = self._request_assignment()
        self.assertEqual(assignment["role"], TARGET_ROLE.value)
        self.assertEqual(assignment["subject_user_id"], SUBJECT)
        self.assertEqual(assignment["scope"], SCOPE)
        self._event("role.requested", REQUESTER, assignment["id"], since)
        self.assertFalse(any(event.event_type == "role.granted" for event in self.audit[since:]))
        subject = self._step_up(self._sign_in(SUBJECT))
        attempt = self.sessions.switch_role(
            subject.identifier, TARGET_ROLE, self._proof(subject), factor_proof=self.factor
        )
        self.assertIsNot(attempt.status, session.SessionStatus.ACTIVE)
        self._assert_role_unavailable()

    def test_independent_scoped_reviewer_activates_role(self):
        assignment = self._request_assignment()
        assignment_id = assignment["id"]
        etag = self._local_validator(assignment_id)
        self._assert_role_unavailable()
        reviewer = self._step_up(self._sign_in(REVIEWER))
        for supplied, expected, code in (
            (None, 428, "precondition_required"),
            (f'"{assignment_id}:0"', 412, "precondition_failed"),
        ):
            with self.subTest(code=code):
                status, _, problem = self._decide("approve", reviewer, assignment_id, supplied)
                self.assertEqual((status, problem["code"]), (expected, code))
                self.assertEqual(self._local_validator(assignment_id), etag)
                self._assert_role_unavailable()
        self._approve(reviewer, assignment_id, etag)
        self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)

    def test_out_of_scope_reviewer_cannot_approve(self):
        assignment = self._request_assignment()
        etag = self._local_validator(assignment["id"])
        reviewer = self._step_up(self._sign_in(OTHER_REVIEWER))
        self._assert_denied_approval(reviewer, OTHER_REVIEWER, assignment["id"], etag, (403, 404))
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment["id"], etag)

    def test_requester_cannot_approve_even_after_switching_to_expert(self):
        assignment = self._request_assignment()
        etag = self._local_validator(assignment["id"])
        conflicted = self._switch_role(self._step_up(self.requester), Role.EXPERT_APPROVER)
        self._assert_denied_approval(conflicted, REQUESTER, assignment["id"], etag, (403,))
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment["id"], etag)

    def test_subject_cannot_approve_own_assignment(self):
        assignment = self._request_assignment()
        etag = self._local_validator(assignment["id"])
        conflicted = self._switch_role(self._step_up(self._sign_in(SUBJECT)), Role.EXPERT_APPROVER)
        self._assert_denied_approval(conflicted, SUBJECT, assignment["id"], etag, (403,))
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment["id"], etag)

    def test_independent_rejection_is_final_and_never_activates_role(self):
        assignment_id = self._request_assignment()["id"]
        etag = self._local_validator(assignment_id)
        reviewer = self._sign_in(REVIEWER)
        conflicted = self._switch_role(self._step_up(self.requester), Role.EXPERT_APPROVER)
        status, _, problem = self._decide("reject", conflicted, assignment_id, etag)
        self.assertEqual((status, problem["code"]), (403, "separation_of_duties"))
        status, _, problem = self._decide("reject", reviewer, assignment_id, etag)
        self.assertEqual((status, problem["code"]), (403, "reauth_required"))
        reviewer = self._step_up(reviewer)
        for supplied, expected in ((None, 428), (f'"{assignment_id}:0"', 412)):
            with self.subTest(expected=expected):
                self.assertEqual(self._decide("reject", reviewer, assignment_id, supplied)[0], expected)
                self.assertEqual(self._local_validator(assignment_id), etag)

        since = len(self.audit)
        status, _, body = self._decide("reject", reviewer, assignment_id, etag)
        self.assertEqual((status, body.get("state")), (200, "rejected"))
        self.assertIsNone(body["approved_by"])
        self.assertIsNone(body["audit_ref"])
        self._event("role.rejected", REVIEWER, assignment_id, since)
        current_etag = self._local_validator(assignment_id)
        self.assertNotEqual(current_etag, etag)
        self.assertEqual(self._decide("approve", reviewer, assignment_id, current_etag)[0], 409)
        self._assert_role_unavailable()

    def test_role_assignments_stay_in_tenant_with_overlapping_subject_and_scope(self):
        local_id = self._request_assignment()["id"]
        local_etag = self._local_validator(local_id)
        foreign_admin = self._sign_in(REQUESTER, tenant=FOREIGN_TENANT)
        foreign_id = self._request_assignment(foreign_admin)["id"]
        self.assertNotEqual(local_id, foreign_id)
        foreign_reviewer = self._step_up(self._sign_in(REVIEWER, tenant=FOREIGN_TENANT))

        path = f"{ASSIGNMENTS}?subject_user_id={SUBJECT}"
        for viewer, expected_id in ((self.requester, local_id), (foreign_reviewer, foreign_id)):
            status, _, listing = self._send("GET", path, viewer)
            self.assertEqual(status, 200)
            self.assertEqual([row["id"] for row in listing["data"]], [expected_id])

        for action in ("approve", "reject", "revoke"):
            with self.subTest(action=action):
                found, _, foreign = self._decide(action, foreign_reviewer, local_id, local_etag)
                missing, _, absent = self._decide(
                    action, foreign_reviewer, synthetic_id("missing-assignment"), local_etag
                )
                self.assertEqual((found, missing), (404, 404))
                self.assertEqual({key: value for key, value in foreign.items() if key != "request_id"},
                                 {key: value for key, value in absent.items() if key != "request_id"})

        self.assertEqual(self._local_validator(local_id), local_etag)
        self._assert_role_unavailable()

    def test_http_role_switch_rotates_session_and_refreshes_action_hints(self):
        assignment_id = self._request_assignment()["id"]
        reviewer = self._step_up(self._sign_in(REVIEWER))
        self._approve(reviewer, assignment_id, self._local_validator(assignment_id))
        switch_path = "/api/v1/session/role-switch"
        actions_path = "/api/v1/policy/my-actions"
        body = {"role": TARGET_ROLE.value}

        subject = self._sign_in(SUBJECT)
        _, before_headers, before = self._send("GET", actions_path, subject)
        self.assertEqual(before["active_role"], Role.TRAINER.value)
        self.assertEqual(before_headers["cache-control"], "no-store")
        self.assertEqual(self._send("POST", switch_path, subject, body=body)[0], 403)
        password_only = self.sessions.reauthenticate(
            subject.identifier, self.password, self._proof(subject)
        ).session
        status, _, problem = self._send("POST", switch_path, password_only, body=body)
        self.assertEqual((status, problem["code"]), (403, "reauth_required"))

        factored = self._step_up(password_only)
        status, headers, switched = self._send("POST", switch_path, factored, body=body)
        self.assertEqual((status, switched.get("active_role")), (200, TARGET_ROLE.value))
        self.assertEqual(switched["user_id"], SUBJECT)
        cookie = SimpleCookie(headers["set-cookie"])["__Host-qisha_session"]
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual(self._send("GET", actions_path, factored)[0], 401)
        active = session.IssuedSession(cookie.value, switched["csrf_token"], subject.cookie)
        status, _, after = self._send("GET", actions_path, active)
        self.assertEqual((status, after["active_role"]), (200, TARGET_ROLE.value))
        self.assertTrue(all(action["scope"] != "I" for action in after["actions"]))
        self.assertFalse(any(action["resource"] in {"R12", "R23"} for action in after["actions"]))

    def test_revocation_invalidates_next_request_with_same_session_cookie(self):
        assignment = self._request_assignment()
        assignment_id = assignment["id"]
        pending_etag = self._local_validator(assignment_id)
        reviewer = self._step_up(self._sign_in(REVIEWER))
        self._approve(reviewer, assignment_id, pending_etag)
        active_etag = self._local_validator(assignment_id)
        subject = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
        second_session = self._sign_in(SUBJECT)
        path = f"{ASSIGNMENTS}?subject_user_id={SUBJECT}"
        status, _, listing = self._send("GET", path, subject)
        self.assertEqual(status, 200)
        self.assertEqual([(row["id"], row["state"]) for row in listing["data"]],
                         [(assignment_id, "active")])
        self.assertEqual(self._send("GET", path, second_session)[0], 200)

        admin = self._step_up(self.requester)
        self.assertEqual(self._decide("revoke", admin, assignment_id, active_etag)[0], 403)
        self.revocation_authority_confirmed = False
        self.assertIn(self._decide("revoke", reviewer, assignment_id, active_etag)[0],
                      (403, 404))
        self.revocation_authority_confirmed = True
        for supplied, expected, code in (
            (None, 428, "precondition_required"),
            (pending_etag, 412, "precondition_failed"),
        ):
            with self.subTest(code=code):
                status, _, problem = self._decide("revoke", reviewer, assignment_id, supplied)
                self.assertEqual((status, problem["code"]), (expected, code))
                self.assertEqual(self._local_validator(assignment_id), active_etag)

        self.fail_revocation_audit = True
        self.assertEqual(self._decide("revoke", reviewer, assignment_id, active_etag)[0], 503)
        self.fail_revocation_audit = False
        self.assertEqual(self._local_validator(assignment_id), active_etag)
        self.assertEqual(self._send("GET", path, subject)[0], 200)
        self.assertEqual(self._send("GET", path, second_session)[0], 200)

        since = len(self.audit)
        status, _, body = self._decide("revoke", reviewer, assignment_id, active_etag)
        self.assertEqual(status, 200)
        self.assertEqual(body["state"].lower(), "revoked")
        self._event("role.revoked", REVIEWER, assignment_id, since)
        self.assertEqual(sum(event.action == "revoke_role" for event in self.audit[since:]), 2)

        for issued in (subject, second_session):
            since = len(self.audit)
            self.assertEqual(self._send("GET", path, issued)[0], 401)
            self.assertTrue(any(
                event.outcome is AuditOutcome.DENIED and event.reason_code == "unauthenticated"
                for event in self.audit[since:]
            ))
            self.assertIsNone(self.sessions.current(issued.identifier))
        self.assertEqual(self._send("GET", path, reviewer)[0], 200)
        self._assert_role_unavailable()
