"""S1-BL-022 Batch 2 HTTP contracts for W04-03 API-A-20/A-21/A-22.

L2 synthetic only. Requests go through the Batch 1 handler and use its A-05
and A-19 setup. The future local redemption binding takes server-owned
recovery_proofs (a context lookup by opaque cookie) and hash_password.
The tests use the real process-local redemption handler with synthetic fixtures.
See W04-03 section 7.3.1 and W04-02 sections 20.1 and 21.1 for persistence.
"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from inspect import signature
from secrets import token_urlsafe
from threading import Barrier
from unittest.mock import patch

import test_s1_bl_022_recovery as batch1

from qisha.modules.m02.recovery_http import create_recovery_handler


session = batch1.session
ORIGIN = batch1.ORIGIN
SUBJECT_KEY = (batch1.TENANT_A, batch1.SUBJECT)
ISSUE_KEY = batch1.synthetic_id("batch-2-issue")
REVOKE_REASON = "synthetic_recovery_revoked"
REDEEMED_EVENT = "user.recovery_redeemed"


def fixture_digest(value):
    # Fast deterministic fixture only. The persistent adapter owns production hashing.
    return sha256(value.encode("utf-8")).hexdigest()


class RecoveryLifecycleTests(unittest.TestCase):
    def setUp(self):
        # Reuse Batch 1 identities, independent authority and wire helpers without
        # inheriting its test cases. Replace the credential source before sign-in.
        self.l2 = batch1.RecoveryContractTests()
        self.l2.setUp()
        self.old_password = token_urlsafe(24)
        self.new_password = token_urlsafe(24)
        self.proofs = {}
        self.block_success_audit = False
        self.accounts = {
            SUBJECT_KEY: {
                "scope_ref": {"program_id": batch1.PROGRAM_A},
                "account_version": 3,
                "auth_epoch": self.l2.identities[SUBJECT_KEY].auth_epoch,
                "first_activation": {
                    "event_id": batch1.synthetic_id("first-activation"),
                    "evidence_version": 1,
                    "occurred_at": batch1.NOW - timedelta(days=30),
                },
                "institutional_delivery_approved": True,
                "password_hash": fixture_digest(self.old_password),
            },
        }
        batch1_sessions = self.l2.sessions
        # Reuse the Batch 1 session policy and fixture wiring. The patched
        # callbacks read credential state only; the HTTP handler makes all writes.
        self.enterContext(patch.object(batch1_sessions, "_authenticate", self._authenticate))
        self.enterContext(patch.object(
            batch1_sessions, "_current_identity", self._current_identity
        ))
        options = {
            "sessions": batch1_sessions,
            "clock": lambda: self.l2.now,
            "accounts": self.accounts,
            "current_authority": lambda tenant, user: self.l2.authorities.get((tenant, user)),
            "decision_reason_codes": frozenset({batch1.DECISION_REASON, REVOKE_REASON}),
            "request_ttl": batch1.REQUEST_TTL,
            "record_audit": self._record_audit,
        }
        self.has_redemption_binding = (
            {"recovery_proofs", "hash_password"} <= set(signature(create_recovery_handler).parameters)
        )
        if self.has_redemption_binding:
            options.update(recovery_proofs=self.proofs, hash_password=fixture_digest)
        self.l2.handler = create_recovery_handler(**options)

    def _current_identity(self, tenant, user):
        key = (tenant, user)
        identity = self.l2.identities.get(key)
        if key == SUBJECT_KEY:
            return replace(identity, auth_epoch=self.accounts[key]["auth_epoch"])
        return identity

    def _authenticate(self, handle, password):
        key = tuple(handle.split("/", 1))
        matches = (
            fixture_digest(password) == self.accounts[key]["password_hash"]
            if key == SUBJECT_KEY else password == batch1.PASSWORD
        )
        return self._current_identity(*key) if matches else None

    def _record_audit(self, event):
        if (self.block_success_audit and event.event_type == REDEEMED_EVENT
                and event.outcome is batch1.AuditOutcome.SUCCEEDED):
            raise RuntimeError("synthetic audit write failure")
        self.l2.audit.append(event)

    def _approved_request(self):
        receipt = self.l2._pending()
        reviewer = self.l2._step_up(self.l2._sign_in(batch1.TENANT_A, batch1.REVIEWER_A))
        etag = self.l2._review_etag(receipt, reviewer)
        response = self.l2._decide(receipt, reviewer, etag=etag)
        self.l2._assert_receipt(response, 200, receipt, "approved")
        self.l2.requester = self.l2._step_up(self.l2.requester)
        return receipt, reviewer, etag

    def _issue(self, receipt, key=ISSUE_KEY):
        return self.l2._send(
            "POST", f"{batch1.REQUEST_PATH}/{receipt}/issue", self.l2.requester,
            headers={"Idempotency-Key": key},
        )

    def _issued(self, receipt):
        status, headers, body = self._issue(receipt)
        self.assertEqual(status, 201, "A-20 must issue against the approved request")
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertNotIn("idempotent-replayed", headers)
        self.assertEqual(set(body), {"receipt_id", "code", "expires_at"})
        self.assertEqual(body["receipt_id"], receipt)
        self.assertTrue(isinstance(body["code"], str) and bool(body["code"]),
                        "Initial issuance must include a nonempty code")
        self.assertTrue(body["expires_at"].endswith("Z"))
        expires_at = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        self.assertGreater(expires_at, self.l2.now)
        return body["code"], expires_at

    def _revoke(self, receipt, reviewer, etag):
        return self.l2._send(
            "POST", f"{batch1.REQUEST_PATH}/{receipt}/revoke", reviewer,
            headers={"If-Match": etag}, body={"reason": {"code": REVOKE_REASON}},
        )

    def _redeem(self, receipt, code, proof, context, csrf, password):
        status, headers, body = self.l2.handler(
            "POST", f"{batch1.REQUEST_PATH}/{receipt}/redeem",
            {
                "Accept-Language": "en",
                "Content-Type": "application/json",
                "Cookie": f"__Host-Qisha-Recovery={context}",
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
                "X-CSRF-Token": csrf,
            },
            {"code": code, "institutional_proof": proof, "new_password": password},
        )
        return status, {name.lower(): value for name, value in headers.items()}, body

    def _issued_with_proof(self):
        receipt, reviewer, _ = self._approved_request()
        code, expires_at = self._issued(receipt)
        self.assertTrue(self.has_redemption_binding,
                        "A-22 needs the local server-owned proof and credential fixture binding")
        proof, context, csrf = (token_urlsafe(24) for _ in range(3))
        self.proofs[context] = {
            "proof_digest": fixture_digest(proof),
            "csrf_token": csrf,
            "tenant_id": batch1.TENANT_A,
            "receipt_id": receipt,
            "subject_id": batch1.SUBJECT,
            "scope_ref": {"program_id": batch1.PROGRAM_A},
            "purpose": "recovery_code",
            "origin": ORIGIN,
            "authority_epoch": self.accounts[SUBJECT_KEY]["auth_epoch"],
            "issued_at": self.l2.now,
            "expires_at": expires_at + timedelta(minutes=1),
        }
        return receipt, code, proof, context, csrf, expires_at, reviewer

    def _assert_denial(self, response):
        status, headers, body = response
        self.assertEqual(status, 403, "A-22 must return its uniform denial")
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertTrue(body in (None, b"", ""), "Recovery denial must have an empty body")
        for header in ("etag", "set-cookie", "location", "idempotent-replayed"):
            self.assertNotIn(header, headers)

    def _assert_no_secrets(self, response, *secrets):
        rendered = repr(response)
        for secret in secrets:
            self.assertTrue(secret not in rendered, "A recovery response exposed synthetic secret material")

    def _assert_audit_clean(self, *secrets):
        rendered = repr(self.l2.audit)
        for secret in secrets:
            self.assertTrue(secret not in rendered, "Recovery audit exposed synthetic secret material")

    def _subject_login(self, password):
        pre = self.l2.sessions.issue_pre_session()
        result = self.l2.sessions.sign_in(
            pre_session_id=pre.identifier, handle="/".join(SUBJECT_KEY),
            password=password, proof=self.l2._proof(pre),
        )
        if result.status is session.SessionStatus.MFA_PENDING:
            result = self.l2.sessions.complete_mfa(
                result.session.identifier, batch1.FACTOR, self.l2._proof(result.session)
            )
        return result

    def _assert_redeemed(self, response):
        status, headers, body = response
        self.assertEqual(status, 200, "A-22 must redeem the valid proof and code")
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertTrue(body == {"state": "redeemed"}, "A-22 must return the closed redemption receipt")
        self.assertNotIn("set-cookie", headers)
        self.assertNotIn("idempotent-replayed", headers)

    def test_a20_code_appears_once_and_same_key_replays_receipt_only(self):
        receipt, reviewer, _ = self._approved_request()
        code, _ = self._issued(receipt)

        replay = self._issue(receipt)
        self._assert_no_secrets(replay, code)
        self.l2._assert_receipt(replay, 200, receipt, "issued")
        self.assertEqual(replay[1].get("idempotent-replayed"), "true")

        second_key = self._issue(receipt, batch1.synthetic_id("batch-2-different-issue-key"))
        self._assert_no_secrets(second_key, code)
        self.assertEqual(second_key[0], 409)
        requester_read = self.l2._read(receipt, self.l2.requester)
        self._assert_no_secrets(requester_read, code)
        self.l2._assert_receipt(requester_read, 200, receipt, "issued")
        self.assertEqual(len(self.l2._successful_events("user.recovery_issued")), 1)
        self._assert_audit_clean(code)

        # A separate approval cannot replace an outstanding code before A-21.
        created = self.l2._create(batch1.synthetic_id("batch-2-replacement-request"))
        self.assertEqual(created[0], 202)
        replacement = created[2]["receipt_id"]
        approval = self.l2._decide(
            replacement, reviewer, etag=self.l2._review_etag(replacement, reviewer),
        )
        self.l2._assert_receipt(approval, 200, replacement, "approved")
        replacement_key = batch1.synthetic_id("batch-2-replacement-issue")

        blocked = self._issue(replacement, replacement_key)
        self.assertEqual(blocked[0], 409)
        self._assert_no_secrets(blocked, code)
        self.assertEqual(len(self.l2._successful_events("user.recovery_issued")), 1)

        status, review_headers, _ = self.l2._read(receipt, reviewer)
        self.assertEqual(status, 200)
        revoked = self._revoke(receipt, reviewer, review_headers["etag"])
        self.l2._assert_receipt(revoked, 200, receipt, "revoked")
        issued_replacement = self._issue(replacement, replacement_key)
        self.assertEqual(issued_replacement[0], 201)
        self.assertEqual(issued_replacement[2]["receipt_id"], replacement)
        self.assertTrue(issued_replacement[2]["code"] != code, "Replacement must use a new code")
        self.assertEqual(len(self.l2._successful_events("user.recovery_issued")), 2)
        self._assert_audit_clean(code, issued_replacement[2]["code"])

    def test_a20_retry_revalidates_the_independent_approval(self):
        receipt, _, _ = self._approved_request()
        code, _ = self._issued(receipt)
        key = (batch1.TENANT_A, batch1.REVIEWER_A)
        self.l2.authorities[key] = replace(self.l2.authorities[key], revoked_at=self.l2.now)

        denied = self._issue(receipt)
        self._assert_no_secrets(denied, code, receipt)
        self.assertIn(denied[0], (403, 404))
        self.assertEqual(len(self.l2._successful_events("user.recovery_issued")), 1)

    def test_a21_approved_request_requires_current_etag_and_returns_safe_receipt(self):
        receipt, reviewer, stale_etag = self._approved_request()
        status, headers, _ = self.l2._read(receipt, reviewer)
        self.assertEqual(status, 200)
        current_etag = headers["etag"]
        self.assertNotEqual(stale_etag, current_etag)

        self.l2._assert_problem(self._revoke(receipt, reviewer, stale_etag), 412, "precondition_failed")
        response = self._revoke(receipt, reviewer, current_etag)
        self.l2._assert_receipt(response, 200, receipt, "revoked")
        self.assertEqual(len(self.l2._successful_events("user.recovery_revoked")), 1)

    def test_a22_unknown_credentials_return_empty_403_without_a_product_session(self):
        response = self._redeem(
            batch1.UNKNOWN_RECEIPT, *(token_urlsafe(24) for _ in range(4)), self.new_password,
        )
        self._assert_denial(response)
        self.assertFalse(self.l2._successful_events(REDEEMED_EVENT))

    def test_a21_a22_revoked_code_cannot_reset_credentials(self):
        receipt, code, proof, context, csrf, _, reviewer = self._issued_with_proof()
        status, headers, _ = self.l2._read(receipt, reviewer)
        self.assertEqual(status, 200)
        response = self._revoke(receipt, reviewer, headers["etag"])
        self._assert_no_secrets(response, code)
        self.l2._assert_receipt(response, 200, receipt, "revoked")

        denied = self._redeem(receipt, code, proof, context, csrf, self.new_password)
        self._assert_denial(denied)
        self.assertIs(self._subject_login(self.old_password).status, session.SessionStatus.ACTIVE)
        self.assertFalse(self.l2._successful_events(REDEEMED_EVENT))

    def test_a22_expired_code_cannot_reset_credentials_with_an_unexpired_proof(self):
        receipt, code, proof, context, csrf, expires_at, _ = self._issued_with_proof()
        self.l2.now = expires_at
        self.assertGreater(self.proofs[context]["expires_at"], self.l2.now)

        denied = self._redeem(receipt, code, proof, context, csrf, self.new_password)
        self._assert_denial(denied)
        self.assertIs(self._subject_login(self.old_password).status, session.SessionStatus.ACTIVE)
        self.assertFalse(self.l2._successful_events(REDEEMED_EVENT))

    def test_a22_redeem_changes_password_invalidates_old_sessions_and_denies_reuse(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        old_sessions = [self._subject_login(self.old_password).session for _ in range(2)]
        for issued in old_sessions:
            self.assertIsNotNone(self.l2.sessions.current(issued.identifier))
        old_epoch = self.accounts[SUBJECT_KEY]["auth_epoch"]

        response = self._redeem(receipt, code, proof, context, csrf, self.new_password)
        self._assert_no_secrets(response, code, proof, self.new_password)
        self._assert_redeemed(response)
        self.assertGreater(self.accounts[SUBJECT_KEY]["auth_epoch"], old_epoch)
        for issued in old_sessions:
            self.assertIsNone(self.l2.sessions.current(issued.identifier))
        self.assertIsNotNone(self.l2.sessions.current(self.l2.requester.identifier))
        self.assertIs(self._subject_login(self.old_password).status, session.SessionStatus.UNAUTHENTICATED)
        new_login = self._subject_login(self.new_password)
        self.assertIs(new_login.status, session.SessionStatus.ACTIVE)

        another_password = token_urlsafe(24)
        denied = self._redeem(receipt, code, proof, context, csrf, another_password)
        self._assert_denial(denied)
        self.assertIsNotNone(self.l2.sessions.current(new_login.session.identifier))
        self.assertIs(self._subject_login(self.new_password).status, session.SessionStatus.ACTIVE)
        self.assertIs(self._subject_login(another_password).status, session.SessionStatus.UNAUTHENTICATED)
        self.assertEqual(len(self.l2._successful_events(REDEEMED_EVENT)), 1)
        self._assert_audit_clean(code, proof, self.new_password, another_password)

    def test_a22_audit_failure_preserves_password_sessions_and_allows_same_credentials_to_retry(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        old_session = self._subject_login(self.old_password).session
        self.assertIsNotNone(self.l2.sessions.current(old_session.identifier))
        old_epoch = self.accounts[SUBJECT_KEY]["auth_epoch"]

        self.block_success_audit = True
        try:
            failure = self._redeem(receipt, code, proof, context, csrf, self.new_password)
        finally:
            self.block_success_audit = False

        self._assert_no_secrets(failure, code, proof, self.new_password)
        self.assertIn(failure[0], range(500, 600))
        self.assertEqual(failure[1].get("cache-control"), "no-store")
        self.assertEqual(self.accounts[SUBJECT_KEY]["auth_epoch"], old_epoch)
        self.assertIsNotNone(self.l2.sessions.current(old_session.identifier))
        self.assertIs(self._subject_login(self.old_password).status, session.SessionStatus.ACTIVE)
        self.assertIs(self._subject_login(self.new_password).status, session.SessionStatus.UNAUTHENTICATED)
        self.assertFalse(self.l2._successful_events(REDEEMED_EVENT))

        self._assert_redeemed(self._redeem(receipt, code, proof, context, csrf, self.new_password))
        self.assertIsNone(self.l2.sessions.current(old_session.identifier))
        self.assertIs(self._subject_login(self.new_password).status, session.SessionStatus.ACTIVE)
        self.assertEqual(len(self.l2._successful_events(REDEEMED_EVENT)), 1)

    def test_a20_requester_cannot_issue_for_their_own_account(self):
        requester = self.l2.sessions.current(self.l2.requester.identifier)
        requester_key = (batch1.TENANT_A, requester.user_id)
        self.accounts[requester_key] = {
            **self.accounts[SUBJECT_KEY], "auth_epoch": self.l2.identities[requester_key].auth_epoch,
        }
        result = self.l2._send(
            "POST", f"/api/v1/users/{requester_key[1]}/recovery-codes", self.l2.requester,
            headers={"Idempotency-Key": batch1.synthetic_id("batch-2-self-request")},
        )
        self.assertEqual(result[0], 202)
        receipt = result[2]["receipt_id"]
        reviewer = self.l2._step_up(self.l2._sign_in(batch1.TENANT_A, batch1.REVIEWER_A))
        self.l2._assert_receipt(self.l2._decide(
            receipt, reviewer, etag=self.l2._review_etag(receipt, reviewer),
        ), 200, receipt, "approved")
        self.l2.requester = self.l2._step_up(self.l2.requester)
        self.l2._assert_problem(self._issue(receipt), 403, "separation_of_duties")
        self.assertFalse(self.l2._successful_events("user.recovery_issued"))

    def test_a20_rechecks_expiring_delegation_after_lookup(self):
        receipt, _, _ = self._approved_request()
        expires = self.l2.now + timedelta(seconds=1)
        authority = replace(
            self.l2.authorities[batch1.TENANT_A, batch1.REVIEWER_A], valid_until=expires,
        )

        def resolve_authority(tenant, user):
            self.l2.now = expires
            return authority

        with patch.object(self.l2.handler, "current_authority", resolve_authority):
            self.l2._assert_problem(self._issue(receipt), 403, "forbidden")
        self.assertFalse(self.l2._successful_events("user.recovery_issued"))
        self.assertEqual(self._issue(receipt)[0], 201)

    def test_a20_replay_requires_successful_audit_and_returns_no_code(self):
        receipt, _, _ = self._approved_request()
        code, _ = self._issued(receipt)
        sink = self.l2.handler.record_audit

        def fail_replay(event):
            if event.event_type == "user.recovery_issue_replayed":
                raise RuntimeError("synthetic audit write failure")
            sink(event)

        with patch.object(self.l2.handler, "record_audit", fail_replay):
            denied = self._issue(receipt)
            self.l2._assert_problem(denied, 503, "unavailable")
            self._assert_no_secrets(denied, code)
        replay = self._issue(receipt)
        self.l2._assert_receipt(replay, 200, receipt, "issued")
        self._assert_no_secrets(replay, code)
        events = [event for event in self.l2.audit
                  if event.event_type == "user.recovery_issue_replayed"]
        self.assertEqual([event.outcome for event in events], [batch1.AuditOutcome.PERMITTED])
        self.assertEqual(len(self.l2._successful_events("user.recovery_issued")), 1)

    def test_a21_expired_approval_changes_etag_and_cannot_be_revoked(self):
        receipt, reviewer, _ = self._approved_request()
        before = self.l2._read(receipt, reviewer)[1]["etag"]
        self.l2.now += batch1.REQUEST_TTL
        reviewer = self.l2._step_up(self.l2._sign_in(batch1.TENANT_A, batch1.REVIEWER_A))
        status, headers, body = self.l2._read(receipt, reviewer)
        self.assertEqual((status, body["state"]), (200, "expired"))
        self.assertNotEqual(headers["etag"], before)
        self.l2._assert_problem(self._revoke(receipt, reviewer, before), 412, "precondition_failed")
        self.l2._assert_problem(self._revoke(receipt, reviewer, headers["etag"]), 409, "state_conflict")
        self.assertFalse(self.l2._successful_events("user.recovery_revoked"))

    def test_a21_revoked_reviewer_cannot_revoke_with_a_current_etag(self):
        receipt, reviewer, _ = self._approved_request()
        current_tag = self.l2._read(receipt, reviewer)[1]["etag"]
        key = (batch1.TENANT_A, batch1.REVIEWER_A)
        self.l2.authorities[key] = replace(self.l2.authorities[key], revoked_at=self.l2.now)
        denied = self._revoke(receipt, reviewer, current_tag)
        self.l2._assert_problem(denied, 404, "not_found")
        self._assert_no_secrets(denied, receipt)
        self.assertFalse(self.l2._successful_events("user.recovery_revoked"))

    def test_a22_rejects_malformed_and_mismatched_proof_bindings(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        original = self.proofs[context]
        variants = {
            "tenant_id": batch1.TENANT_B, "subject_id": batch1.REVIEWER_A,
            "receipt_id": batch1.UNKNOWN_RECEIPT, "scope_ref": {},
            "purpose": "activation_code", "authority_epoch": str(original["authority_epoch"]),
            "issued_at": self.l2.now.replace(tzinfo=None), "expires_at": self.l2.now,
            "revoked_at": self.l2.now, "consumed_at": self.l2.now,
            "origin": "https://other.example.test",
        }
        for name, value in variants.items():
            with self.subTest(fact=name):
                self.proofs[context] = {**original, name: value}
                self._assert_denial(self._redeem(receipt, code, proof, context, csrf, self.new_password))
        self.proofs[context] = original
        self._assert_denial(self._redeem(receipt, code, proof, context, "", self.new_password))
        self._assert_denial(self._redeem(receipt, code, "\ud800", context, csrf, self.new_password))
        self.assertNotIn("consumed_at", self.proofs[context])
        self._assert_redeemed(self._redeem(receipt, code, proof, context, csrf, self.new_password))

    def test_a22_malformed_headers_and_body_share_uniform_denial(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        path = f"{batch1.REQUEST_PATH}/{receipt}/redeem"
        headers = {
            "Content-Type": "application/json", "Cookie": f"__Host-Qisha-Recovery={context}",
            "Origin": ORIGIN, "X-CSRF-Token": csrf,
        }
        body = {"code": code, "institutional_proof": proof, "new_password": self.new_password}
        for bad_headers in (None, {**headers, "Cookie": 1}, {**headers, 0: "invalid"},
                            {**headers, "origin": ORIGIN}, {**headers, "Origin": ORIGIN + "\r\n"},
                            {**headers, "Cookie": "; ".join([headers["Cookie"]] * 2)}):
            result = self.l2.handler("POST", path, bad_headers, body)
            self.assertEqual(result, (403, {"Cache-Control": "no-store"}, None))
        bad_body = self.l2.handler("POST", path, headers, {**body, "new_password": []})
        self.assertEqual(bad_body, (403, {"Cache-Control": "no-store"}, None))
        self.assertNotIn("consumed_at", self.proofs[context])
        self._assert_redeemed(self._redeem(receipt, code, proof, context, csrf, self.new_password))

    def test_a22_expiry_during_hashing_preserves_credentials_and_proof(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        expires_at = self.l2.now + timedelta(seconds=1)
        self.proofs[context]["expires_at"] = expires_at
        old_account = self.accounts[SUBJECT_KEY]
        old_session = self._subject_login(self.old_password).session

        def finish_after_expiry(password):
            self.l2.now = expires_at
            return fixture_digest(password)

        with patch.object(self.l2.handler, "hash_password", finish_after_expiry):
            self._assert_denial(self._redeem(receipt, code, proof, context, csrf, self.new_password))
        self.assertIs(self.accounts[SUBJECT_KEY], old_account)
        self.assertNotIn("consumed_at", self.proofs[context])
        self.assertIsNotNone(self.l2.sessions.current(old_session.identifier))
        self.assertFalse(self.l2._successful_events(REDEEMED_EVENT))

    def test_a22_retired_requester_epoch_denies_redemption(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        requester = self.l2.sessions.current(self.l2.requester.identifier)
        key = (requester.tenant_id, requester.user_id)
        self.l2.identities[key] = replace(requester, auth_epoch=requester.auth_epoch + 1)
        self._assert_denial(self._redeem(receipt, code, proof, context, csrf, self.new_password))
        self.assertNotIn("consumed_at", self.proofs[context])
        self.assertIs(self._subject_login(self.old_password).status, session.SessionStatus.ACTIVE)
        self.assertFalse(self.l2._successful_events(REDEEMED_EVENT))

    def test_a22_concurrent_redemption_changes_only_one_credential_once(self):
        receipt, code, proof, context, csrf, _, _ = self._issued_with_proof()
        old_session = self._subject_login(self.old_password).session
        foreign_session = self.l2._sign_in(batch1.TENANT_B, batch1.REVIEWER_B)
        old_epoch = self.accounts[SUBJECT_KEY]["auth_epoch"]
        barrier = Barrier(2, timeout=5)

        def redeem(password):
            barrier.wait()
            return self._redeem(receipt, code, proof, context, csrf, password)

        passwords = (self.new_password, token_urlsafe(24))
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(redeem, passwords))
        self.assertEqual(sorted(response[0] for response in responses), [200, 403])
        for password, response in zip(passwords, responses, strict=True):
            if response[0] == 200:
                self._assert_redeemed(response)
                self.assertIs(self._subject_login(password).status, session.SessionStatus.ACTIVE)
            else:
                self._assert_denial(response)
                self.assertIs(self._subject_login(password).status, session.SessionStatus.UNAUTHENTICATED)
        self.assertEqual(self.accounts[SUBJECT_KEY]["auth_epoch"], old_epoch + 1)
        self.assertIn("consumed_at", self.proofs[context])
        self.assertIsNone(self.l2.sessions.current(old_session.identifier))
        self.assertIsNotNone(self.l2.sessions.current(foreign_session.identifier))
        self.assertEqual(len(self.l2._successful_events(REDEEMED_EVENT)), 1)
        self._assert_audit_clean(code, proof, *passwords)
