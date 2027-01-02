"""Guarded PostgreSQL tests for the institutional staff identity registry."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Barrier
from uuid import uuid4
import os
import unittest

from psycopg import errors

from qisha.modules.m01 import ports as identity
from qisha.modules.m01.ports import resolve_staff_person
from qisha.modules.m01.staff_identity_postgres import (
    StaffIdentityUnavailable, approve_staff_identity, request_staff_identity,
)

import test_s2_bl_006_postgres as baseline


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1", "requires -FollowUps")
class StaffIdentityPostgresTests(unittest.TestCase):
    def setUp(self):
        self.fixture = baseline.Bl006PostgresTests(
            methodName="test_draft_evidence_matches_current_m06_provenance",
        )
        self.fixture.setUp()
        self.seed_registry(self.fixture)

    def seed_registry(self, fixture):
        self.fixture = fixture
        self.tenant = fixture.tenant
        self.proposer, self.approver, self.alias = (uuid4() for _ in range(3))
        self.first, self.second, self.third = (uuid4() for _ in range(3))
        self.proposer_person, self.approver_person = uuid4(), uuid4()
        self.proofs = {}
        for actor in (self.proposer, self.approver, self.alias, self.first, self.second, self.third):
            self.proofs[actor] = (str(uuid4()), str(uuid4()))
        with baseline.connect() as db:
            self.fixture.bind(db)
            for actor in self.proofs:
                db.execute("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.tenant, actor))
            for actor, approver in ((self.proposer, self.approver), (self.approver, self.proposer),
                                      (self.alias, self.approver), (self.first, self.approver)):
                role_id = uuid4()
                db.execute("""
                    INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, validity, requested_by,
                                                    approved_by, audit_ref)
                    VALUES (%s, %s, %s, 'OrgAdmin', tstzrange(now()-interval '1 day', NULL), %s, %s, %s)
                """, (self.tenant, role_id, actor, actor, approver, uuid4()))
                proof, csrf = self.proofs[actor]
                db.execute("""
                    INSERT INTO core.session (tenant_id, id, user_id, role_assignment_id, token_sha256,
                        csrf_sha256, auth_epoch, idle_expires_at, absolute_expires_at, step_up_expires_at)
                    VALUES (%s, %s, %s, %s, sha256(convert_to(%s, 'UTF8')), sha256(convert_to(%s, 'UTF8')), 1,
                            now()+interval '1 hour', now()+interval '2 hours', now()+interval '1 hour')
                """, (self.tenant, uuid4(), actor, role_id, proof, csrf))
            for actor, person in ((self.proposer, self.proposer_person),
                                  (self.approver, self.approver_person),
                                  (self.alias, self.proposer_person)):
                self.authorize_maintainer(db, actor, person)

    def maintainer_audit(self, db, capability_id, event_type, authorizer):
        ref = str(uuid4())
        db.execute("""
            INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id,
                                           resource_type, resource_id, action, outcome)
            VALUES (%s, %s, now(), %s, %s, 'staff_identity_maintainer', %s, 'A', 'succeeded')
        """, (self.tenant, ref, event_type, str(authorizer), str(capability_id)))
        return ref

    def authorize_maintainer(self, db, actor, person, *, authorizer="institutional-operator"):
        capability_id = uuid4()
        ref = self.maintainer_audit(db, capability_id, "staff_identity.maintainer_authorized", authorizer)
        db.execute("""
            INSERT INTO int001_private.identity_staff_maintainer
                (tenant_id, id, account_id, person_id, validity, authorization_sha256, authorization_audit_id)
            VALUES (%s, %s, %s, %s, tstzrange(now()-interval '1 day', now()+interval '1 day'), %s, %s)
        """, (self.tenant, capability_id, actor, person, bytes(32), ref))
        return capability_id

    def revoke_maintainer(self, db, actor):
        capability_id, = db.execute("""
            SELECT id FROM int001_private.identity_staff_maintainer m WHERE account_id = %s AND NOT EXISTS (
                SELECT 1 FROM int001_private.identity_staff_maintainer_revocation r WHERE r.maintainer_id = m.id)
        """, (actor,)).fetchone()
        ref = self.maintainer_audit(db, capability_id, "staff_identity.maintainer_revoked", "institutional-operator")
        db.execute("INSERT INTO int001_private.identity_staff_maintainer_revocation VALUES (%s, %s, %s)",
                   (self.tenant, capability_id, ref))

    def request(self, db, target, person, operation="provision", prior=None, *, actor=None, csrf=None):
        proof, token = self.proofs[actor or self.proposer]
        return request_staff_identity(
            lambda: nullcontext(db), session_proof=proof, csrf_proof=token if csrf is None else csrf, account_id=target,
            person_id=person, operation=operation, expected_binding_id=prior,
            evidence_sha256=bytes(range(32)),
        )

    def approve(self, db, request, actor=None):
        proof, csrf = self.proofs[actor or self.approver]
        return approve_staff_identity(lambda: nullcontext(db), session_proof=proof, csrf_proof=csrf, request_id=request)

    def change(self, db, target, person, operation="provision", prior=None):
        return self.approve(db, self.request(db, target, person, operation, prior))

    def resolve(self, db, actor):
        return resolve_staff_person(db, tenant_id=self.tenant, account_id=actor)

    def test_explicit_capability_and_two_distinct_people_are_required(self):
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.second, person, actor=self.first)
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.proposer, person)
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.second, person, csrf="wrong")
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.second, self.proposer_person)
            change = self.request(db, self.second, person)
            for actor in (self.proposer, self.alias, self.first):
                with self.assertRaises(StaffIdentityUnavailable):
                    self.approve(db, change, actor)
            approved = self.approve(db, change)
            self.assertEqual(self.resolve(db, self.second).binding_id, approved)

    def test_verified_history_follows_transitive_aliases_and_revoked_bindings(self):
        first_person, second_person, third_person = (uuid4() for _ in range(3))
        with baseline.connect() as db:
            self.fixture.bind(db)
            first_binding = self.change(db, self.first, first_person)
            bridge = self.change(db, self.second, first_person, "bind")
            correction = self.change(db, self.second, second_person, "correct_new_person", bridge)
            third_binding = self.change(db, self.third, second_person, "bind")
            self.change(db, self.third, third_person, "correct_new_person", third_binding)
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.second, first_person, "correct", bridge)
            self.change(db, self.second, second_person, "revoke", correction)
            with self.assertRaises(StaffIdentityUnavailable):
                self.resolve(db, self.second)
            left, right = self.resolve(db, self.first), self.resolve(db, self.third)
            self.assertEqual(left.binding_id, first_binding)
            self.assertEqual(left.historical_person_ids, right.historical_person_ids)
            self.assertEqual(left.historical_person_ids, frozenset(map(str, (first_person, second_person, third_person))))
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("DELETE FROM int001_private.identity_staff_binding_event WHERE id=%s", (bridge,))

    def test_competing_changes_serialize_on_current_binding(self):
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            binding = self.change(db, self.first, person)
            correction = self.request(db, self.first, uuid4(), "correct_new_person", binding)
            revocation = self.request(db, self.first, person, "revoke", binding)

        gate = Barrier(2)

        def compete(change):
            try:
                with baseline.connect() as db:
                    self.fixture.bind(db)
                    gate.wait(timeout=10)
                    return self.approve(db, change)
            except StaffIdentityUnavailable:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(result is not None for result in pool.map(compete, (correction, revocation))), 1)
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.assertEqual(db.execute("""
                SELECT count(*) FROM int001_private.identity_staff_binding_event WHERE account_id = %s
            """, (self.first,)).fetchone(), (2,))

    def test_atomic_audit_tenant_isolation_and_no_application_bypass(self):
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            change = self.request(db, self.first, person)
            with self.assertRaises(RuntimeError), db.transaction():
                self.approve(db, change)
                raise RuntimeError("rollback")
            with self.assertRaises(StaffIdentityUnavailable):
                self.resolve(db, self.first)
            self.assertEqual(db.execute("""
                SELECT count(*) FROM audit.audit_event
                WHERE resource_id = %s AND event_type = 'staff_identity.change_approved'
            """, (change,)).fetchone(), (0,))
            self.approve(db, change)
            self.assertEqual(db.execute("""
                SELECT count(*) FROM audit.audit_event
                WHERE resource_id = %s AND event_type = 'staff_identity.change_approved'
            """, (change,)).fetchone(), (1,))
        with baseline.connect() as db:
            self.fixture.bind(db, self.fixture.other_tenant)
            with self.assertRaises(StaffIdentityUnavailable):
                self.resolve(db, self.first)
            with self.assertRaises(StaffIdentityUnavailable):
                self.approve(db, change)
        with baseline.connect("qisha_app") as db:
            self.fixture.bind(db, role="qisha_app")
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("SELECT * FROM int001_private.identity_staff_binding_event")
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("SELECT int001_private.approve_staff_identity(NULL, NULL, NULL)")

    def denials(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            return db.execute("""
                SELECT event_type, actor_id, actor_role, resource_type, resource_id, action, reason_code
                FROM audit.audit_event WHERE outcome = 'denied' ORDER BY occurred_at
            """).fetchall()

    def test_every_refusal_commits_one_attributed_denial(self):
        proof, csrf = self.proofs[self.proposer]
        outsider, outsider_csrf = self.proofs[self.first]
        person = uuid4()

        def call(function, *arguments):
            before = len(self.denials())
            with baseline.connect() as db:
                self.fixture.bind(db)
                marks = ", ".join(["%s"] * len(arguments))
                self.assertEqual(db.execute(f"SELECT int001_private.{function}({marks})", arguments).fetchone(), (None,))
            recorded = self.denials()[before:]
            self.assertEqual(len(recorded), 1, function)
            return recorded[0]

        def request(session, token, target, subject, command="provision"):
            return call("request_staff_identity", session, token, target, subject, command, None, bytes(32))

        def denial(actor, action, reason, resource=None):
            return ("access.denied", str(actor), "OrgAdmin", "staff_identity_request", resource, action, reason)

        self.assertEqual(request("unknown", csrf, self.second, person),
                         ("access.denied", None, None, "staff_identity_request", None, "C", "unauthenticated"))
        self.assertEqual(request(proof, "wrong", self.second, person), denial(self.proposer, "C", "csrf_rejected"))
        self.assertEqual(request(outsider, outsider_csrf, self.second, person),
                         denial(self.first, "C", "authorization_denied"))
        self.assertEqual(request(proof, csrf, self.proposer, person), denial(self.proposer, "C", "separation_of_duties"))
        self.assertEqual(request(proof, csrf, self.second, self.proposer_person),
                         denial(self.proposer, "C", "separation_of_duties"))
        self.assertEqual(request(proof, csrf, self.second, person, "revoke"), denial(self.proposer, "C", "state_conflict"))
        with baseline.connect() as db:
            self.fixture.bind(db)
            change = self.request(db, self.second, person)
        self.assertEqual(call("approve_staff_identity", proof, csrf, change),
                         denial(self.proposer, "A", "separation_of_duties", change))
        alias, alias_csrf = self.proofs[self.alias]
        self.assertEqual(call("approve_staff_identity", alias, alias_csrf, change),
                         denial(self.alias, "A", "separation_of_duties", change))
        self.assertEqual(call("approve_staff_identity", *self.proofs[self.approver], uuid4()),
                         denial(self.approver, "A", "not_found"))
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.revoke_maintainer(db, self.proposer)
        self.assertEqual(call("approve_staff_identity", *self.proofs[self.approver], change),
                         denial(self.approver, "A", "state_conflict", change))

    def test_commands_commit_the_denial_before_they_raise(self):
        proof, csrf = self.proofs[self.first]
        with self.assertRaises(StaffIdentityUnavailable):
            request_staff_identity(
                lambda: self.fixture.scoped_connection({"tenant_id": self.tenant}),
                session_proof=proof, csrf_proof=csrf, account_id=self.second, person_id=uuid4(),
                operation="provision", expected_binding_id=None, evidence_sha256=bytes(32))
        with self.assertRaises(StaffIdentityUnavailable):
            approve_staff_identity(
                lambda: self.fixture.scoped_connection({"tenant_id": self.tenant}),
                session_proof=proof, csrf_proof=csrf, request_id=uuid4())
        self.assertEqual([row[1:3] + row[5:] for row in self.denials()], [
            (str(self.first), "OrgAdmin", "C", "authorization_denied"),
            (str(self.first), "OrgAdmin", "A", "authorization_denied")])

    def test_revoked_maintainer_can_be_authorized_again_but_live_periods_cannot_overlap(self):
        corrected = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            with self.assertRaises(errors.ExclusionViolation), db.transaction():
                self.authorize_maintainer(db, self.proposer, self.proposer_person)
            self.revoke_maintainer(db, self.proposer)
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.second, uuid4())
            self.authorize_maintainer(db, self.proposer, corrected)
            with self.assertRaises(errors.ExclusionViolation), db.transaction():
                self.authorize_maintainer(db, self.proposer, corrected)
            self.change(db, self.second, uuid4())
            self.assertEqual(db.execute("""
                SELECT count(*) FROM int001_private.identity_staff_maintainer WHERE account_id = %s
            """, (self.proposer,)).fetchone(), (2,))
            for table in ("identity_staff_maintainer", "identity_staff_maintainer_revocation"):
                with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                    db.execute(f"DELETE FROM int001_private.{table}")

        gate = Barrier(2)

        def compete(_):
            try:
                with baseline.connect() as db:
                    self.fixture.bind(db)
                    gate.wait(timeout=10)
                    return self.authorize_maintainer(db, self.first, uuid4())
            except errors.ExclusionViolation:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(result is not None for result in pool.map(compete, range(2))), 1)
        # The deployment operator is not tenant-bound. An older snapshot could miss
        # a live period, so it cannot authorize one.
        with baseline.connect() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            with self.assertRaises(errors.InvalidTransactionState), db.transaction():
                self.authorize_maintainer(db, self.second, uuid4())

    def test_maintainer_cannot_authorize_their_own_capability(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.authorize_maintainer(db, self.first, uuid4(), authorizer=self.first)
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.authorize_maintainer(db, self.first, uuid4(), authorizer=str(self.first).upper())
            # Another account of the same person is still that person.
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.authorize_maintainer(db, self.first, self.proposer_person, authorizer=self.proposer)
            self.authorize_maintainer(db, self.first, uuid4(), authorizer=self.proposer)

    def test_self_authorization_follows_the_whole_identity_component(self):
        bridge_person, other_person = uuid4(), uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.change(db, self.second, bridge_person)
            bridge = self.change(db, self.third, bridge_person, "bind")
            self.change(db, self.third, other_person, "correct_new_person", bridge)
            # second and other_person share no direct row, only the corrected account third.
            with self.assertRaises(errors.CheckViolation), db.transaction():
                self.authorize_maintainer(db, self.first, other_person, authorizer=self.second)

    def test_reattributed_maintainer_keeps_the_earlier_person(self):
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.revoke_maintainer(db, self.proposer)
            self.authorize_maintainer(db, self.proposer, uuid4())
            # The approver is now attributed to the person the proposer had before.
            self.revoke_maintainer(db, self.approver)
            self.authorize_maintainer(db, self.approver, self.proposer_person)
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, self.second, self.proposer_person)
            change = self.request(db, self.second, uuid4())
            with self.assertRaises(StaffIdentityUnavailable):
                self.approve(db, change)
        self.assertEqual([row[6] for row in self.denials()], ["separation_of_duties"] * 2)

    def test_evidence_binds_an_inactive_account_without_reactivating_it(self):
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            db.execute("UPDATE core.user_account SET active = false WHERE id = %s", (self.second,))
            binding = self.change(db, self.second, person)
            self.assertEqual(self.resolve(db, self.second).binding_id, binding)
            self.change(db, self.second, person, "revoke", binding)
            self.assertEqual(db.execute("SELECT active, auth_epoch FROM core.user_account WHERE id = %s",
                                        (self.second,)).fetchone(), (False, 1))
            with self.assertRaises(StaffIdentityUnavailable):
                self.request(db, uuid4(), uuid4())

    def test_party_identity_survives_revocation_and_unknown_identity_fails_closed(self):
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db)
            binding = self.change(db, self.second, person)
            self.change(db, self.second, person, "revoke", binding)
            with self.assertRaises(StaffIdentityUnavailable):
                self.resolve(db, self.second)
            party = identity.resolve_staff_party(db, tenant_id=self.tenant, account_id=self.second)
            self.assertEqual((party.person_id, party.historical_person_ids), (str(person), frozenset({str(person)})))
            for unknown in (self.third, uuid4(), None):
                with self.assertRaises(StaffIdentityUnavailable):
                    identity.resolve_staff_party(db, tenant_id=self.tenant, account_id=unknown)

    def test_person_identifier_of_another_tenant_neither_blocks_nor_leaks(self):
        person = uuid4()
        with baseline.connect() as db:
            self.fixture.bind(db, self.fixture.other_tenant)
            db.execute("INSERT INTO int001_private.identity_staff_person VALUES (%s, %s)",
                       (self.fixture.other_tenant, person))
        with baseline.connect() as db:
            self.fixture.bind(db)
            self.change(db, self.first, person)
            self.assertEqual(self.resolve(db, self.first).historical_person_ids, frozenset({str(person)}))
