"""S1-BL-022: W04-03 A-05, A-18 and A-19 HTTP contract tests.

All accounts, tenants, authority, evidence and session credentials are L2
synthetic test data. The clock and request TTL are fixture values.

The local recovery handler accepts in-memory fixture inputs. Tests call it
with method, path, headers and a decoded JSON body and inspect the status,
headers and decoded response.
"""

import importlib
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from uuid import NAMESPACE_URL, UUID, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.authority import AuthorityScope, IndependentAuthority
from qisha.modules.m12.contracts import AuditOutcome


def synthetic_id(label):
    return str(uuid5(NAMESPACE_URL, f"https://qisha.example.test/s1-bl-022/{label}"))


ORIGIN = "https://qisha.example.test"
PASSWORD = token_urlsafe(24)
FACTOR = token_urlsafe(24)
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
STEP_UP_WINDOW = timedelta(minutes=1)
REQUEST_TTL = timedelta(minutes=15)
TENANT_A = synthetic_id("tenant-a")
TENANT_B = synthetic_id("tenant-b")
PROGRAM_A = synthetic_id("program-a")
PROGRAM_B = synthetic_id("program-b")
REQUESTER = synthetic_id("org-admin-a")
SUBJECT = synthetic_id("subject-a")
REVIEWER_A = synthetic_id("expert-a")
REVIEWER_B = synthetic_id("expert-b")
UNKNOWN_RECEIPT = synthetic_id("unknown-receipt")
CREATE_PATH = f"/api/v1/users/{SUBJECT}/recovery-codes"
REQUEST_PATH = "/api/v1/recovery-requests"
DECISION_REASON = "synthetic_recovery_approved"


class RecoveryContractTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.audit = []
        self.unavailable_audit_event = None
        self.handler = None
        self.identities = {
            (TENANT_A, REQUESTER): session.Identity(TENANT_A, REQUESTER, Role.ORG_ADMIN, 1),
            (TENANT_A, SUBJECT): session.Identity(TENANT_A, SUBJECT, Role.EXPERT_APPROVER, 4),
            (TENANT_A, REVIEWER_A): session.Identity(TENANT_A, REVIEWER_A, Role.EXPERT_APPROVER, 1),
            (TENANT_B, REVIEWER_B): session.Identity(TENANT_B, REVIEWER_B, Role.EXPERT_APPROVER, 1),
        }
        self.authorities = {
            (tenant, user): IndependentAuthority(
                tenant_id=tenant,
                user_id=user,
                role=Role.EXPERT_APPROVER,
                scope=AuthorityScope(institution_wide=False, scope_refs=frozenset({program})),
                valid_from=NOW - timedelta(minutes=5),
                valid_until=NOW + timedelta(hours=1),
                revoked_at=None,
                delegated_by=synthetic_id(f"delegator-{tenant}"),
                approval_reference=synthetic_id(f"authority-{user}"),
                independent=True,
                auth_epoch=self.identities[tenant, user].auth_epoch,
            )
            for tenant, user, program in (
                (TENANT_A, REVIEWER_A, PROGRAM_A),
                (TENANT_A, REQUESTER, PROGRAM_A),
                (TENANT_A, SUBJECT, PROGRAM_A),
                (TENANT_B, REVIEWER_B, PROGRAM_B),
            )
        }
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(
                idle_lifetime=timedelta(minutes=10),
                absolute_lifetime=timedelta(hours=1),
                pre_session_lifetime=timedelta(minutes=2),
                reauthentication_window=STEP_UP_WINDOW,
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
            authenticate=lambda handle, password: (
                self.identities.get(tuple(handle.split("/", 1))) if password == PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: password == PASSWORD,
            verify_factor=lambda identity, option, proof: proof == FACTOR,
            record_event=self.audit.append,
            assigned_roles=lambda identity: (
                {Role.ORG_ADMIN, Role.EXPERT_APPROVER}
                if identity.user_id == REQUESTER else {identity.role}
            ),
        )
        self.requester = self._sign_in(TENANT_A, REQUESTER)

    def _proof(self, issued):
        return session.RequestProof(issued.csrf_token, ORIGIN, None, "same-origin")

    def _record_recovery_event(self, event):
        if event.event_type == self.unavailable_audit_event:
            raise OSError("Synthetic audit sink unavailable")
        self.audit.append(event)

    def _sign_in(self, tenant, user):
        pre_session = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre_session.identifier,
            handle=f"{tenant}/{user}",
            password=PASSWORD,
            proof=self._proof(pre_session),
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            result = self.sessions.complete_mfa(
                result.session.identifier, FACTOR, self._proof(result.session)
            )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def _step_up(self, issued):
        result = self.sessions.reauthenticate(
            issued.identifier, PASSWORD, self._proof(issued), factor_proof=FACTOR
        )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        self.assertTrue(self.sessions.has_fresh_step_up(result.session.identifier))
        return result.session

    def _send(self, method, path, actor, *, headers=None, body=None):
        if self.handler is None:
            module = "qisha.modules.m02.recovery_http"
            try:
                adapter = importlib.import_module(module)
            except ModuleNotFoundError as error:
                if error.name != module:
                    raise
                raise self.failureException(
                    "Red: the A-05/A-18/A-19 recovery HTTP entry point is missing."
                ) from None

            self.handler = adapter.create_recovery_handler(
                sessions=self.sessions,
                clock=lambda: self.now,
                accounts={
                    (TENANT_A, SUBJECT): {
                        "scope_ref": {"program_id": PROGRAM_A},
                        "account_version": 3,
                        "auth_epoch": 4,
                        "first_activation": {
                            "event_id": synthetic_id("first-activation"),
                            "evidence_version": 1,
                            "occurred_at": NOW - timedelta(days=30),
                        },
                        "institutional_delivery_approved": True,
                    },
                },
                current_authority=lambda tenant, user: self.authorities.get((tenant, user)),
                decision_reason_codes=frozenset({DECISION_REASON}),
                request_ttl=REQUEST_TTL,
                record_audit=self._record_recovery_event,
            )

        request_headers = {"Accept-Language": "en"}
        if actor is not None:
            request_headers["Cookie"] = f"__Host-qisha_session={actor.identifier}"
        if method == "POST" and actor is not None:
            request_headers.update({
                "X-CSRF-Token": actor.csrf_token,
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
            })
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        status, response_headers, response_body = self.handler(
            method, path, request_headers, body
        )
        return status, {name.lower(): value for name, value in response_headers.items()}, response_body

    def _create(self, key=None):
        headers = {"Idempotency-Key": key or synthetic_id("create-key")}
        return self._send("POST", CREATE_PATH, self.requester, headers=headers)

    def _pending(self):
        status, _, body = self._create()
        self.assertEqual(status, 202)
        self.assertEqual(body.get("state"), "pending")
        self.assertEqual(str(UUID(body["receipt_id"])), body["receipt_id"])
        return body["receipt_id"]

    def _read(self, receipt, actor):
        return self._send("GET", f"{REQUEST_PATH}/{receipt}", actor)

    def _decide(self, receipt, actor, *, etag=None):
        return self._send(
            "POST", f"{REQUEST_PATH}/{receipt}/decision", actor,
            headers={} if etag is None else {"If-Match": etag},
            body={"outcome": "approve", "reason": {"code": DECISION_REASON}},
        )

    def _assert_receipt(self, response, status, receipt, state):
        actual_status, headers, body = response
        self.assertEqual(actual_status, status)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(body, {"receipt_id": receipt, "state": state})

    def _review_etag(self, receipt, reviewer):
        status, headers, body = self._read(receipt, reviewer)
        self.assertEqual(status, 200)
        self.assertEqual(body.get("receipt_id"), receipt)
        self.assertEqual(body.get("state"), "pending")
        etag = headers.get("etag", "")
        self.assertRegex(etag, r'^"[^"\r\n]*"$')
        return etag

    def _assert_problem(self, response, status, code):
        actual_status, headers, body = response
        self.assertEqual(actual_status, status)
        self.assertEqual(headers.get("content-type", "").split(";")[0], "application/problem+json")
        self.assertNotIn("etag", headers)
        self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
        self.assertEqual(body["type"], f"urn:qisha:problem:{code}")
        self.assertEqual(body["status"], status)
        self.assertEqual(body["code"], code)
        self.assertTrue(body["title"])
        self.assertTrue(body["request_id"])

    def _successful_events(self, event_type):
        return [
            event for event in self.audit
            if event.event_type == event_type and event.outcome is AuditOutcome.SUCCEEDED
        ]

    def _assert_still_pending(self, receipt):
        response = self._read(receipt, self.requester)
        self._assert_receipt(response, 200, receipt, "pending")
        self.assertNotIn("etag", response[1])
        self.assertEqual(self._successful_events("user.recovery_decided"), [])

    def test_01_create_pending_and_replay_the_same_receipt(self):
        initial = self._create()
        self.assertEqual(initial[0], 202)
        receipt = initial[2]["receipt_id"]
        self.assertEqual(str(UUID(receipt)), receipt)
        self._assert_receipt(initial, 202, receipt, "pending")
        self.assertNotIn("etag", initial[1])
        self.assertNotIn("idempotent-replayed", initial[1])

        replay = self._create()
        self._assert_receipt(replay, 202, receipt, "pending")
        self.assertEqual(replay[1].get("idempotent-replayed"), "true")
        self.assertNotIn("etag", replay[1])
        self.assertEqual(len(self._successful_events("user.recovery_requested")), 1)
        replay_events = [event for event in self.audit
                         if event.event_type == "user.recovery_request_replayed"]
        self.assertEqual(len(replay_events), 1)
        self.assertIs(replay_events[0].outcome, AuditOutcome.PERMITTED)
        self.assertEqual(replay_events[0].resource_id, receipt)

        self.unavailable_audit_event = "user.recovery_request_replayed"
        self._assert_problem(self._create(), 503, "unavailable")

    def test_02_requester_reads_only_the_receipt_without_etag(self):
        receipt = self._pending()
        response = self._read(receipt, self.requester)
        self._assert_receipt(response, 200, receipt, "pending")
        self.assertNotIn("etag", response[1])

    def test_03_reviewer_reads_closed_detail_and_current_etag(self):
        receipt = self._pending()
        reviewer = self._step_up(self._sign_in(TENANT_A, REVIEWER_A))
        status, headers, body = self._read(receipt, reviewer)

        self.assertEqual(status, 200)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertRegex(headers.get("etag", ""), r'^"[^"\r\n]*"$')
        self.assertEqual(body, {
            "receipt_id": receipt,
            "subject_ref": SUBJECT,
            "scope_ref": {"program_id": PROGRAM_A},
            "request_kind": "recovery",
            "action": "recovery_code",
            "state": "pending",
            "expires_at": body["expires_at"],
            "reason_code": "lost_access",
        })
        self.assertEqual(datetime.fromisoformat(body["expires_at"]), NOW + REQUEST_TTL)

    def test_04_independent_approval_updates_receipt_and_audits_once(self):
        receipt = self._pending()
        reviewer = self._step_up(self._sign_in(TENANT_A, REVIEWER_A))
        current_etag = self._review_etag(receipt, reviewer)

        self.unavailable_audit_event = "user.recovery_decided"
        self._assert_problem(self._decide(receipt, reviewer, etag=current_etag), 503, "unavailable")
        self._assert_still_pending(receipt)
        self.unavailable_audit_event = None

        decision = self._decide(receipt, reviewer, etag=current_etag)
        self._assert_receipt(decision, 200, receipt, "approved")
        if "etag" in decision[1]:
            self.assertRegex(decision[1]["etag"], r'^"[^"\r\n]*"$')
            self.assertNotEqual(decision[1]["etag"], current_etag)
        requester_view = self._read(receipt, self.requester)
        self._assert_receipt(requester_view, 200, receipt, "approved")
        self.assertNotIn("etag", requester_view[1])
        events = self._successful_events("user.recovery_decided")
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0].tenant_id, events[0].actor_id), (TENANT_A, REVIEWER_A))
        self._assert_problem(self._decide(receipt, reviewer, etag=current_etag),
                             412, "precondition_failed")
        self.assertEqual(self._successful_events("user.recovery_decided"), events)

    def test_05_same_person_cannot_approve_after_switching_roles(self):
        receipt = self._pending()
        reviewer = self._step_up(self._sign_in(TENANT_A, REVIEWER_A))
        current_etag = self._review_etag(receipt, reviewer)
        elevated = self._step_up(self.requester)
        switched = self.sessions.switch_role(
            elevated.identifier, Role.EXPERT_APPROVER, self._proof(elevated), factor_proof=FACTOR
        )
        self.assertIs(switched.status, session.SessionStatus.ACTIVE)
        self.assertEqual(switched.identity.user_id, REQUESTER)
        self.identities[TENANT_A, REQUESTER] = switched.identity
        self.assertTrue(self.sessions.has_fresh_step_up(switched.session.identifier))
        self._assert_problem(
            self._decide(receipt, switched.session, etag=current_etag), 403, "separation_of_duties"
        )
        self.identities[TENANT_A, REQUESTER] = replace(switched.identity, role=Role.ORG_ADMIN)
        self.requester = self._sign_in(TENANT_A, REQUESTER)
        self._assert_still_pending(receipt)

        subject = self._step_up(self._sign_in(TENANT_A, SUBJECT))
        self._assert_problem(
            self._decide(receipt, subject, etag=current_etag), 403, "separation_of_duties"
        )
        self._assert_still_pending(receipt)

    def test_06_foreign_tenant_read_and_decision_match_unknown_receipt(self):
        receipt = self._pending()
        reviewer = self._step_up(self._sign_in(TENANT_A, REVIEWER_A))
        current_etag = self._review_etag(receipt, reviewer)
        foreign = self._step_up(self._sign_in(TENANT_B, REVIEWER_B))
        audit_start = len(self.audit)

        for method in ("GET", "POST"):
            with self.subTest(method=method):
                if method == "GET":
                    hidden = self._read(receipt, foreign)
                    unknown = self._read(UNKNOWN_RECEIPT, foreign)
                else:
                    hidden = self._decide(receipt, foreign, etag=current_etag)
                    unknown = self._decide(UNKNOWN_RECEIPT, foreign, etag=current_etag)
                for response in (hidden, unknown):
                    self._assert_problem(response, 404, "not_found")

                hidden_problem = dict(hidden[2])
                unknown_problem = dict(unknown[2])
                self.assertEqual(
                    len(hidden_problem.pop("request_id")), len(unknown_problem.pop("request_id"))
                )
                self.assertEqual(hidden_problem, unknown_problem)
                self.assertEqual(hidden[1], unknown[1])
        denials = self.audit[audit_start:]
        self.assertEqual(len(denials), 4)
        for event in denials:
            self.assertIs(event.outcome, AuditOutcome.DENIED)
            self.assertEqual((event.tenant_id, event.actor_id), (TENANT_B, REVIEWER_B))
            self.assertEqual(event.reason_code, "not_found")
            self.assertIsNone(event.resource_id)

        self.authorities[TENANT_A, REVIEWER_A] = replace(
            self.authorities[TENANT_A, REVIEWER_A], revoked_at=self.now
        )
        self._assert_problem(self._read(receipt, reviewer), 404, "not_found")
        self._assert_problem(self._decide(receipt, reviewer, etag=current_etag), 404, "not_found")
        self._assert_still_pending(receipt)

    def test_07_decision_requires_current_if_match_and_fresh_step_up(self):
        receipt = self._pending()
        reviewer = self._step_up(self._sign_in(TENANT_A, REVIEWER_A))
        current_etag = self._review_etag(receipt, reviewer)
        stale_etag = f'"stale-{synthetic_id("stale-etag")}"'
        self.assertNotEqual(stale_etag, current_etag)

        self._assert_problem(self._send("GET", f"{REQUEST_PATH}/{receipt}?extra=1", None),
                             401, "unauthenticated")
        self._assert_problem(self._send("POST", f"{REQUEST_PATH}/{receipt}/decision", reviewer,
                                       headers={"X-CSRF-Token": ""}), 403, "csrf_rejected")
        self._assert_problem(self._send(
            "POST", f"{REQUEST_PATH}/{receipt}/decision", reviewer,
            headers={"If-Match": current_etag},
            body={"outcome": "approve", "reason": {
                "code": DECISION_REASON, "contact": "synthetic@example.test",
            }},
        ), 422, "validation_failed")
        self._assert_still_pending(receipt)

        for etag, status, code in (
            (None, 428, "precondition_required"),
            (stale_etag, 412, "precondition_failed"),
        ):
            with self.subTest(code=code):
                self._assert_problem(self._decide(receipt, reviewer, etag=etag), status, code)
                self._assert_still_pending(receipt)

        self.now += STEP_UP_WINDOW
        self.assertIsNotNone(self.sessions.current(reviewer.identifier))
        self.assertFalse(self.sessions.has_fresh_step_up(reviewer.identifier))
        self._assert_problem(
            self._decide(receipt, reviewer, etag=current_etag), 403, "reauth_required"
        )
        self._assert_still_pending(receipt)

        self.now = NOW + REQUEST_TTL
        self.requester = self._sign_in(TENANT_A, REQUESTER)
        self._assert_receipt(self._read(receipt, self.requester), 200, receipt, "expired")
        replacement = self._create(synthetic_id("replacement-key"))
        self.assertEqual((replacement[0], replacement[2]["state"]), (202, "pending"))
        self.assertNotEqual(replacement[2]["receipt_id"], receipt)
