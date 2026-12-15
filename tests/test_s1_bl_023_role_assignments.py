"""Synthetic L2 contracts for scoped role assignments and active sessions."""

import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.cookies import SimpleCookie
from json import dumps
from pathlib import Path
from secrets import token_urlsafe
from types import SimpleNamespace
from unittest.mock import patch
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
        self.now = NOW
        self.fail_revocation_audit = False
        self.failed_session_event = None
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
        self.bootstrap_roles = {
            (tenant, user): frozenset({role, Role.EXPERT_APPROVER})
            for tenant in (TENANT, FOREIGN_TENANT) for user, role in initial_roles.items()
        }
        reviewer_groups = {
            REVIEWER: GROUP,
            OTHER_REVIEWER: OTHER_GROUP,
            REQUESTER: GROUP,
            SUBJECT: GROUP,
        }
        self.authorities = {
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
        self.staff_assignments = tuple(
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
            clock=lambda: self.now,
            current_identity=lambda tenant, user: self.identities.get((tenant, user)),
            authenticate=self._authenticate,
            reauthenticate_identity=lambda identity, password: password == self.password,
            verify_factor=lambda identity, option, proof: proof == self.factor,
            record_event=self._record_session_audit,
            assigned_roles=lambda identity: self.handler.assigned_roles(identity),
            assigned_role_scopes=lambda identity: self.handler.assigned_role_scopes(identity),
        )
        self.ledger = RoleAssignmentLedger(run_audited, self._record_audit)
        self.addCleanup(self.ledger.close)
        self.handler = create_role_assignments_handler(
            sessions=self.sessions, clock=lambda: self.now, identities=self.identities,
            tenant_data_levels={TENANT: "L2", FOREIGN_TENANT: "L2"}, bootstrap_roles=self.bootstrap_roles,
            staff_assignments=SimpleNamespace(assignments=self._assignments),
            current_authority=lambda tenant, user: self.authorities.get((tenant, user)),
            # A-10 requires separately confirmed authority. This fixture grants
            # it only to the scoped independent reviewer under test.
            current_revocation_authority=lambda tenant, user: (
                self.authorities.get((tenant, user))
                if self.revocation_authority_confirmed and (tenant, user) == (TENANT, REVIEWER)
                else None
            ),
            reason_codes=frozenset({REASON}), ledger=self.ledger,
        )
        self.requester = self._sign_in(REQUESTER)

    def _record_session_audit(self, event):
        if event.event_type == self.failed_session_event:
            raise OSError("Synthetic session audit sink unavailable")
        self.audit.append(event)

    def _assignments(self, *, tenant_id, user_id, as_of):
        return tuple(row for row in self.staff_assignments if row.tenant_id == tenant_id
                     and (user_id is None or row.user_id == user_id))

    def _record_audit(self, event):
        if self.fail_revocation_audit and event.event_type == "role.revoked":
            raise OSError("Synthetic revocation audit sink unavailable")
        self.audit.append(event)

    def _local_validator(self, assignment_id):
        status, _, listing = self._send(
            "GET", f"{ASSIGNMENTS}?subject_user_id={SUBJECT}", self._sign_in(REQUESTER)
        )
        self.assertEqual(status, 200)
        row = next(item for item in listing["data"] if item["id"] == assignment_id)
        return f'"{row["id"]}:{row["version"]}:{row["state"]}"'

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
        self.assertEqual(self.sessions.current(result.session.identifier, allow_scoped=True),
                         result.identity)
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

    def _request_assignment(self, requester=None, *, key="request", scope=None, valid_to=END):
        status, _, body = self._send(
            "POST", ASSIGNMENTS, requester or self.requester,
            headers={"Idempotency-Key": synthetic_id(key)},
            body={
                "subject_user_id": SUBJECT, "role": TARGET_ROLE.value,
                "scope": (scope or SCOPE).copy(), "scope_level": "S",
                "valid_to": valid_to.isoformat().replace("+00:00", "Z"),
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
        status, headers, body = self._decide("approve", reviewer, assignment_id, etag)
        self.assertEqual(status, 200)
        self.assertEqual((body["id"], body["state"].lower()), (assignment_id, "active"))
        event = self._event("role.granted", REVIEWER, assignment_id, since)
        self.assertEqual(body["audit_ref"], event.event_id)
        self.assertNotEqual(headers["etag"], etag)
        self.assertEqual(headers["etag"], self._local_validator(assignment_id))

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
        self.assertEqual(cookie["path"], "/")
        self.assertFalse(cookie["domain"])
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertNotEqual(cookie.value, factored.identifier)
        self.assertNotEqual(switched["csrf_token"], factored.csrf_token)
        self.assertEqual(self._send("GET", actions_path, factored)[0], 401)
        active = session.IssuedSession(cookie.value, switched["csrf_token"], subject.cookie)
        self.assertEqual(
            self._send("POST", switch_path, active, headers={"X-CSRF-Token": factored.csrf_token},
                       body={"role": Role.TRAINER.value})[0],
            403,
        )
        status, _, after = self._send("GET", actions_path, active)
        self.assertEqual((status, after["active_role"]), (200, TARGET_ROLE.value))
        self.assertTrue(all(action["scope"] != "I" for action in after["actions"]))
        self.assertFalse(any(action["resource"] in {"R12", "R23"} for action in after["actions"]))

    def test_switched_scope_is_bound_to_one_session_without_changing_account_default(self):
        assignment_id = self._request_assignment()["id"]
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment_id,
                      self._local_validator(assignment_id))
        other_session = self._sign_in(SUBJECT)
        switched = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
        identity = self.sessions.current(switched.identifier, allow_scoped=True)
        self.assertEqual(identity, session.Identity(TENANT, SUBJECT, TARGET_ROLE, 1))
        self.assertEqual(self.identities[TENANT, SUBJECT].role, Role.TRAINER)
        self.assertEqual(self.sessions.current(other_session.identifier).role, Role.TRAINER)
        self.assertIsNone(self.sessions.current(switched.identifier))
        self.assertTrue(self.sessions.role_covers(identity, (PROGRAM, COHORT, GROUP)))
        for outside in (None, (PROGRAM, None, None), (PROGRAM, COHORT, OTHER_GROUP)):
            with self.subTest(scope=outside):
                self.assertFalse(self.sessions.role_covers(identity, outside))

        stepped_up = self._step_up(switched)
        self.assertIsNone(self.sessions.current(switched.identifier, allow_scoped=True))
        self.assertEqual(self.sessions.current(stepped_up.identifier, allow_scoped=True), identity)
        self.identities[TENANT, SUBJECT] = replace(self.identities[TENANT, SUBJECT], auth_epoch=2)
        self.assertIsNone(self.sessions.current(stepped_up.identifier, allow_scoped=True))
        self.assertIsNone(self.sessions.current(other_session.identifier))

    def test_switch_audit_failure_withholds_replacement_and_preserves_original_session(self):
        assignment_id = self._request_assignment()["id"]
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment_id,
                      self._local_validator(assignment_id))
        original = self._step_up(self._sign_in(SUBJECT))
        switch_path = "/api/v1/session/role-switch"
        self.failed_session_event = "auth.role_switched"
        since = len(self.audit)
        status, headers, body = self._send("POST", switch_path, original, body={"role": TARGET_ROLE.value})
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("set-cookie", headers)
        self.assertNotIn("csrf_token", body)
        self.assertEqual(self.sessions.current(original.identifier).role, Role.TRAINER)
        self.assertFalse(any(event.event_type == "auth.role_switched" for event in self.audit[since:]))

    def test_role_switch_does_not_publish_cookie_when_assignment_expires_during_audit(self):
        expiration = self.now + timedelta(seconds=30)
        assignment_id = self._request_assignment(valid_to=expiration)["id"]
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment_id,
                      self._local_validator(assignment_id))
        original = self._step_up(self._sign_in(SUBJECT))

        def audit_across_expiry(event):
            self._record_session_audit(event)
            if event.event_type == "auth.role_switched":
                self.now = expiration

        with patch.object(self.sessions, "_record_event", side_effect=audit_across_expiry):
            status, headers, body = self._send(
                "POST", "/api/v1/session/role-switch", original, body={"role": TARGET_ROLE.value}
            )
        self.assertEqual(status, 403)
        self.assertNotIn("set-cookie", headers)
        self.assertNotIn("csrf_token", body)
        self.assertIsNone(self.sessions.current(original.identifier))
        self.assertTrue(any(event.action == "role_switch_publish"
                            and event.outcome is AuditOutcome.DENIED for event in self.audit))
        self.assertNotIn(TARGET_ROLE, self.handler.assigned_roles(self.identities[TENANT, SUBJECT]))

    def test_expiry_invalidates_active_role_and_prevents_new_activation(self):
        expires = self.now + timedelta(seconds=30)
        assignment_id = self._request_assignment(valid_to=expires)["id"]
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment_id,
                      self._local_validator(assignment_id))
        active = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
        other_session = self._step_up(self._sign_in(SUBJECT))
        self.now = expires
        self.assertEqual(self._send("GET", ASSIGNMENTS, active)[0], 401)
        status, _, _ = self._send(
            "POST", "/api/v1/session/role-switch", other_session, body={"role": TARGET_ROLE.value}
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.sessions.current(other_session.identifier).role, Role.TRAINER)

    def test_session_is_denied_when_role_evidence_is_unavailable_or_malformed(self):
        assignment_id = self._request_assignment()["id"]
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment_id,
                      self._local_validator(assignment_id))
        for failure in (OSError("Synthetic role evidence unavailable"), {"malformed": ("program",)}):
            with self.subTest(failure=type(failure).__name__):
                issued = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
                options = ({"side_effect": failure} if isinstance(failure, Exception)
                           else {"return_value": failure})
                with patch.object(self.handler, "assigned_role_scopes", **options):
                    status, _, body = self._send("GET", ASSIGNMENTS, issued)
                self.assertEqual((status, body["code"]), (401, "unauthenticated"))
                self.assertIsNone(self.sessions.current(issued.identifier, allow_scoped=True))

    def test_session_is_denied_when_evidence_read_crosses_idle_expiry(self):
        assignment_id = self._request_assignment()["id"]
        self._approve(self._step_up(self._sign_in(REVIEWER)), assignment_id,
                      self._local_validator(assignment_id))
        issued = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
        read = self.handler.assigned_role_scopes

        def slow_read(identity):
            evidence = read(identity)
            self.now = NOW + timedelta(minutes=10)
            return evidence

        with patch.object(self.handler, "assigned_role_scopes", side_effect=slow_read):
            self.assertEqual(self._send("GET", ASSIGNMENTS, issued)[0], 401)
        self.assertIsNone(self.sessions.current(issued.identifier, allow_scoped=True))

    def test_revocation_invalidates_next_request_with_same_session_cookie(self):
        assignment = self._request_assignment()
        assignment_id = assignment["id"]
        pending_etag = self._local_validator(assignment_id)
        reviewer = self._step_up(self._sign_in(REVIEWER))
        self._approve(reviewer, assignment_id, pending_etag)
        active_etag = self._local_validator(assignment_id)
        subject = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
        unswitched = self._sign_in(SUBJECT)
        second_session = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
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
            self.assertIsNone(self.sessions.current(issued.identifier, allow_scoped=True))
        self.assertEqual(self._send("GET", path, reviewer)[0], 200)
        self.assertEqual(self._send("GET", path, unswitched)[0], 200)
        self._assert_role_unavailable()

    def test_role_revocation_enforces_committed_evidence_even_when_session_cleanup_fails(self):
        first_id = self._request_assignment(key="first-assignment")["id"]
        second_id = self._request_assignment(key="overlapping-assignment")["id"]
        reviewer = self._step_up(self._sign_in(REVIEWER))
        for assignment_id in (first_id, second_id):
            self._approve(reviewer, assignment_id, self._local_validator(assignment_id))
        switched = self._switch_role(self._step_up(self._sign_in(SUBJECT)), TARGET_ROLE)
        unrelated = self._step_up(self._sign_in(SUBJECT))
        old_tag = self._local_validator(first_id)
        with patch.object(self.sessions, "revoke_role", side_effect=OSError("Synthetic cleanup failure")):
            status, headers, body = self._decide("revoke", reviewer, first_id, old_tag)
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("etag", headers)
        self.assertEqual(self.ledger.get(TENANT, first_id)["state"], "revoked")
        self.assertEqual(self.ledger.get(TENANT, second_id)["state"], "active")
        self.assertEqual(self._send("GET", ASSIGNMENTS, switched)[0], 401)
        self.assertEqual(self._send("GET", ASSIGNMENTS, unrelated)[0], 200)
        replacement = self._switch_role(unrelated, TARGET_ROLE)
        self.assertEqual(self._send("GET", ASSIGNMENTS, replacement)[0], 200)

    def _request_with_key(self, *, key="replay", actor=None, **overrides):
        body = {
            "subject_user_id": SUBJECT, "role": TARGET_ROLE.value, "scope": SCOPE.copy(),
            "scope_level": "S", "valid_to": END.isoformat().replace("+00:00", "Z"),
            "reason": {"code": REASON},
        }
        body.update(overrides)
        headers = {} if key is None else {"Idempotency-Key": key}
        return self._send("POST", ASSIGNMENTS, actor or self.requester, headers=headers, body=body)

    def test_revoking_scoped_assignment_preserves_independent_bootstrap_session(self):
        status, _, assignment = self._request_with_key(
            key=synthetic_id("independent-bootstrap"), role=Role.EXPERT_APPROVER.value,
        )
        self.assertEqual(status, 201)
        assignment_id = assignment["id"]
        reviewer = self._step_up(self._sign_in(REVIEWER))
        self._approve(reviewer, assignment_id, self._local_validator(assignment_id))
        bootstrap = self._switch_role(self._step_up(self._sign_in(SUBJECT)), Role.EXPERT_APPROVER)
        status, _, _ = self._decide("revoke", reviewer, assignment_id, self._local_validator(assignment_id))
        self.assertEqual(status, 200)
        self.assertEqual(self.sessions.current(bootstrap.identifier).role, Role.EXPERT_APPROVER)

    def test_request_replay_is_audited_once_without_another_creation(self):
        key = synthetic_id("role-replay")
        status, headers, original = self._request_with_key(key=key)
        self.assertEqual(status, 201)
        request_tag = headers["etag"]
        status, headers, replay = self._request_with_key(key=key)
        self.assertEqual((status, replay), (201, original))
        self.assertEqual(headers["idempotent-replayed"], "true")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["etag"], request_tag)
        created = self._event("role.requested", REQUESTER, original["id"], 0)
        replayed = self._event("role.replayed", REQUESTER, original["id"], 0)
        self.assertEqual(replayed.reference, created.event_id)
        self.assertEqual(len(self.ledger.list(TENANT)), 1)

    def test_request_replay_reauthorizes_before_reporting_fingerprint_conflict(self):
        key = synthetic_id("role-replay-authorization")
        self.assertEqual(self._request_with_key(key=key)[0], 201)
        changed = {"reason": {"code": REASON, "note": "Different permitted justification"}}
        status, _, problem = self._request_with_key(key=key, **changed)
        self.assertEqual((status, problem["code"]), (409, "idempotency_key_reused"))
        self.bootstrap_roles[TENANT, REQUESTER] = frozenset({Role.EXPERT_APPROVER})
        self.assertEqual(self._request_with_key(key=key, **changed)[0], 401)
        self.assertEqual(self._request_with_key(key=key)[0], 401)
        for invalid_key in (None, "invalid-uuid"):
            status, _, problem = self._request_with_key(key=invalid_key, actor=self._sign_in(
                REQUESTER, tenant=FOREIGN_TENANT,
            ))
            self.assertEqual((status, problem["code"]), (422, "validation_failed"))
        self.assertEqual(len(self.ledger.list(TENANT)), 1)
        self.assertFalse(any(event.event_type == "role.replayed" for event in self.audit))

    def test_request_key_is_bound_to_tenant_actor_and_operation(self):
        key = synthetic_id("same-key-across-callers")
        status, _, own = self._request_with_key(key=key)
        self.assertEqual(status, 201)
        self.identities[TENANT, OTHER_REVIEWER] = replace(
            self.identities[TENANT, OTHER_REVIEWER], role=Role.ORG_ADMIN,
        )
        self.bootstrap_roles[TENANT, OTHER_REVIEWER] |= {Role.ORG_ADMIN}
        alternative = self._sign_in(OTHER_REVIEWER)
        foreign = self._sign_in(REQUESTER, tenant=FOREIGN_TENANT)
        foreign_status, foreign_headers, foreign_row = self._request_with_key(key=key, actor=foreign)
        other_status, other_headers, other_row = self._request_with_key(key=key, actor=alternative)
        self.assertEqual((foreign_status, other_status), (201, 201))
        self.assertEqual(len({own["id"], foreign_row["id"], other_row["id"]}), 3)
        self.assertNotIn("idempotent-replayed", other_headers)
        self.assertNotIn("idempotent-replayed", foreign_headers)

        row = self.ledger.get(TENANT, own["id"])
        scope = PROGRAM, COHORT, GROUP
        payload = (SUBJECT, TARGET_ROLE.value, "S", scope, None, own["valid_to"], (REASON, None))
        canonical = ("POST", ASSIGNMENTS, (), *payload)
        wrong_method = ("PUT", ASSIGNMENTS, (), *payload)
        wrong_route = ("POST", "/api/v1/grants", (), *payload)
        wrong_target = ("POST", ASSIGNMENTS, (own["id"],), *payload)
        self.assertEqual(row["request_digest"], sha256(dumps(canonical).encode("utf-8")).hexdigest())
        for unrelated in (wrong_method, wrong_route, wrong_target):
            self.assertNotEqual(row["request_digest"], sha256(dumps(unrelated).encode("utf-8")).hexdigest())

    def test_request_and_replay_audit_failures_withhold_success_without_duplicate_rows(self):
        key = synthetic_id("role-audit-failure")

        def faulty_observer(failed_event):
            def publish(event):
                if event.event_type == failed_event:
                    raise OSError("Synthetic audit sink failure")
                self._record_audit(event)
            return publish

        with patch.object(self.ledger, "_observe", faulty_observer("role.requested")):
            status, headers, problem = self._request_with_key(key=key)
        self.assertEqual((status, problem["code"]), (503, "unavailable"))
        self.assertNotIn("etag", headers)
        self.assertEqual(self.ledger.list(TENANT), [])
        status, _, assignment = self._request_with_key(key=key)
        self.assertEqual(status, 201)

        with patch.object(self.ledger, "_observe", faulty_observer("role.replayed")):
            status, headers, problem = self._request_with_key(key=key)
        self.assertEqual((status, problem["code"]), (503, "unavailable"))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertNotIn("id", problem)
        self.assertIsNotNone(self.ledger.get(TENANT, assignment["id"]))
        self._event("role.requested", REQUESTER, assignment["id"], 0)
        self.assertFalse(any(event.event_type == "role.replayed" for event in self.audit))
        self.assertTrue(any(event.event_type == "access.denied" and event.reason_code == "audit_unavailable"
                            for event in self.audit))

    def test_expired_request_key_returns_conflict_without_creating_a_new_assignment(self):
        key = synthetic_id("role-replay-expiry")
        expiry = self.now + timedelta(seconds=10)
        values = {"valid_to": expiry.isoformat().replace("+00:00", "Z")}
        self.assertEqual(self._request_with_key(key=key, **values)[0], 201)
        self.now = expiry
        status, headers, problem = self._request_with_key(key=key, **values)
        self.assertEqual((status, problem["code"]), (409, "state_conflict"))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertEqual(len(self.ledger.list(TENANT)), 1)

    def test_role_http_validation_and_signed_scoped_pagination(self):
        for key in ("first-page", "next-page"):
            self._request_assignment(key=key)
        status, headers, first = self._send("GET", f"{ASSIGNMENTS}?limit=1", self.requester)
        self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
        self.assertEqual(len(first["data"]), 1)
        cursor = first["page"]["next_cursor"]
        status, _, second = self._send("GET", f"{ASSIGNMENTS}?cursor={cursor}", self.requester)
        self.assertEqual(status, 200)
        self.assertEqual(len(second["data"]), 1)
        self.assertNotEqual(first["data"][0]["id"], second["data"][0]["id"])
        self.assertEqual(second["page"], {"has_more": False})
        foreign = self._sign_in(REQUESTER, tenant=FOREIGN_TENANT)
        self.assertEqual(self._send("GET", f"{ASSIGNMENTS}?cursor={cursor}", foreign)[0], 400)
        self.assertEqual(self._send("GET", f"{ASSIGNMENTS}?cursor={cursor}&role={TARGET_ROLE.value}",
                                    self.requester)[0], 400)
        for query in ("unknown=1", "limit=0", "limit=201", "limit=1&limit=2", "cursor=invalid"):
            self.assertEqual(self._send("GET", f"{ASSIGNMENTS}?{query}", self.requester)[0], 400)
        for invalid_headers in ({"Cookie": "x\r\ny"}, {"Cookie": "x", "cookie": "y"}, {"Origin": 7}):
            self.assertEqual(self.handler("GET", ASSIGNMENTS, invalid_headers)[0], 400)
        self.assertEqual(self._send("PATCH", ASSIGNMENTS, self.requester)[0], 404)
        self.assertEqual(self._send("POST", ASSIGNMENTS, self.requester, body=[{}])[0], 422)
        self.assertEqual(self._send("POST", f"{ASSIGNMENTS}?unknown=1", self.requester, body={})[0], 400)
        self.assertEqual(self._send("POST", ASSIGNMENTS, self.requester,
                                    headers={"X-CSRF-Token": "invalid"}, body={})[0], 403)

    def test_live_staff_withdrawal_expiry_and_incomplete_scope_hide_role_decisions(self):
        assignment = self._request_assignment()
        reviewer = self._step_up(self._sign_in(REVIEWER))
        etag = self._local_validator(assignment["id"])
        original = self.staff_assignments
        scoped = next(row for row in original if row.tenant_id == TENANT and row.user_id == REVIEWER)
        unrelated = tuple(row for row in original if row is not scoped)
        for changed in (replace(scoped, revoked_at=self.now), replace(scoped, valid_until=self.now),
                        replace(scoped, cohort_id=None, group_id=None), replace(scoped, group_id=None),
                        replace(scoped, group_id=OTHER_GROUP), object()):
            with self.subTest(evidence=changed):
                self.staff_assignments = (*unrelated, changed)
                status, _, problem = self._decide("approve", reviewer, assignment["id"], etag)
                self.assertEqual((status, problem["code"]), (404, "not_found"))
                self.assertEqual(self._send("GET", ASSIGNMENTS, reviewer)[2]["data"], [])
        self.staff_assignments = original
        self._approve(reviewer, assignment["id"], etag)

    def test_live_delegation_withdrawal_expiry_and_malformed_evidence_hide_role_decisions(self):
        assignment = self._request_assignment()
        reviewer = self._step_up(self._sign_in(REVIEWER))
        etag = self._local_validator(assignment["id"])
        key = TENANT, REVIEWER
        original = self.authorities[key]
        for authority in (None, replace(original, revoked_at=self.now),
                          replace(original, valid_until=self.now), replace(original, auth_epoch=2),
                          replace(original, auth_epoch=True), replace(original, scope=object())):
            with self.subTest(authority=authority):
                self.authorities[key] = authority
                status, _, problem = self._decide("approve", reviewer, assignment["id"], etag)
                self.assertEqual((status, problem["code"]), (404, "not_found"))
        self.authorities[key] = original
        with patch.object(self.handler, "_authority", side_effect=OSError("Synthetic evidence failure")):
            self.assertEqual(self._decide("approve", reviewer, assignment["id"], etag)[0], 404)
        self.identities[key] = replace(self.identities[key], auth_epoch=2)
        self.assertEqual(self._decide("approve", reviewer, assignment["id"], etag)[0], 401)

    def test_pending_role_creation_is_201_and_never_implicitly_grants_access(self):
        self.authorities[TENANT, REVIEWER] = None
        key = synthetic_id("pending-role-request")
        status, headers, pending = self._request_with_key(key=key)
        self.assertEqual((status, pending["state"]), (201, "pending_approver"))
        self.assertEqual(headers["etag"], self._local_validator(pending["id"]))
        event = self._event("role.requested", REQUESTER, pending["id"], 0)
        escalation = self._event("escalation.raised", REQUESTER, pending["id"], 0)
        self.assertEqual(escalation.reference, event.event_id)
        self._assert_role_unavailable()
        self.assertEqual(self._decide("approve", self._step_up(self._sign_in(REVIEWER)),
                                      pending["id"], headers["etag"])[0], 404)

    def test_role_decisions_roll_back_when_audit_or_request_evidence_fails(self):
        assignment = self._request_assignment()
        reviewer = self._step_up(self._sign_in(REVIEWER))
        assignment_id = assignment["id"]
        etag = self._local_validator(assignment_id)
        with patch.object(self.ledger, "has_event", return_value=False):
            self.assertEqual(self._decide("approve", reviewer, assignment_id, etag)[0], 403)

        for action, kind in (("approve", "role.granted"), ("reject", "role.rejected")):
            def observe(event):
                if event.event_type == kind:
                    raise OSError("Synthetic decision audit failure")
                self._record_audit(event)

            with self.subTest(action=action), patch.object(self.ledger, "_observe", observe):
                status, headers, problem = self._decide(action, reviewer, assignment_id, etag)
                self.assertEqual((status, problem["code"]), (503, "unavailable"))
                self.assertNotIn("etag", headers)
                self.assertEqual(self.ledger.get(TENANT, assignment_id)["version"], 1)
                self.assertEqual(self._local_validator(assignment_id), etag)
                self.assertFalse(any(event.event_type == kind for event in self.audit))

        self._approve(reviewer, assignment_id, etag)

    def test_role_decision_revalidates_withdrawn_evidence_before_commit(self):
        assignment = self._request_assignment()
        reviewer = self._step_up(self._sign_in(REVIEWER))
        assignment_id = assignment["id"]
        etag = self._local_validator(assignment_id)
        approval = []

        def withdraw_on_audit(event):
            if event.event_type == "role.granted":
                approval.append(event)
                self.authorities[TENANT, REVIEWER] = None
            else:
                self._record_audit(event)

        with patch.object(self.ledger, "_observe", withdraw_on_audit):
            status, headers, problem = self._decide("approve", reviewer, assignment_id, etag)
        self.assertEqual((status, problem["code"]), (503, "unavailable"))
        self.assertNotIn("etag", headers)
        self.assertEqual(len(approval), 1)
        self.assertFalse(self.ledger.has_event(TENANT, approval[0].event_id,
                                               assignment_id, "role.granted", REVIEWER))
        self.assertEqual(self.ledger.get(TENANT, assignment_id)["version"], 1)
        self._assert_role_unavailable()

    def test_denial_audit_failure_preserves_uniform_hidden_response(self):
        assignment = self._request_assignment()
        reviewer = self._step_up(self._sign_in(REVIEWER, tenant=FOREIGN_TENANT))
        fake_id = synthetic_id("absent-role-assignment")
        with patch.object(self.ledger, "_observe", side_effect=OSError("Synthetic denial audit failure")):
            hidden = self._decide("approve", reviewer, assignment["id"], '"role-version"')
            absent = self._decide("approve", reviewer, fake_id, '"role-version"')
        self.assertEqual((hidden[0], hidden[1]), (404, absent[1]))
        for response in (hidden, absent):
            response[2].pop("request_id")
        self.assertEqual(hidden[2], absent[2])

    def test_scoped_expert_role_and_staff_authority_must_intersect(self):
        self.bootstrap_roles[TENANT, SUBJECT] = frozenset({Role.TRAINER})
        status, headers, first = self._request_with_key(
            key=synthetic_id("scoped-expert"), role=Role.EXPERT_APPROVER.value,
        )
        self.assertEqual(status, 201)
        reviewer = self._step_up(self._sign_in(REVIEWER))
        self._approve(reviewer, first["id"], headers["etag"])
        expert = self._switch_role(self._step_up(self._sign_in(SUBJECT)), Role.EXPERT_APPROVER)
        self.staff_assignments = tuple(
            replace(row, group_id=OTHER_GROUP) if (row.tenant_id, row.user_id) == (TENANT, SUBJECT)
            else row for row in self.staff_assignments
        )
        own_authority = self.authorities[TENANT, SUBJECT]
        self.authorities[TENANT, SUBJECT] = replace(
            own_authority, scope=AuthorityScope(institution_wide=False, scope_refs=frozenset({OTHER_GROUP})),
        )
        status, headers, second = self._request_with_key(
            key=synthetic_id("outside-expert-role"), subject_user_id=OTHER_REVIEWER,
            scope={**SCOPE, "group_id": OTHER_GROUP},
        )
        self.assertEqual(status, 201)
        self.assertEqual(second["state"], "pending_approver")
        self.assertEqual(self._decide("approve", expert, second["id"], headers["etag"])[0], 404)
        self.assertEqual([row["id"] for row in self._send("GET", ASSIGNMENTS, expert)[2]["data"]],
                         [first["id"]])
