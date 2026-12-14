"""Red contracts for W04-03 P-10..P-14 (AC-002, AC-003, AC-204).

All fixture identities, credentials, scopes and records are authored synthetic L2
test data. Run against the local HTTP adapter with real M01 cookies and CSRF.

The P-10 revocation probe exercises the M03 path on the same active session.
Product-wide per-request authorization, including grants and canonical assignment
resolution, needs S1-BL-023. The persistent scoped P-08 repeat-read and RLS
verification need S1-BL-024 plus the shared assignment authority. These local
tests do not establish either integration or verify the W03 results endpoint.
"""

import unittest
from datetime import timedelta
from importlib import import_module
from uuid import UUID, uuid4

from test_f05_04_session import NOW, ORIGIN, POLICY, SYNTHETIC_PASSWORD
from test_s1_bl_001_program_create import LOCAL_PROGRAM, TENANT_A, TENANT_B, fixture_id

from qisha.modules.m01 import session
from qisha.modules.m01.contracts import Role
from qisha.modules.m02.cohort_staff_access import LocalCohortStaffAccess
from qisha.modules.m12.contracts import AuditOutcome


MODULE = "qisha.modules.m03.cohort_staff_http"
COHORT = fixture_id("batch-3-cohort")
SIBLING = fixture_id("batch-3-sibling")
OUTSIDE = fixture_id("batch-3-outside")
OTHER_PROGRAM = fixture_id("batch-3-other-program")
MANAGER = fixture_id("batch-3-manager")
TRAINER = fixture_id("batch-3-trainer")
FOREIGN_TRAINER = fixture_id("batch-3-foreign-trainer")
ASSIGNMENT = {
    "user_id": TRAINER,
    "duty": "trainer",
    "valid_from": "2030-01-01T00:00:00Z",
    "valid_to": "2030-01-02T00:00:00Z",
}
GROUP = {"group_code": "L2-BATCH3-GROUP"}


def groups(cohort):
    return f"/api/v1/cohorts/{cohort}/groups"


def staff(cohort):
    return f"/api/v1/cohorts/{cohort}/staff-assignments"


class CohortGroupAndStaffContracts(unittest.TestCase):
    def setUp(self):
        self.events = []
        identities = {
            handle: session.Identity(tenant, user, role, 1)
            for handle, tenant, user, role in (
                ("manager", TENANT_A, MANAGER, Role.TRAINING_MANAGER),
                ("trainer", TENANT_A, TRAINER, Role.TRAINER),
                ("foreign-trainer", TENANT_B, FOREIGN_TRAINER, Role.TRAINER),
            )
        }
        accounts = {(actor.tenant_id, actor.user_id): actor for actor in identities.values()}
        factor = "L2-batch-3-factor"
        self.sessions = session.SessionService(
            policy=session.SessionPolicy(**{**POLICY, "mfa_option": session.MfaOption.TOTP}),
            clock=lambda: NOW,
            current_identity=lambda tenant, user: accounts.get((tenant, user)),
            authenticate=lambda handle, password: (
                identities.get(handle) if password == SYNTHETIC_PASSWORD else None
            ),
            reauthenticate_identity=lambda identity, password: False,
            verify_factor=lambda identity, option, proof: proof == factor,
            record_event=self.events.append,
        )
        self.manager = self.sign_in("manager", factor=factor)
        self.trainer = self.sign_in("trainer")
        cohorts = {
            (TENANT_A, cohort): {"id": cohort, "program_id": program}
            for cohort, program in (
                (COHORT, LOCAL_PROGRAM), (SIBLING, LOCAL_PROGRAM), (OUTSIDE, OTHER_PROGRAM)
            )
        }
        assignments = {}
        for cohort in (COHORT, SIBLING):
            assignment_id = fixture_id(f"batch-3-manager-{cohort}")
            assignments[TENANT_A, assignment_id] = {
                **ASSIGNMENT,
                "id": assignment_id,
                "user_id": MANAGER,
                "cohort_id": cohort,
                "duty": "manager",
                "revoked_at": None,
                "version": 1,
            }

        # Inject the M02 access adapter as in the existing P-02/P-07 fixture.
        try:
            adapter = import_module(MODULE)
        except ModuleNotFoundError as error:
            if error.name != MODULE:
                raise
            self.fail("Red: the M03 P-10..P-14 group and staff HTTP adapter is missing.")
        self.handle = adapter.create_cohort_staff_handler(
            access=LocalCohortStaffAccess(self.sessions, self.events.append),
            clock=lambda: NOW,
            cohorts=cohorts,
            resolve_staff=lambda tenant, user: accounts.get((tenant, user)),
            groups={},
            staff_assignments=assignments,
            record_audit=self.events.append,
            replay_ttl=timedelta(minutes=5),
        )

    def sign_in(self, handle, *, factor=None):
        pre = self.sessions.issue_pre_session()
        result = self.sessions.sign_in(
            pre_session_id=pre.identifier,
            handle=handle,
            password=SYNTHETIC_PASSWORD,
            proof=session.RequestProof(pre.csrf_token, ORIGIN, None, "same-origin"),
        )
        if factor is not None:
            self.assertIs(result.status, session.SessionStatus.MFA_PENDING)
            pending = result.session
            result = self.sessions.complete_mfa(
                pending.identifier, factor,
                session.RequestProof(pending.csrf_token, ORIGIN, None, "same-origin"),
            )
        self.assertIs(result.status, session.SessionStatus.ACTIVE)
        return result.session

    def request(self, method, path, actor, body=None, *, if_match=None):
        headers = {
            "Accept-Language": "en",
            "Cookie": f"__Host-qisha_session={actor.identifier}",
        }
        if method == "POST":
            headers.update({
                "Content-Type": "application/json",
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
                "X-CSRF-Token": actor.csrf_token,
            })
            if path.endswith("/revoke"):
                if if_match is not None:
                    headers["If-Match"] = if_match
            else:
                headers["Idempotency-Key"] = str(uuid4())
        status, response_headers, payload = self.handle(method, path, headers, body)
        return status, {key.lower(): value for key, value in response_headers.items()}, payload

    def assert_problem(self, response, expected_status, code=None):
        status, headers, body = response
        self.assertEqual(status, expected_status, body)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/problem+json")
        self.assertEqual(body["status"], expected_status)
        if code is not None:
            self.assertEqual(body["code"], code)
        self.assertNotIn("data", body)
        self.assertNotIn("etag", headers)

    def assert_record(self, response, expected_status, expected_fields):
        status, headers, body = response
        self.assertEqual(status, expected_status, body)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/json")
        self.assertEqual(str(UUID(body["id"])), body["id"])
        for field, value in expected_fields.items():
            self.assertEqual(body[field], value, field)
        self.assertNotIn("tenant_id", body)
        return body

    def rows(self, path, actor):
        status, headers, body = self.request("GET", path, actor)
        self.assertEqual(status, 200, body)
        self.assertEqual(headers["content-type"].split(";", 1)[0], "application/json")
        self.assertEqual(body["meta"]["privacy_level"], "L2")
        self.assertIs(body["meta"]["synthetic"], True)
        self.assertTrue(body["meta"]["request_id"])
        self.assertIsInstance(body["page"], dict)
        self.assertIsInstance(body["data"], list)
        return body["data"]

    def create_group(self, cohort):
        return self.assert_record(
            self.request("POST", groups(cohort), self.manager, GROUP),
            201, {**GROUP, "cohort_id": cohort},
        )

    def create_assignment(self):
        response = self.request("POST", staff(COHORT), self.manager, ASSIGNMENT)
        row = self.assert_record(response, 201, {**ASSIGNMENT, "cohort_id": COHORT})
        self.assertIsNone(row.get("revoked_at"))
        return row, response[1]

    def event_count(self, event_type):
        return sum(event.event_type == event_type for event in self.events)

    def test_p11_create_and_p10_list_group_in_parent_cohort(self):
        created = self.create_group(COHORT)
        sibling = self.create_group(SIBLING)
        self.assertNotEqual(created["id"], sibling["id"])
        for cohort, row in ((COHORT, created), (SIBLING, sibling)):
            with self.subTest(cohort=cohort):
                listed, = self.rows(groups(cohort), self.manager)
                self.assertEqual(listed["id"], row["id"])
                self.assertEqual(listed["cohort_id"], cohort)
                self.assertEqual(listed["group_code"], GROUP["group_code"])

    def test_p11_duplicate_code_with_fresh_key_is_conflict_without_second_write(self):
        created = self.create_group(COHORT)
        self.assert_problem(self.request("POST", groups(COHORT), self.manager, GROUP), 409)
        self.assertEqual([row["id"] for row in self.rows(groups(COHORT), self.manager)],
                         [created["id"]])
        self.assertEqual(self.event_count("group.created"), 1)

    def test_p13_assign_in_scope_and_p12_list_own_assignment(self):
        created, _ = self.create_assignment()
        listed = [row["id"] for row in self.rows(staff(COHORT), self.manager)]
        self.assertIn(created["id"], listed)
        self.assertNotIn(created["id"], [row["id"] for row in self.rows(staff(SIBLING), self.manager)])
        self.assert_problem(self.request("GET", staff(SIBLING), self.trainer), 404, "not_found")
        owned, = self.rows(staff(COHORT), self.trainer)
        self.assertEqual(owned["id"], created["id"])
        self.assertEqual(owned["user_id"], TRAINER)
        self.assertEqual(self.event_count("assignment.granted"), 1)

    def test_p13_rejects_assignment_outside_manager_scope_or_to_foreign_staff(self):
        before = self.rows(staff(COHORT), self.manager)
        self.assert_problem(
            self.request("POST", staff(OUTSIDE), self.manager, ASSIGNMENT), 404, "not_found"
        )
        self.assert_problem(
            self.request("POST", staff(COHORT), self.manager,
                         {**ASSIGNMENT, "user_id": FOREIGN_TRAINER}), 404, "not_found"
        )
        self.assertCountEqual(self.rows(staff(COHORT), self.manager), before)
        self.assertEqual(self.event_count("assignment.granted"), 0)

    def test_p13_overlapping_same_duty_is_conflict_without_second_write(self):
        created, _ = self.create_assignment()
        overlap = {
            **ASSIGNMENT,
            "valid_from": "2030-01-01T12:00:00Z",
            "valid_to": "2030-01-03T00:00:00Z",
        }
        self.assert_problem(self.request("POST", staff(COHORT), self.manager, overlap), 409)
        self.assertEqual([row["id"] for row in self.rows(staff(COHORT), self.manager)
                          if row["user_id"] == TRAINER], [created["id"]])
        self.assertEqual(self.event_count("assignment.granted"), 1)

    def test_p13_rejects_self_assignment_as_reviewer(self):
        before = self.rows(staff(COHORT), self.manager)
        self.assert_problem(
            self.request("POST", staff(COHORT), self.manager,
                         {**ASSIGNMENT, "user_id": MANAGER, "duty": "reviewer"}),
            403, "separation_of_duties",
        )
        self.assertCountEqual(self.rows(staff(COHORT), self.manager), before)
        self.assertEqual(self.event_count("assignment.granted"), 0)

    def test_p14_revocation_denies_very_next_p10_read_on_same_session(self):
        group = self.create_group(COHORT)
        self.assert_problem(self.request("GET", groups(COHORT), self.trainer), 404, "not_found")
        assignment, headers = self.create_assignment()
        self.assertEqual([row["id"] for row in self.rows(groups(COHORT), self.trainer)],
                         [group["id"]])

        path = f"/api/v1/staff-assignments/{assignment['id']}/revoke"
        # The general W04-03 mutation contract supplies the strong version ETag.
        # The synthetic reason fixture is not a product reason-catalog decision.
        decision = {"reason": {"code": "admin_revoke"}}
        etag = headers["etag"]
        self.assertRegex(etag, r'^"[^"]+"$')
        self.assert_problem(self.request("POST", path, self.manager, decision), 428)
        self.assert_problem(
            self.request("POST", path, self.manager, decision, if_match='"l2-stale"'), 412
        )
        self.assertEqual([row["id"] for row in self.rows(groups(COHORT), self.trainer)],
                         [group["id"]])

        revoked = self.request("POST", path, self.manager, decision, if_match=etag)
        before_denial = len(self.events)
        next_read = self.request("GET", groups(COHORT), self.trainer)
        self.assert_problem(next_read, 404, "not_found")
        denial, = (
            event for event in self.events[before_denial:]
            if event.outcome is AuditOutcome.DENIED and event.actor_id == TRAINER
        )
        self.assertEqual(denial.event_type, "access.decision")
        self.assertEqual(denial.reason_code, "scope_denied")
        self.assertIsNone(denial.resource_id)
        self.assertIsNone(denial.reference)
        self.assertNotIn(self.trainer.identifier, repr(denial))
        self.assertNotIn(self.trainer.csrf_token, repr(denial))
        self.assertIsNotNone(self.sessions.current(self.trainer.identifier))

        updated = self.assert_record(revoked, 200, {"id": assignment["id"], "user_id": TRAINER})
        self.assertTrue(updated["revoked_at"])
        self.assertGreater(updated["version"], assignment["version"])
        self.assertNotEqual(revoked[1]["etag"], etag)
        self.assertEqual(self.event_count("assignment.revoked"), 1)
        self.assertEqual([row["id"] for row in self.rows(groups(COHORT), self.manager)],
                         [group["id"]])
