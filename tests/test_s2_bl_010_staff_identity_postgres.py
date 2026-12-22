"""Guarded PostgreSQL tests for the institutional staff identity registry."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import os
import unittest

from psycopg import errors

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
                ref, capability_id = str(uuid4()), uuid4()
                db.execute("""
                    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id,
                                                   resource_type, resource_id, action, outcome)
                    VALUES (%s, %s, now(), 'staff_identity.maintainer_authorized', %s,
                            'staff_identity_maintainer', %s, 'A', 'succeeded')
                """, (self.tenant, ref, str(self.approver), str(capability_id)))
                db.execute("""
                    INSERT INTO int001_private.identity_staff_maintainer
                        (tenant_id, id, account_id, person_id, validity, authorization_sha256, authorization_audit_id)
                    VALUES (%s, %s, %s, %s, tstzrange(now()-interval '1 day', now()+interval '1 day'), %s, %s)
                """, (self.tenant, capability_id, actor, person, bytes(32), ref))

    def request(self, db, target, person, operation="provision", prior=None, *, actor=None, csrf=None):
        proof, token = self.proofs[actor or self.proposer]
        return request_staff_identity(
            db, session_proof=proof, csrf_proof=token if csrf is None else csrf, account_id=target,
            person_id=person, operation=operation, expected_binding_id=prior,
            evidence_sha256=bytes(range(32)),
        )

    def approve(self, db, request, actor=None):
        proof, csrf = self.proofs[actor or self.approver]
        return approve_staff_identity(db, session_proof=proof, csrf_proof=csrf, request_id=request)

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
