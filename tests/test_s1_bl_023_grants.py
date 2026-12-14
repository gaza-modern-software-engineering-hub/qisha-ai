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
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch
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
REQUEST_KEY = synthetic_id("request-key")


class GrantContractTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.audit = []
        self.fail_approval_audit = False
        self.fail_audit_events = set()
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
            (TENANT_B, REQUESTER, Role.ORG_ADMIN),
            (TENANT_B, TRAINER, Role.TRAINER),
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
        assignment_rows.append((TENANT_B, TRAINER, GROUP, "trainer"))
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
        if event.event_type in self.fail_audit_events:
            raise OSError("Synthetic audit sink unavailable")
        self.audit.append(event)

    def assignments(self, *, tenant_id, user_id, as_of):
        return tuple(row for row in self.staff_assignments
                     if (row.tenant_id, row.user_id) == (tenant_id, user_id))

    def _current_authority(self, tenant, user):
        return self.authorities.get((tenant, user))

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
                staff_assignments=self,
                current_authority=lambda tenant, user: self._current_authority(tenant, user),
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

    def _request_grant(self, *, actor=None, key=REQUEST_KEY, changes=None):
        body = {
            "grant_type": "TEACH", "grantee_user_id": TRAINER, "scope": SCOPE.copy(),
            "valid_from": START.isoformat().replace("+00:00", "Z"),
            "valid_to": END.isoformat().replace("+00:00", "Z"), "reason": {"code": REASON},
        }
        body.update(changes or {})
        headers = {"Idempotency-Key": key} if key is not None else {}
        return self._send("POST", GRANTS, actor or self.requester, headers=headers, body=body)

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
        status, receipt_headers, receipt = isolated._request_grant()
        self.assertEqual((status, receipt["state"]), (202, "PENDING_APPROVER"))
        self.assertNotIn("idempotent-replayed", receipt_headers)
        status, replay_headers, replay = isolated._request_grant()
        self.assertEqual((status, replay["id"], replay["state"]),
                         (202, receipt["id"], "PENDING_APPROVER"))
        self.assertEqual(replay_headers.get("idempotent-replayed"), "true")
        self.assertEqual(replay_headers.get("cache-control"), "no-store")
        for event_type in ("grant.requested", "escalation.raised", "grant.replayed"):
            isolated._event(event_type, REQUESTER, receipt["id"], 0)
        self.assertIsNone(replay["audit_ref"])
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
        event = self._event("grant.rejected", APPROVER, grant_id, since)
        row = self.handler._ledger.get(TENANT_A, grant_id)
        self.assertEqual((row["rejection_ref"], row["request_ref"]), (event.event_id, event.reference))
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
            ("DELEGATED_REVIEW", MANAGER, Role.TRAINING_MANAGER, "REVIEW_DECISION"),
            ("EXPORT", ME, Role.ME_OFFICER, "AGGREGATE_EXPORT"),
        )
        for grant_type, subject, role, purpose in cases:
            with self.subTest(grant_type=grant_type, role=role):
                since = len(self.audit)
                status, _, grant = self._request_grant(
                    key=synthetic_id(f"{grant_type}-{subject}"),
                    changes={"grant_type": grant_type, "grantee_user_id": subject},
                )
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
                result_path = f"/api/v1/calculation-runs/{RUN}/individual-results"
                read_status, _, result = self._send("GET", result_path, grantee)
                self.assertIn(read_status, (403, 404))
                self.assertNotIn("data", result)
                since = len(self.audit)
                status, _, revoked = self._decide("revoke", reviewer, grant["id"], headers["etag"])
                self.assertEqual((status, revoked["state"]), (200, "REVOKED"))
                revoke_event = self._event("grant.revoked", APPROVER, grant["id"], since)
                row = self.handler._ledger.get(TENANT_A, grant["id"])
                self.assertEqual(row["revocation_ref"], revoke_event.event_id)
                self.assertEqual(revoke_event.reference, active["audit_ref"])

    def test_grant_request_cannot_change_type_or_purpose_or_widen_a_role(self):
        quality = {"grant_type": "QUALITY", "grantee_user_id": ME}
        self.assertEqual(self._request_grant(changes=quality)[0], 201)
        self.assertEqual(self._request_grant(changes={**quality, "grant_type": "EXPORT"})[0], 409)
        cases = (
            ({"grant_type": "QUALITY", "grantee_user_id": TRAINER}, 403, "forbidden"),
            ({"grant_type": "EXPORT", "grantee_user_id": REQUESTER}, 403, "forbidden"),
            ({"grant_type": "SENSITIVE_ROLE", "grantee_user_id": ME}, 403, "forbidden"),
            ({**quality, "purpose_code": "AGGREGATE_EXPORT"}, 422, "validation_failed"),
        )
        for changes, expected, code in cases:
            with self.subTest(changes=changes):
                status, _, body = self._request_grant(key=synthetic_id(str(changes)), changes=changes)
                self.assertEqual((status, body["code"]), (expected, code))

    def test_request_audit_failure_leaves_no_grant_or_consumed_key(self):
        self.fail_audit_events.add("grant.requested")
        since = len(self.audit)
        status, _, body = self._request_grant()
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self._assert_denial_audited(since, REQUESTER)
        self.assertEqual(self._send("GET", GRANTS, self.requester)[2]["data"], [])
        self.fail_audit_events.clear()
        status, headers, grant = self._request_grant()
        self.assertEqual(status, 201)
        self.assertNotIn("idempotent-replayed", headers)
        self._event("grant.requested", REQUESTER, grant["id"], since)

    def test_rejection_audit_failure_preserves_awaiting_grant(self):
        etag, pending = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self.fail_audit_events.add("grant.rejected")
        since = len(self.audit)
        status, _, body = self._decide("reject", reviewer, pending["id"], etag)
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self._assert_denial_audited(since, APPROVER)
        self._assert_grant_unchanged(etag, pending)
        self.assertIsNone(self.handler._ledger.get(TENANT_A, pending["id"])["rejection_ref"])

    def test_review_grantee_cannot_act_as_the_independent_approver(self):
        self.authorities[TENANT_A, REVIEW_GRANTEE] = replace(
            self.authorities[TENANT_A, APPROVER], user_id=REVIEW_GRANTEE,
        )
        self.staff_assignments += tuple(replace(row, user_id=REVIEW_GRANTEE)
                                        for row in self.staff_assignments if row.user_id == APPROVER)
        reviewer = self._as_expert(TENANT_A, REVIEW_GRANTEE)
        del self.authorities[TENANT_A, APPROVER]
        status, _, pending = self._request_grant(changes={
            "grant_type": "REVIEW", "grantee_user_id": REVIEW_GRANTEE,
        })
        self.assertEqual((status, pending["state"]), (202, "PENDING_APPROVER"))
        etag, _ = self._get_grant(pending["id"], reviewer)
        status, _, problem = self._decide("approve", reviewer, pending["id"], etag)
        self.assertEqual((status, problem["code"]), (403, "separation_of_duties"))

    def test_advanced_grant_approval_and_replay_respect_grantee_role_withdrawal(self):
        changes = {"grant_type": "EXPORT", "grantee_user_id": ME}
        status, _, grant = self._request_grant(changes=changes)
        self.assertEqual(status, 201)
        etag, pending = self._get_grant(grant["id"])
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self.assigned_roles[TENANT_A, ME] = frozenset()
        since = len(self.audit)
        status, _, problem = self._decide("approve", reviewer, grant["id"], etag)
        self.assertEqual((status, problem["code"]), (403, "forbidden"))
        self._assert_denial_audited(since, APPROVER)
        self._assert_grant_unchanged(etag, pending)
        self.assertEqual(self._request_grant(changes=changes)[0], 403)

    def test_advanced_grant_expires_without_replaying_or_reissuing(self):
        cutoff = self.now + timedelta(seconds=2)
        changes = {"grant_type": "QUALITY", "grantee_user_id": ME,
                   "valid_to": cutoff.isoformat().replace("+00:00", "Z")}
        status, _, pending = self._request_grant(changes=changes)
        self.assertEqual(status, 201)
        etag, _ = self._get_grant(pending["id"])
        reviewer = self._as_expert(TENANT_A, APPROVER)
        _, _, active = self._decide("approve", reviewer, pending["id"], etag)
        self.assertEqual(active["state"], "ACTIVE")
        self.now = cutoff
        expired_etag, expired = self._get_grant(pending["id"])
        self.assertEqual(expired["state"], "EXPIRED")
        self.assertEqual(self._decide("revoke", reviewer, pending["id"], expired_etag)[0], 409)
        status, headers, problem = self._request_grant(changes=changes)
        self.assertEqual((status, problem["code"]), (409, "state_conflict"))
        self.assertNotIn("idempotent-replayed", headers)

    def test_result_is_withheld_when_assignment_expires_during_audit(self):
        etag, grant = self._reviewable_grant()
        self._approve(self._as_expert(TENANT_A, APPROVER), grant["id"], etag)
        cutoff = self.now + timedelta(seconds=1)
        self.staff_assignments = tuple(
            replace(row, valid_until=cutoff) if row.user_id == TRAINER else row
            for row in self.staff_assignments
        )
        attempts = []

        def observe(event):
            if event.event_type == "result.individual_viewed":
                attempts.append(event)
                self.now = cutoff
            else:
                self._record_audit(event)

        with patch.object(self.handler._ledger, "_observe", observe):
            since = len(self.audit)
            status, _, problem = self._read_results()
        self.assertEqual((status, problem["code"]), (404, "not_found"))
        self.assertNotIn("data", problem)
        self._assert_denial_audited(since, TRAINER)
        self.assertEqual(len(attempts), 1)
        self.assertFalse(self.handler._ledger.has_event(
            TENANT_A, attempts[0].event_id, RUN, "result.individual_viewed", TRAINER,
        ))

    def test_missing_approval_event_blocks_access_and_revocation(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self._approve(reviewer, grant["id"], etag)
        active_etag, active = self._get_grant(grant["id"])
        read_event = self.handler._ledger.has_event

        def without_approval(tenant, reference, grant_id, event_type, actor):
            if event_type == "grant.approved":
                return False
            return read_event(tenant, reference, grant_id, event_type, actor)

        with patch.object(self.handler._ledger, "has_event", without_approval):
            self._assert_forbidden_results()
            since = len(self.audit)
            status, _, problem = self._decide("revoke", reviewer, grant["id"], active_etag)
            self.assertEqual((status, problem["code"]), (403, "forbidden"))
            self._assert_denial_audited(since, APPROVER)
            self.assertFalse(any(event.event_type == "grant.revoked" for event in self.audit[since:]))
            self._assert_grant_unchanged(active_etag, active)

    def test_scoped_role_bounds_teach_reads_even_with_staff_and_grants_for_both_groups(self):
        for scope, reviewer_id in ((SCOPE, APPROVER), (OTHER_SCOPE, OTHER_APPROVER)):
            status, _, pending = self._request_grant(
                key=synthetic_id(scope["group_id"]), changes={"scope": scope},
            )
            self.assertEqual(status, 201)
            etag, _ = self._get_grant(pending["id"])
            reviewer = self._as_expert(TENANT_A, reviewer_id)
            status, _, active = self._decide("approve", reviewer, pending["id"], etag)
            self.assertEqual((status, active["state"], active["approved_by"]), (200, "ACTIVE", reviewer_id))
        self.assertEqual(self._read_results(RUN)[0], 200)
        self.assertEqual(self._read_results(OTHER_RUN)[0], 200)

        current_scopes = {"trainer-assignment": (PROGRAM, COHORT, GROUP)}
        with patch.object(self.sessions, "_assigned_role_scopes", lambda identity: current_scopes):
            self.trainer = self._sign_in(TENANT_A, TRAINER)
            self.assertEqual(self._read_results(RUN)[0], 200)
            status, _, problem = self._read_results(OTHER_RUN)
            self.assertEqual((status, problem["code"]), (404, "not_found"))
            self.assertNotIn("data", problem)
            current_scopes.clear()
            self.assertEqual(self._read_results(RUN)[0], 401)

    def test_requester_in_expert_role_needs_current_authority_to_read_grant_metadata(self):
        etag, grant = self._reviewable_grant()
        expert = self._as_expert(TENANT_A, REQUESTER)
        del self.authorities[TENANT_A, REQUESTER]
        status, _, listing = self._send("GET", GRANTS, expert)
        self.assertEqual((status, listing["data"]), (200, []))
        self.assertEqual(self._send("GET", f"{GRANTS}/{grant['id']}", expert)[0], 404)
        status, _, problem = self._decide("approve", expert, grant["id"], etag)
        self.assertEqual((status, problem["code"]), (403, "separation_of_duties"))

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

    def test_idempotency_key_requires_uuid_and_binds_normalized_request(self):
        for key in (None, "", "not-a-uuid"):
            with self.subTest(key=key):
                status, headers, body = self._request_grant(key=key)
                self.assertEqual((status, body["code"]), (422, "validation_failed"))
                self.assertNotIn("idempotent-replayed", headers)
        self.assertFalse(any(event.event_type == "grant.requested" for event in self.audit))

        since = len(self.audit)
        status, _, grant = self._request_grant()
        self.assertEqual(status, 201)
        grant_id = grant["id"]
        normalized = {"grantee_user_id": TRAINER.upper(), "scope": {
            name: value.upper() for name, value in reversed(tuple(SCOPE.items()))
        }}
        status, headers, replay = self._request_grant(key=REQUEST_KEY.upper(), changes=normalized)
        self.assertEqual((status, replay["id"]), (201, grant_id))
        self.assertEqual(headers.get("idempotent-replayed"), "true")
        self.assertEqual(headers.get("cache-control"), "no-store")
        self._event("grant.requested", REQUESTER, grant_id, since)
        self._event("grant.replayed", REQUESTER, grant_id, since)

        status, headers, body = self._request_grant(changes={"scope": OTHER_SCOPE})
        self.assertEqual((status, body["code"]), (409, "idempotency_key_reused"))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertNotIn(grant_id, repr(body))
        self._event("grant.requested", REQUESTER, grant_id, since)
        self._event("grant.replayed", REQUESTER, grant_id, since)

    def test_idempotency_isolated_by_tenant_with_colliding_local_ids(self):
        other_requester = self._sign_in(TENANT_B, REQUESTER)
        first_status, _, first = self._request_grant()
        second_status, _, second = self._request_grant(actor=other_requester)
        self.assertEqual((first_status, second_status), (201, 201))
        self.assertNotEqual(first["id"], second["id"])
        status, headers, replay = self._request_grant(actor=other_requester)
        self.assertEqual((status, replay["id"]), (201, second["id"]))
        self.assertEqual(headers.get("idempotent-replayed"), "true")
        created = [(event.tenant_id, event.actor_id, event.resource_id)
                   for event in self.audit if event.event_type == "grant.requested"]
        self.assertEqual(created, [(TENANT_A, REQUESTER, first["id"]),
                                   (TENANT_B, REQUESTER, second["id"])])

    def test_replay_requires_current_requester_authorization(self):
        status, _, grant = self._request_grant()
        self.assertEqual(status, 201)
        self.assigned_roles[TENANT_A, REQUESTER] = frozenset()

        status, headers, body = self._request_grant()
        self.assertEqual((status, body["code"]), (401, "unauthenticated"))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertNotIn(grant["id"], repr(body))
        self._event("grant.requested", REQUESTER, grant["id"], 0)
        self.assertFalse(any(event.event_type == "grant.replayed" for event in self.audit))

    def test_expired_grant_denies_same_key_replay_and_protected_access(self):
        cutoff = NOW + timedelta(seconds=5)
        changes = {"valid_to": cutoff.isoformat().replace("+00:00", "Z")}
        status, _, grant = self._request_grant(changes=changes)
        self.assertEqual(status, 201)
        etag, _ = self._get_grant(grant["id"])
        self._approve(self._as_expert(TENANT_A, APPROVER), grant["id"], etag)
        self.assertEqual(self._read_results()[0], 200)

        self.now = cutoff
        status, headers, body = self._request_grant(changes=changes)
        self.assertEqual((status, body["code"]), (409, "state_conflict"))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertNotIn(grant["id"], repr(body))
        self.assertEqual(self._get_grant(grant["id"])[1]["state"], "EXPIRED")
        self._event("grant.requested", REQUESTER, grant["id"], 0)
        self._assert_forbidden_results()

    def test_staff_assignment_withdrawal_and_expiry_deny_next_same_session_read(self):
        for field in ("revoked_at", "valid_until"):
            with self.subTest(field=field):
                case = type(self)(self._testMethodName)
                self.addCleanup(case.doCleanups)
                case.setUp()
                etag, grant = case._reviewable_grant()
                case._approve(case._as_expert(TENANT_A, APPROVER), grant["id"], etag)
                self.assertEqual(case._read_results()[0], 200)

                case.now += timedelta(seconds=1)
                case.staff_assignments = tuple(
                    replace(row, **{field: case.now})
                    if (row.tenant_id, row.user_id, row.duty, row.group_id)
                    == (TENANT_A, TRAINER, "trainer", GROUP) else row
                    for row in case.staff_assignments
                )
                self.assertIsNotNone(case.sessions.current(case.trainer.identifier))
                since = len(case.audit)
                status, _, body = case._read_results()
                self.assertEqual((status, body["code"]), (404, "not_found"))
                self.assertNotIn("data", body)
                self.assertNotIn(RAW_MARKER, repr(body))
                case._assert_denial_audited(since, TRAINER)
                self.assertEqual(case._get_grant(grant["id"])[1]["state"], "ACTIVE")

    def test_approval_rechecks_authority_lifetime_and_scope(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        authority = self.authorities[TENANT_A, APPROVER]
        assignments = self.staff_assignments
        cases = (
            ("missing authority", None, assignments),
            ("expired authority", replace(authority, valid_until=self.now), assignments),
            ("revoked authority", replace(authority, revoked_at=self.now), assignments),
            ("missing cohort", authority, tuple(
                replace(row, cohort_id=None) if row.user_id == APPROVER else row
                for row in assignments
            )),
            ("missing group", authority, tuple(
                replace(row, group_id=None) if row.user_id == APPROVER else row
                for row in assignments
            )),
        )
        for label, delegation, current_assignments in cases:
            with self.subTest(label=label):
                self.authorities[TENANT_A, APPROVER] = delegation
                self.staff_assignments = current_assignments
                since = len(self.audit)
                status, headers, body = self._decide("approve", reviewer, grant["id"], etag)
                self.assertEqual((status, body["code"]), (404, "not_found"))
                self.assertNotIn("etag", headers)
                self.assertEqual(self._get_grant(grant["id"])[1]["state"], "PENDING_APPROVER")
                self._assert_denial_audited(since, APPROVER)
                self.assertFalse(any(event.event_type == "grant.approved"
                                     for event in self.audit[since:]))
        self.authorities[TENANT_A, APPROVER] = authority
        self.staff_assignments = assignments
        self._assert_grant_unchanged(etag, grant)

    def test_losing_reviewer_escalates_once_per_observed_pending_period(self):
        _, grant = self._reviewable_grant()
        grant_id = grant["id"]
        requested = self._event("grant.requested", REQUESTER, grant_id, 0)
        authority = self.authorities[TENANT_A, APPROVER]
        reviewer = self._as_expert(TENANT_A, APPROVER)

        for field in ("revoked_at", "valid_until"):
            with self.subTest(field=field):
                self.authorities[TENANT_A, APPROVER] = replace(authority, **{field: self.now})
                since = len(self.audit)
                if field == "revoked_at":
                    _, first = self._get_grant(grant_id)
                    self.assertEqual(first["state"], "PENDING_APPROVER")
                else:
                    status, _, first = self._request_grant()
                    self.assertEqual((status, first["id"], first["state"]),
                                     (202, grant_id, "PENDING_APPROVER"))

                pending_etag, pending = self._get_grant(grant_id)
                self.assertEqual(pending["state"], "PENDING_APPROVER")
                self.assertIsNone(pending["audit_ref"])
                status, _, listed = self._send("GET", f"{GRANTS}?state=PENDING_APPROVER", self.requester)
                self.assertEqual((status, [row["id"] for row in listed["data"]]), (200, [grant_id]))
                status, headers, replay = self._request_grant()
                self.assertEqual((status, replay["id"], replay["state"]), (202, grant_id, "PENDING_APPROVER"))
                self.assertEqual(headers["idempotent-replayed"], "true")
                self.assertEqual(self._decide("approve", reviewer, grant_id, pending_etag)[0], 404)
                self._assert_forbidden_results()
                escalation = self._event("escalation.raised", REQUESTER, grant_id, since)
                self.assertEqual(escalation.reference, requested.event_id)

                self.authorities[TENANT_A, APPROVER] = authority
                restored_etag, restored = self._get_grant(grant_id)
                self.assertEqual(restored["state"], "AWAITING_DECISION")
                self.assertNotEqual(restored_etag, pending_etag)
                self.assertIsNone(restored["audit_ref"])
                self._assert_forbidden_results()

        self.authorities[TENANT_A, APPROVER] = authority
        etag, _ = self._get_grant(grant_id)
        self._approve(reviewer, grant_id, etag)
        self.assertEqual(self._read_results()[0], 200)

    def test_failed_escalation_withholds_new_pending_state_and_can_retry(self):
        _, grant = self._reviewable_grant()
        grant_id = grant["id"]
        del self.authorities[TENANT_A, APPROVER]
        self.fail_audit_events.add("escalation.raised")
        status, _, body = self._send("GET", f"{GRANTS}/{grant_id}", self.requester)
        self.assertEqual((status, body.get("code")), (503, "unavailable"))
        self.assertNotIn("state", body)
        self._assert_forbidden_results()

        self.fail_audit_events.clear()
        self.assertEqual(self._get_grant(grant_id)[1]["state"], "PENDING_APPROVER")
        self.assertEqual(self._request_grant()[0], 202)
        self._event("escalation.raised", REQUESTER, grant_id, 0)

    def test_unavailable_or_malformed_authority_cannot_approve(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        authority = self.authorities[TENANT_A, APPROVER]
        cases = (
            {"side_effect": OSError("Synthetic authority reader unavailable")},
            {"return_value": object()},
            {"return_value": replace(authority, auth_epoch=True)},
        )
        for options in cases:
            with self.subTest(options=tuple(options)), patch.object(self, "_current_authority", **options):
                since = len(self.audit)
                status, _, body = self._decide("approve", reviewer, grant["id"], etag)
                self.assertEqual((status, body["code"]), (404, "not_found"))
                self._assert_denial_audited(since, APPROVER)
                self.assertEqual(self._get_grant(grant["id"])[1]["state"], "PENDING_APPROVER")
                self._assert_forbidden_results()
        self._assert_grant_unchanged(etag, grant)

    def test_unavailable_or_malformed_assignments_cannot_authorize_access(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        with patch.object(self, "assignments", side_effect=OSError("Synthetic assignment reader unavailable")):
            self.assertEqual(self._decide("approve", reviewer, grant["id"], etag)[0], 404)
            self.assertEqual(self._get_grant(grant["id"])[1]["state"], "PENDING_APPROVER")

        etag, _ = self._get_grant(grant["id"])
        self._approve(reviewer, grant["id"], etag)
        self.assertEqual(self._read_results()[0], 200)
        rows = self.assignments(tenant_id=TENANT_A, user_id=TRAINER, as_of=self.now)
        cases = (
            {"side_effect": OSError("Synthetic assignment reader unavailable")},
            {"return_value": None},
            {"return_value": (*rows, replace(rows[0], valid_until="invalid"))},
        )
        for options in cases:
            with self.subTest(options=tuple(options)), patch.object(self, "assignments", **options):
                since = len(self.audit)
                status, _, body = self._read_results()
                self.assertEqual((status, body["code"]), (404, "not_found"))
                self.assertNotIn("data", body)
                self._assert_denial_audited(since, TRAINER)
        self.assertEqual(self._read_results()[0], 200)

    def test_approval_checks_authority_at_completion_of_assignment_read(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        cutoff = self.now + timedelta(seconds=1)
        self.authorities[TENANT_A, APPROVER] = replace(
            self.authorities[TENANT_A, APPROVER], valid_until=cutoff
        )
        read_assignments = self.assignments

        def read_at_cutoff(*, tenant_id, user_id, as_of):
            rows = read_assignments(tenant_id=tenant_id, user_id=user_id, as_of=as_of)
            if (tenant_id, user_id) == (TENANT_A, APPROVER):
                self.now = cutoff
            return rows

        self.assignments = read_at_cutoff
        since = len(self.audit)
        status, _, body = self._decide("approve", reviewer, grant["id"], etag)
        self.assertEqual((status, body["code"]), (404, "not_found"))
        self._assert_denial_audited(since, APPROVER)
        self.assertEqual(self._get_grant(grant["id"])[1]["state"], "PENDING_APPROVER")
        self.assertFalse(any(event.event_type == "grant.approved" for event in self.audit[since:]))

    def test_approval_requires_step_up_current_etag_reason_and_csrf(self):
        etag, grant = self._reviewable_grant()
        path = f"{GRANTS}/{grant['id']}/approve"
        without_step_up = self._sign_in(TENANT_A, APPROVER)
        since = len(self.audit)
        status, _, body = self._decide("approve", without_step_up, grant["id"], etag)
        self.assertEqual((status, body["code"]), (403, "reauth_required"))
        self._assert_denial_audited(since, APPROVER)

        reviewer = self._step_up(without_step_up)
        reason = {"reason": {"code": REASON}}
        cases = (
            ("missing ETag", {}, reason, 428, "precondition_required"),
            ("stale ETag", {"If-Match": '"old"'}, reason, 412, "precondition_failed"),
            ("missing reason", {"If-Match": etag}, {}, 422, "validation_failed"),
            ("invalid reason", {"If-Match": etag}, {"reason": {"code": "unknown"}},
             422, "validation_failed"),
            ("invalid CSRF", {"If-Match": etag, "X-CSRF-Token": "invalid"}, reason,
             403, "csrf_rejected"),
        )
        for label, headers, request_body, expected_status, code in cases:
            with self.subTest(label=label):
                since = len(self.audit)
                status, result_headers, body = self._send(
                    "POST", path, reviewer, headers=headers, body=request_body
                )
                self.assertEqual((status, body["code"]), (expected_status, code))
                self.assertNotIn("etag", result_headers)
                self._assert_denial_audited(since, APPROVER)
                self._assert_grant_unchanged(etag, grant)
        self.assertFalse(any(event.event_type == "grant.approved" for event in self.audit))

    def test_cross_tenant_grant_reads_and_decisions_are_concealed(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_B, FOREIGN_APPROVER)
        for action in ("read", "approve", "revoke"):
            with self.subTest(action=action):
                since = len(self.audit)
                if action == "read":
                    status, headers, body = self._send("GET", f"{GRANTS}/{grant['id']}", reviewer)
                else:
                    status, headers, body = self._decide(action, reviewer, grant["id"], etag)
                self.assertEqual((status, body["code"]), (404, "not_found"))
                self.assertNotIn("etag", headers)
                self.assertNotIn(grant["id"], repr(body))
                self._assert_denial_audited(since, FOREIGN_APPROVER, TENANT_B)
        self._assert_grant_unchanged(etag, grant)

    def test_revocation_requires_explicit_current_authority(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self._approve(reviewer, grant["id"], etag)
        etag, active = self._get_grant(grant["id"])
        other = self._as_expert(TENANT_A, OTHER_APPROVER)
        self.authorities[TENANT_A, OTHER_APPROVER] = replace(
            self.authorities[TENANT_A, OTHER_APPROVER], scope=AuthorityScope(
                institution_wide=False, scope_refs=frozenset({GROUP})
            )
        )
        self.staff_assignments = tuple(
            replace(row, group_id=GROUP) if row.user_id == OTHER_APPROVER else row
            for row in self.staff_assignments
        )
        self.assertEqual(self._get_grant(grant["id"], other)[1]["state"], "ACTIVE")
        since = len(self.audit)
        status, _, body = self._decide("revoke", other, grant["id"], etag)
        self.assertIn((status, body["code"]), {(403, "forbidden"), (404, "not_found")})
        self._assert_denial_audited(since, OTHER_APPROVER)
        self._assert_grant_unchanged(etag, active)

    def test_revocation_audit_failure_preserves_active_grant(self):
        etag, grant = self._reviewable_grant()
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self._approve(reviewer, grant["id"], etag)
        etag, active = self._get_grant(grant["id"])
        since = len(self.audit)
        self.fail_audit_events.add("grant.revoked")

        status, _, body = self._decide("revoke", reviewer, grant["id"], etag)
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("Synthetic audit sink unavailable", repr(body))
        self._assert_denial_audited(since, APPROVER)
        self.assertFalse(any(event.event_type == "grant.revoked" for event in self.audit[since:]))
        self._assert_grant_unchanged(etag, active)
        self.assertEqual(self._read_results()[0], 200)

    def test_failed_read_audit_withholds_projection(self):
        etag, grant = self._reviewable_grant()
        self._approve(self._as_expert(TENANT_A, APPROVER), grant["id"], etag)
        since = len(self.audit)
        self.fail_audit_events.add("result.individual_viewed")

        status, _, body = self._read_results()
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("data", body)
        self.assertNotIn(RAW_MARKER, repr(body))
        self.assertNotIn("Synthetic audit sink unavailable", repr(body))
        self._assert_denial_audited(since, TRAINER)
        self.assertFalse(any(event.event_type == "result.individual_viewed"
                             for event in self.audit[since:]))

    def test_failed_replay_audit_withholds_receipt_without_creating_another_grant(self):
        status, _, grant = self._request_grant()
        self.assertEqual(status, 201)
        since = len(self.audit)
        self.fail_audit_events.add("grant.replayed")

        status, headers, body = self._request_grant()
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("idempotent-replayed", headers)
        self.assertNotIn(grant["id"], repr(body))
        self._assert_denial_audited(since, REQUESTER)
        self._event("grant.requested", REQUESTER, grant["id"], 0)

        self.fail_audit_events.clear()
        status, headers, replay = self._request_grant()
        self.assertEqual((status, replay["id"]), (201, grant["id"]))
        self.assertEqual(headers.get("idempotent-replayed"), "true")
        self._event("grant.replayed", REQUESTER, grant["id"], since)

    def test_escalation_audit_failure_rolls_back_pending_creation(self):
        del self.authorities[TENANT_A, APPROVER]
        since = len(self.audit)
        self.fail_audit_events.add("escalation.raised")

        status, headers, body = self._request_grant()
        self.assertEqual((status, body["code"]), (503, "unavailable"))
        self.assertNotIn("id", body)
        self.assertNotIn("idempotent-replayed", headers)
        self._assert_denial_audited(since, REQUESTER)
        status, _, listing = self._send("GET", GRANTS, self.requester)
        self.assertEqual((status, listing["data"]), (200, []))

        since = len(self.audit)
        self.fail_audit_events.clear()
        status, headers, grant = self._request_grant()
        self.assertEqual((status, grant["state"]), (202, "PENDING_APPROVER"))
        self.assertNotIn("idempotent-replayed", headers)
        self._event("grant.requested", REQUESTER, grant["id"], since)
        self._event("escalation.raised", REQUESTER, grant["id"], since)

    def test_hidden_results_keep_uniform_404_when_denial_audit_is_unavailable(self):
        etag, grant = self._reviewable_grant()
        self._approve(self._as_expert(TENANT_A, APPROVER), grant["id"], etag)
        self.staff_assignments = tuple(row for row in self.staff_assignments
                                       if (row.tenant_id, row.user_id) != (TENANT_A, TRAINER))
        self.fail_audit_events.update(("access.denied", "access.decision"))
        responses = [self._read_results(run) for run in (FOREIGN_RUN, UNKNOWN_RUN, RUN)]
        for status, headers, body in responses:
            self.assertEqual((status, body["code"]), (404, "not_found"))
            self.assertEqual(headers.get("cache-control"), "no-store")
            self.assertNotIn("etag", headers)
            self.assertNotIn("data", body)
            self.assertNotIn(RAW_MARKER, repr(body))
        comparable = [{k: v for k, v in body.items() if k != "request_id"} for _, _, body in responses]
        self.assertEqual(comparable, [comparable[0]] * len(comparable))

    def test_malformed_headers_return_sanitized_problem(self):
        self.assertEqual(self._request_grant()[0], 201)
        for request_headers in (None, {"Accept-Language": "en", "accept-language": "en"}):
            with self.subTest(headers=request_headers):
                status, headers, body = self.handler("GET", GRANTS, request_headers)
                self.assertEqual((status, body["code"]), (400, "malformed_request"))
                self.assertEqual(headers.get("Cache-Control"), "no-store")
                self.assertNotIn("data", body)

    def test_overlapping_grant_allows_read_after_selected_grant_is_revoked(self):
        first_etag, first = self._reviewable_grant()
        status, _, second = self._request_grant(key=synthetic_id("overlapping-grant"))
        self.assertEqual(status, 201)
        second_etag, _ = self._get_grant(second["id"])
        reviewer = self._as_expert(TENANT_A, APPROVER)
        self._approve(reviewer, first["id"], first_etag)
        self._approve(reviewer, second["id"], second_etag)

        since = len(self.audit)
        self.assertEqual(self._read_results()[0], 200)
        chosen = self._event("result.individual_viewed", TRAINER, RUN, since).reference
        self.assertIn(chosen, (first["id"], second["id"]))
        etag, _ = self._get_grant(chosen, reviewer)
        self.assertEqual(self._decide("revoke", reviewer, chosen, etag)[0], 200)

        since = len(self.audit)
        self.assertEqual(self._read_results()[0], 200)
        remaining = self._event("result.individual_viewed", TRAINER, RUN, since).reference
        self.assertEqual({chosen, remaining}, {first["id"], second["id"]})


if __name__ == "__main__":
    unittest.main()
