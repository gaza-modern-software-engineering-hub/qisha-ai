"""PR50 slices 3-4: assessor scores and reviewed competency decisions on PostgreSQL."""

from io import BytesIO
import hashlib
import json
from pathlib import Path
import re
import threading
import unittest
from uuid import uuid4

import support_competency as fixtures
from qisha.modules.m15.catalogue import message_catalogue
import test_s2_bl_013_rubric_postgres as rubric_tests

POSTGRES = rubric_tests.POSTGRES
if POSTGRES:
    import psycopg
    from qisha.modules.m01.contracts import Role
    from qisha.modules.m01.session import Identity

    definitions = rubric_tests.definitions

BASE = "/api/v1/definitions/"
SCORES = "/api/v1/assessor-scores"
DECISIONS = "/api/v1/competency-decisions"
CODES = ("correctness", "problem_solving", "quality")
# Pinned evaluator bodies. A behaviour change adds evaluate_v2; it never edits these.
PINNED = {"assessor_result": "2efa10a2dfa060f2", "check_rubric": "67b651caa3258b46", "check_text": "22b9523ea986840c",
          "decimal_value": "e3a7ffa0b5a44783", "evaluate_v1": "41184240a58a9aeb", "has_keys": "224e8924268883ab",
          "outcome": "552382699c643969", "permitted": "0ad1ed9541ce354f", "require": "564d55f769d64cac"}


@unittest.skipUnless(POSTGRES, "requires the guarded disposable PostgreSQL profile")
class CompetencyDecisionPostgresTests(unittest.TestCase):
    Lifecycle = rubric_tests.RubricLifecyclePostgresTests
    admin, request_definition = Lifecycle.admin, Lifecycle.request
    draft, submit, approve, approved = Lifecycle.draft, Lifecycle.submit, Lifecycle.approve, Lifecycle.approved
    sources, register_synthetic = Lifecycle.sources, Lifecycle.register_synthetic
    authorize_environment, close_environment = Lifecycle.authorize_environment, Lifecycle.close_environment

    @classmethod
    def setUpClass(cls):
        definitions.PostgresSkillDefinitionHTTPContracts.setUpClass()

    def request(self, method, path, actor, **options):
        return self.request_definition(method, path, actor, **options)

    def setUp(self):
        from qisha.composition import create_app, create_definitions_app, create_postgres_competency_app

        self.h = definitions.PostgresSkillDefinitionHTTPContracts()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.close_environment()
        self.persons = fixtures.StaffRegistry(self.h.fixture.connect, self.h.tenant_id)
        for identity in self.h.identities.values():
            self.bind_person(identity)
        self.trainer = self.h.trainer
        self.reviewer = self.h.step_up(self.h.reviewer)
        self.me = self.h.sign_in("me")
        self.app = create_app(
            sessions=self.h.sessions,
            definitions_app=create_definitions_app(self.h.make_handler()),
            competency_app=create_postgres_competency_app(
                open_application=self.h.preflight, session_policy=self.h.session_policy))
        self.first = self.person("assessor-1", Role.TRAINER, "assessor")
        self.second = self.person("assessor-2", Role.TRAINER, "assessor")
        self.third = self.person("assessor-3", Role.TRAINER, "assessor")
        self.register_synthetic()
        self.skill, self.instrument = self.sources()
        self.rubric = self.approved("rubrics", "SYN-A", fixtures.fixture_a(self.skill, self.instrument))[0]
        self.occurrence = self.new_occurrence("OCC-1", "2026-12-01T08:00:00Z")
        self.trainee, self.membership = self.enrol()
        self.grant(self.h.identities["reviewer"], "approval_review", "REVIEW_DECISION")

    # -- arrangement -------------------------------------------------------

    def bind_person(self, identity, person=None):
        return self.persons.bind(identity.user_id, person)

    def person_id(self, name):
        return self.admin("SELECT competency.person_of(%s, %s)",
                          (self.h.tenant_id, self.h.identities[name].user_id))[0]

    def person(self, name, role, duty, cohort=None, person=None):
        identity = Identity(self.h.tenant_id, str(uuid4()), role, 1)
        self.h.identities[name] = identity
        self.admin("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.h.tenant_id, identity.user_id))
        self.role(identity, role, cohort)
        self.duty(identity, duty, cohort)
        self.bind_person(identity, person)
        self.h.services[name] = self.h.fixture.m01_runtime(identity)[0]()
        return self.h.sign_in(name)

    def role(self, identity, role, cohort=None):
        self.admin("""INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id, cohort_id,
                validity, requested_by, approved_by, audit_ref)
            VALUES (%s, %s, %s, %s, %s, %s, tstzrange(clock_timestamp() - interval '1 minute', NULL), %s, %s, %s)""",
                   (self.h.tenant_id, uuid4(), identity.user_id, role.value, self.h.program_id,
                    cohort or self.h.cohort_id, self.h.fixture.requester, self.h.fixture.reviewer, uuid4()))

    def duty(self, identity, duty, cohort=None):
        self.admin("""INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, duty, validity)
            VALUES (%s, %s, %s, %s, %s, %s, tstzrange(clock_timestamp() - interval '1 minute', NULL))""",
                   (self.h.tenant_id, uuid4(), identity.user_id, self.h.program_id,
                    cohort or self.h.cohort_id, duty))

    def grant(self, identity, kind, purpose):
        """A current grant with the approval event that app.int001_current_grant requires."""
        tenant, grant, audit = self.h.tenant_id, uuid4(), uuid4()
        requester, approver = self.h.fixture.requester, self.h.fixture.reviewer
        with self.h.fixture.connect() as sql:
            sql.execute("SET session_replication_role = replica")
            sql.execute("""INSERT INTO gov.scoped_grant (tenant_id, id, subject_user_id, grant_type, program_id,
                    cohort_id, resource, purpose_code, validity, requested_by, approved_by, reason_ref, audit_ref,
                    grantee_role)
                VALUES (%s, %s, %s, %s, %s, %s, 'R12', %s,
                    tstzrange(clock_timestamp() - interval '1 minute', clock_timestamp() + interval '1 hour'),
                    %s, %s, %s, %s, %s)""", (tenant, grant, identity.user_id, kind, self.h.program_id,
                    self.h.cohort_id, purpose, requester, approver, uuid4(), audit, identity.role.value))
            sql.execute("""INSERT INTO audit.governance_authority_event (tenant_id, id, authority_id, actor_id,
                    occurred_at, event_type, version)
                VALUES (%s, %s, %s, %s, clock_timestamp(), 'grant.approved', 1)""",
                        (tenant, audit, grant, approver))

    def new_occurrence(self, code, opens_at, rubric=None, closes_at="2030-12-01T08:00:00Z", additional="assessor-3"):
        content = {"instrument_version_id": self.instrument, "rubric_version_id": rubric or self.rubric,
                   "occasion": code, "opens_at": opens_at, "closes_at": closes_at}
        if additional:
            content["additional_assessor_id"] = self.h.identities[additional].user_id
        return self.approved("assessment-occurrences", code, content, self.me)[0]

    def enrol(self):
        trainee, membership, roster = str(uuid4()), str(uuid4()), str(uuid4())
        tenant, program = self.h.tenant_id, self.h.program_id
        with self.h.fixture.connect() as sql:
            sql.execute("INSERT INTO core.roster_version (tenant_id, program_id, cohort_id, group_id, id) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (tenant, program, self.h.cohort_id, self.h.fixture.group, roster))
            sql.execute("INSERT INTO core.trainee_in_program (tenant_id, program_id, id, pseudo_id) "
                        "VALUES (%s, %s, %s, 'L2-PSEUDO-PR50')", (tenant, program, trainee))
            sql.execute("INSERT INTO core.roster_membership VALUES (%s, %s, %s, %s, %s, true)",
                        (tenant, program, roster, membership, trainee))
            sql.execute("UPDATE core.roster_version SET version = 2, frozen_at = clock_timestamp(), frozen_by = %s "
                        "WHERE tenant_id = %s AND id = %s", (self.h.identities["me"].user_id, tenant, roster))
        return trainee, membership

    # -- requests ----------------------------------------------------------

    def score(self, actor, code, value, *, occurrence=None, key=None):
        body = {"membership_id": self.membership, "instrument_version_id": self.instrument,
                "occurrence_id": occurrence or self.occurrence, "indicator_code": code,
                "rubric_version_id": self.rubric, "score": value}
        return self.call("POST", SCORES, actor, body, key=key)

    def rate(self, actor, values, **options):
        for code, value in zip(CODES, values):
            status, _, body = self.score(actor, code, str(value), **options)
            self.assertEqual(status, 201, body)

    def call(self, method, path, actor, body=None, *, key=None, query="", csrf=None):
        raw = b"" if body is None else json.dumps(body).encode()
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "CONTENT_LENGTH": str(len(raw)), "wsgi.input": BytesIO(raw), "CONTENT_TYPE": "application/json",
                   "HTTP_COOKIE": f"__Host-qisha_session={actor.identifier}", "HTTP_ORIGIN": definitions.ORIGIN,
                   "HTTP_SEC_FETCH_SITE": "same-origin",
                   "HTTP_X_CSRF_TOKEN": actor.csrf_token if csrf is None else csrf}
        if method == "POST":
            environ["HTTP_IDEMPOTENCY_KEY"] = key or str(uuid4())
        seen = {}
        payload = b"".join(self.app(environ, lambda status, headers: seen.update(
            status=int(status.split()[0]), headers={k.lower(): v for k, v in headers})))
        return seen["status"], seen["headers"], json.loads(payload)

    def evidence(self, actor=None, trainee=None):
        return self.call("GET", SCORES, actor or self.reviewer, query=(
            f"trainee_in_program_id={trainee or self.trainee}&rubric_version_id={self.rubric}"))

    def current_ids(self):
        status, _, body = self.evidence()
        self.assertEqual(status, 200, body)
        return [row["id"] for row in body["data"] if row["current"]]

    def decision_body(self, decision="reviewed_met", ids=None, code="competency_review_completed"):
        return {"trainee_in_program_id": self.trainee, "skill_version_id": self.skill,
                "rubric_version_id": self.rubric, "assessor_score_ids": ids or self.current_ids(),
                "decision": decision, "reason": {"code": code}}

    def decide(self, actor=None, *, key=None, **options):
        return self.call("POST", DECISIONS, actor or self.reviewer, self.decision_body(**options), key=key)

    def both_meet(self, **options):
        self.rate(self.first, (4, 3, 3), **options)
        self.rate(self.second, (3, 3, 4), **options)

    def count(self, table):
        return self.admin(f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (self.h.tenant_id,))[0]

    # -- behaviour ---------------------------------------------------------

    def test_two_assessors_then_an_independent_expert_decides(self):
        self.both_meet()
        status, headers, body = self.evidence()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["meta"]["synthetic"])
        self.assertEqual(body["page"], {"next_cursor": None, "has_more": False})
        self.assertIn("etag", headers)
        self.assertEqual({row["assessor"] for row in body["data"]}, {1, 2})
        self.assertEqual([(row["occurrence_id"], row["result"], row["current"]) for row in body["assessments"]],
                         [(self.occurrence, "eligible_met", True)])
        key = str(uuid4())
        request = self.decision_body()
        status, headers, decision = self.call("POST", DECISIONS, self.reviewer, request, key=key)
        self.assertEqual(status, 201, decision)
        self.assertEqual((decision["decision"], decision["meta"]["synthetic"], decision["needs_re_review"],
                          decision["decided_by_role"]), ("reviewed_met", True, False, "ExpertApprover"))
        status, headers, replay = self.call("POST", DECISIONS, self.reviewer, request, key=key)
        self.assertEqual((status, replay["id"], headers.get("idempotent-replayed")), (201, decision["id"], "true"))
        status, _, body = self.call("POST", DECISIONS, self.reviewer, {**request, "decision": "reviewed_not_met"},
                                    key=key)
        self.assertEqual((status, body["code"]), (409, "idempotency_key_reused"))
        status, headers, read = self.call("GET", DECISIONS + "/" + decision["id"], self.reviewer)
        self.assertEqual((status, read["meta"]["synthetic"]), (200, True), read)
        self.assertNotIn("synthetic", read)
        self.assertEqual(set(read["meta"]), {"privacy_level", "synthetic", "request_id"})
        self.assertIn("etag", headers)
        self.assertEqual(self.call("GET", DECISIONS + "/" + decision["id"], self.me)[0], 403)
        self.grant(self.h.identities["me"], "individual_quality", "QUALITY_ASSURANCE")
        self.assertEqual(self.call("GET", DECISIONS + "/" + decision["id"], self.me)[0], 200)
        self.assertEqual(self.call("GET", DECISIONS + "/" + str(uuid4()), self.reviewer)[0], 404)
        self.assertEqual(self.admin("""SELECT count(*) FILTER (WHERE event_type = 'assessment.assessor_scored'),
            count(*) FILTER (WHERE event_type = 'competency.decided') FROM audit.audit_event WHERE tenant_id = %s""",
                                    (self.h.tenant_id,)), (6, 1))
        # Authority is checked again before a stored outcome is replayed.
        self.admin("UPDATE core.staff_assignment SET validity = tstzrange(lower(validity), clock_timestamp()) "
                   "WHERE tenant_id = %s AND user_id = %s",
                   (self.h.tenant_id, self.h.identities["reviewer"].user_id))
        status, _, body = self.call("POST", DECISIONS, self.reviewer, request, key=key)
        self.assertEqual((status, body.get("id")), (403, None), body)

    def test_decision_needs_step_up_csrf_and_the_exact_current_evidence(self):
        self.both_meet()
        ids = self.current_ids()
        plain = self.h.sign_in("reviewer")
        status, _, body = self.decide(plain, ids=ids)
        self.assertEqual((status, body["code"]), (403, "reauth_required"))
        status, _, body = self.call("POST", DECISIONS, self.reviewer, self.decision_body(ids=ids), csrf="x")
        self.assertEqual((status, body["code"]), (403, "csrf_rejected"))
        self.assertEqual(self.decide(ids=ids[1:])[0], 409)
        self.assertEqual(self.decide(ids=ids + [str(uuid4())])[0], 409)
        self.assertEqual(self.decide(ids=ids, code="made_up")[0], 422)
        # An Expert may disagree downwards, but only with the coded judgement reason.
        self.assertEqual(self.decide(ids=ids, decision="reviewed_not_met")[0], 422)
        self.assertEqual(self.decide(ids=ids, decision="reviewed_not_met", code="competency_judgement_not_met")[0],
                         201)
        self.assertGreaterEqual(self.admin("SELECT count(*) FROM audit.audit_event WHERE tenant_id = %s AND "
                                           "outcome = 'denied' AND resource_type = 'R20'", (self.h.tenant_id,))[0], 5)

    def test_met_is_refused_on_evidence_that_does_not_meet(self):
        self.rate(self.first, (2, 4, 4))
        self.rate(self.second, (2, 4, 4))
        self.assertEqual(self.decide()[0], 409)
        self.assertEqual(self.decide(decision="reviewed_not_met")[0], 201)

    def test_scoring_refusals_fail_closed(self):
        self.assertEqual(self.score(self.trainer, "correctness", "4")[0], 403)
        self.assertEqual(self.score(self.reviewer, "correctness", "4")[0], 403)
        self.assertEqual(self.score(self.first, "correctness", "5")[0], 422)
        self.assertEqual(self.score(self.first, "correctness", "1/3")[0], 422)
        self.assertEqual(self.score(self.first, "unknown", "1")[0], 422)
        closed = self.new_occurrence("OCC-OLD", "2020-01-01T08:00:00Z", closes_at="2020-02-01T08:00:00Z")
        self.assertEqual(self.score(self.first, "correctness", "4", occurrence=closed)[0], 409)
        self.assertEqual(self.score(self.first, "correctness", "4", occurrence=str(uuid4()))[0], 409)
        key = str(uuid4())
        status, _, created = self.score(self.first, "correctness", "4", key=key)
        self.assertEqual((status, created["score"]["exact"], created["assessor_role"]), (201, "4", "Trainer"))
        status, headers, replay = self.score(self.first, "correctness", "4", key=key)
        self.assertEqual((status, replay["id"], headers.get("idempotent-replayed")), (201, created["id"], "true"))
        self.assertEqual(self.score(self.first, "correctness", "3")[0], 409)
        self.assertEqual(self.count("competency.assessor_score"), 1)

    def test_one_partial_submission_does_not_hold_a_slot(self):
        fourth = self.person("assessor-4", Role.TRAINER, "assessor")
        self.assertEqual(self.score(self.first, "quality", "4")[0], 201)
        self.assertEqual(self.score(self.first, "correctness", "4")[0], 201)
        self.both_meet_with(self.second, fourth)
        # Both slots are complete, so the first assessor can no longer complete a set.
        self.assertEqual(self.score(self.first, "problem_solving", "1")[0], 409)
        status, _, body = self.evidence()
        self.assertEqual(len(body["data"]), 8, body)
        self.assertEqual(sum(row["current"] for row in body["data"]), 6)
        self.assertEqual(self.decide()[0], 201)

    def test_one_person_with_two_accounts_is_one_assessor_and_cannot_review_itself(self):
        twin = self.person("assessor-1-twin", Role.TRAINER, "assessor", person=self.person_id("assessor-1"))
        self.rate(self.first, (4, 3, 3))
        status, _, body = self.score(twin, "correctness", "4")
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)
        self.rate(self.second, (3, 3, 4))
        ids = self.current_ids()
        expert = self.person("assessor-2-as-expert", Role.EXPERT_APPROVER, "reviewer",
                             person=self.person_id("assessor-2"))
        status, _, body = self.decide(self.h.step_up(expert), ids=ids)
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)

    def test_the_identity_registry_is_the_only_source_of_a_person(self):
        """A binding corrected after the ratings still separates the duties of the person."""
        self.assertIsNone(self.admin("SELECT to_regclass('competency.person_binding')")[0])
        self.both_meet()
        ids = self.current_ids()
        # The Expert's account turns out to belong to the first assessor.
        self.persons.bind(self.h.identities["reviewer"].user_id, self.person_id("assessor-1"), "correct")
        status, _, body = self.decide(ids=ids)
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)
        # Revoking a binding leaves an unknown person, who can do nothing.
        self.persons.bind(self.h.identities["assessor-3"].user_id, self.person_id("assessor-3"), "revoke")
        status, _, body = self.score(self.third, "correctness", "4")
        self.assertEqual((status, body["code"]), (403, "forbidden"), body)
        self.assertEqual(self.admin("SELECT reason_code FROM audit.audit_event WHERE tenant_id = %s "
                                    "ORDER BY occurred_at DESC LIMIT 1", (self.h.tenant_id,)), ("identity_unverified",))

    def test_two_assessors_who_prove_to_be_one_person_give_no_decision(self):
        self.both_meet()
        ids = self.current_ids()
        self.persons.bind(self.h.identities["assessor-2"].user_id, self.person_id("assessor-1"), "correct")
        self.assertEqual(self.decide(ids=ids)[0], 409)
        self.assertEqual(self.count("competency.decision"), 0)
        self.assertEqual(self.score(self.second, "correctness", "4", occurrence=self.new_occurrence(
            "OCC-2", "2026-12-02T08:00:00Z"))[0], 201)
        self.assertEqual(self.score(self.first, "correctness", "4", occurrence=self.admin(
            "SELECT occurrence_id::text FROM competency.assessor_score ORDER BY recorded_at DESC LIMIT 1")[0])[0], 403)

    def test_an_unbound_account_can_neither_score_nor_decide(self):
        self.both_meet()
        ids = self.current_ids()
        identity = Identity(self.h.tenant_id, str(uuid4()), Role.EXPERT_APPROVER, 1)
        self.h.identities["unbound"] = identity
        self.admin("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.h.tenant_id, identity.user_id))
        self.role(identity, Role.EXPERT_APPROVER)
        self.duty(identity, "reviewer")
        self.h.services["unbound"] = self.h.fixture.m01_runtime(identity)[0]()
        self.assertEqual(self.decide(self.h.step_up(self.h.sign_in("unbound")), ids=ids)[0], 403)

    def test_without_the_verification_environment_nothing_synthetic_is_recorded(self):
        self.both_meet()
        ids = self.current_ids()
        self.close_environment()
        self.assertEqual(self.score(self.third, "correctness", "4")[0], 409)
        self.assertEqual(self.decide(ids=ids)[0], 409)
        self.assertEqual(self.count("competency.decision"), 0)

    def test_classification_cannot_be_relabelled_and_history_reproduces(self):
        self.both_meet()
        status, _, decision = self.decide()
        self.assertEqual(status, 201, decision)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin("""INSERT INTO competency.assessor_score SELECT tenant_id, %s, program_id, cohort_id,
                    roster_id, membership_id, trainee_id, rubric_id, rubric_sha256, skill_id, instrument_id,
                    occurrence_id, 'other', value, assessor_id, person_id, false, recorded_at
                FROM competency.assessor_score LIMIT 1""", (uuid4(),))
        self.assertEqual(self.admin("""SELECT count(*) FROM audit.audit_event WHERE tenant_id = %s
            AND event_type IN ('assessment.assessor_scored', 'competency.decided')
            AND NOT 'synthetic' = ANY (versions)""", (self.h.tenant_id,))[0], 0)
        current = self.request("GET", BASE + "rubrics/" + self.rubric, self.trainer)[1]["etag"]
        self.assertEqual(self.request("POST", BASE + "rubrics/" + self.rubric + "/retire", self.reviewer,
                                      etag=current, body={"reason": {"code": "definition_no_longer_in_use"}})[0], 200)
        changed = fixtures.fixture_a(self.skill, self.instrument)
        changed["aggregate"]["threshold_percent"] = "99"
        self.approved("rubrics", "SYN-A-2", changed)
        self.assertEqual(self.admin("""SELECT competency.evaluate_v1(rubric_content, ratings) = outcome,
            outcome->>'state' FROM competency.decision WHERE id = %s""", (decision["id"],)), (True, "met"))
        self.assertEqual(self.call("GET", DECISIONS + "/" + decision["id"], self.reviewer)[2]["decision"],
                         "reviewed_met")

    def test_every_competency_table_is_confined_to_the_bound_tenant(self):
        self.both_meet()
        self.assertEqual(self.decide()[0], 201)
        rows = self.admin("""SELECT count(*), count(*) FILTER (WHERE p.qual = '(tenant_id = app.current_tenant())'
                AND p.with_check = p.qual)
            FROM pg_tables t LEFT JOIN pg_policies p ON (p.schemaname, p.tablename) = (t.schemaname, t.tablename)
            WHERE t.schemaname = 'competency' AND t.tablename <> 'reason_code'""")
        self.assertEqual(rows[0], rows[1], rows)
        # Without a tenant binding the owning role itself sees nothing.
        with self.h.fixture.connect() as sql:
            sql.execute("SET ROLE qisha_f05_03_owner")
            for table in ("assessor_score", "assessor_slot", "decision", "occurrence_order"):
                self.assertEqual(sql.execute(f"SELECT count(*) FROM competency.{table}").fetchone()[0], 0, table)

    def refusal(self, response):
        status, _, body = response
        return status, body.get("code")

    def audited(self):
        return self.admin("""SELECT reason_code, resource_id, versions FROM audit.audit_event
            WHERE tenant_id = %s AND outcome = 'denied' AND resource_type = 'R20'
            ORDER BY occurred_at DESC LIMIT 1""", (self.h.tenant_id,))

    def test_anything_recorded_in_a_later_occurrence_blocks_the_earlier_set(self):
        self.both_meet()
        ids = self.current_ids()
        later = self.new_occurrence("OCC-2", "2026-12-10T08:00:00Z")
        self.assertEqual(self.score(self.third, "quality", "4", occurrence=later)[0], 201)
        self.assertEqual(self.decide(ids=ids)[0], 409)
        self.assertEqual(self.audited(), ("missing_evidence", self.trainee, ["synthetic"]))
        self.assertEqual([row for row in self.evidence()[2]["data"] if row["current"]], [])

    def test_a_recorded_mandatory_failure_outside_a_slot_blocks_approval(self):
        self.both_meet()
        fourth = self.person("assessor-4", Role.TRAINER, "assessor")
        self.assertEqual(self.score(fourth, "correctness", "1")[0], 201)
        ids = self.current_ids()
        self.assertEqual(self.decide(ids=ids)[0], 409)
        self.assertEqual(self.audited()[0], "demonstrated_failure")
        self.assertEqual(self.decide(ids=ids, decision="reviewed_not_met", code="competency_judgement_not_met")[0],
                         201)

    def test_a_retired_occurrence_supports_no_decision(self):
        self.both_meet()
        ids = self.current_ids()
        path = BASE + "assessment-occurrences/" + self.occurrence
        current = self.request("GET", path, self.me)[1]["etag"]
        status, _, body = self.request("POST", path + "/retire", self.reviewer, etag=current,
                                       body={"reason": {"code": "definition_no_longer_in_use"}})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.decide(ids=ids)[0], 409)

    def test_an_unbound_trainer_or_assessor_account_closes_separation_of_duties(self):
        self.both_meet()
        ids = self.current_ids()
        ghost = str(uuid4())
        self.admin("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.h.tenant_id, ghost))
        self.duty(Identity(self.h.tenant_id, ghost, Role.TRAINER, 1), "trainer")
        self.assertEqual(self.refusal(self.decide(ids=ids)), (403, "forbidden"))
        self.assertEqual(self.refusal(self.score(self.third, "correctness", "4")), (403, "forbidden"))
        self.assertEqual(self.evidence()[0], 403)

    def test_an_occurrence_cannot_designate_an_unbound_or_unassigned_person(self):
        stranger = str(uuid4())
        self.admin("INSERT INTO core.user_account VALUES (%s, %s, 1, true)", (self.h.tenant_id, stranger))
        for number, designee in enumerate((stranger, self.h.identities["me"].user_id)):
            content = {"instrument_version_id": self.instrument, "rubric_version_id": self.rubric,
                       "occasion": "bad", "opens_at": "2026-12-01T08:00:00Z", "closes_at": "2030-12-01T08:00:00Z",
                       "additional_assessor_id": designee}
            path, etag, _ = self.draft("assessment-occurrences", f"BAD-{number}", content, self.me)
            etag = self.submit(path, etag, self.me)[1]["etag"]
            self.assertEqual(self.approve(path, etag)[0], 409)

    def test_a_designee_without_a_binding_never_breaks_scoring(self):
        with self.h.fixture.connect() as sql:
            sql.execute("SET session_replication_role = replica")
            sql.execute("""UPDATE defs.skill_version SET content_canonical = changed.text,
                    content = changed.text::jsonb,
                    content_sha256 = encode(sha256(convert_to(changed.text, 'UTF8')), 'hex')
                FROM (SELECT jsonb_set(content, '{additional_assessor_id}', to_jsonb(%s::text))::text AS text
                    FROM defs.skill_version WHERE id = %s) changed
                WHERE id = %s""", (str(uuid4()), self.occurrence, self.occurrence))
        self.both_meet()
        fourth = self.person("assessor-4", Role.TRAINER, "assessor")
        self.assertEqual([self.score(fourth, code, "3")[0] for code in CODES], [201, 201, 409])

    def test_the_expert_reads_a_decision_only_under_a_review_grant(self):
        self.both_meet()
        status, _, decision = self.decide()
        self.assertEqual(status, 201, decision)
        other = self.person("expert-2", Role.EXPERT_APPROVER, "reviewer")
        self.assertEqual(self.call("GET", DECISIONS + "/" + decision["id"], other)[0], 403)
        self.assertEqual(self.audited()[1], decision["id"])
        self.grant(self.h.identities["expert-2"], "approval_review", "REVIEW_DECISION")
        self.assertEqual(self.call("GET", DECISIONS + "/" + decision["id"], other)[0], 200)

    def test_reason_codes_come_from_the_bilingual_catalogue(self):
        with self.h.fixture.connect() as sql:
            rows = sql.execute("""SELECT status, code, label_en, label_ar, decision_reference, catalogue_id
                FROM competency.reason_code WHERE active ORDER BY status, code""").fetchall()
        self.assertEqual([row[:2] for row in rows], [
            ("reviewed_met", "competency_review_completed"), ("reviewed_not_met", "competency_judgement_not_met"),
            ("reviewed_not_met", "competency_review_completed")])
        for _, code, english, arabic, reference, catalogue in rows:
            self.assertEqual((catalogue, reference), ("m15.competency_decision", "PR50-controlled-amendment-A10"))
            self.assertEqual(message_catalogue("en")["status_dictionary"][code], english)
            self.assertEqual(message_catalogue("ar")["status_dictionary"][code], arabic)

    def test_score_responses_and_query_limits_follow_the_contract(self):
        status, _, body = self.score(self.first, "correctness", "4")
        self.assertEqual((status, body["meta"]["synthetic"], body["meta"]["privacy_level"]), (201, True, "L2"))
        self.assertNotIn("synthetic", body)
        self.assertEqual(self.refusal(self.call("GET", SCORES, self.reviewer, query="a=1&b=2&c=3&d=4&e=5")),
                         (400, "malformed_request"))

    def test_a_score_cannot_name_another_member_of_the_roster(self):
        self.assertEqual(self.score(self.first, "correctness", "4")[0], 201)
        other, membership = str(uuid4()), str(uuid4())
        with self.h.fixture.connect() as sql:
            sql.execute("SET session_replication_role = replica")
            program, roster = sql.execute("SELECT program_id, roster_id FROM competency.assessor_score").fetchone()
            sql.execute("INSERT INTO core.trainee_in_program (tenant_id, program_id, id, pseudo_id) "
                        "VALUES (%s, %s, %s, 'L2-PSEUDO-OTHER')", (self.h.tenant_id, program, other))
            sql.execute("INSERT INTO core.roster_membership VALUES (%s, %s, %s, %s, %s, true)",
                        (self.h.tenant_id, program, roster, membership, other))
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.admin("""INSERT INTO competency.assessor_score SELECT tenant_id, %s, program_id, cohort_id,
                    roster_id, %s, trainee_id, rubric_id, rubric_sha256, skill_id, instrument_id, occurrence_id,
                    'quality', value, assessor_id, person_id, synthetic, recorded_at
                FROM competency.assessor_score LIMIT 1""", (uuid4(), membership))

    def both_meet_with(self, one, two):
        self.rate(one, (4, 3, 3))
        self.rate(two, (3, 3, 4))

    def test_an_overall_only_split_needs_the_additional_assessor(self):
        self.rate(self.first, (4, 3, 3))
        self.rate(self.second, (3, 3, 3))
        status, _, body = self.evidence()
        self.assertEqual(body["assessments"][0]["reasons"], ["unresolved_disagreement"], body)
        self.assertEqual(self.decide(decision="reviewed_not_met")[0], 409)
        fourth = self.person("assessor-4", Role.TRAINER, "assessor")
        # Only the designated person may add the additional assessment.
        self.assertEqual([self.score(fourth, code, "3")[0] for code in CODES], [201, 201, 409])
        self.rate(self.third, (3, 3, 3))
        self.assertEqual(self.decide()[0], 409)
        self.assertEqual(self.decide(decision="reviewed_not_met")[0], 201)
        self.assertEqual(self.admin("SELECT strategy, additional_person = %s FROM competency.resolution "
                                    "WHERE tenant_id = %s", (self.person_id("assessor-3"), self.h.tenant_id)),
                         ("additional_assessor", True))

    def test_later_occurrences_flag_re_review_only_on_a_complete_set(self):
        later = self.new_occurrence("OCC-2", "2026-12-10T08:00:00Z")
        latest = self.new_occurrence("OCC-3", "2026-12-20T08:00:00Z")
        self.rate(self.first, (4, 4, 4))
        self.rate(self.second, (4, 4, 4))
        old_ids = self.current_ids()
        self.rate(self.first, (1, 1, 1), occurrence=later)
        self.rate(self.second, (1, 1, 1), occurrence=later)
        # The better earlier occurrence cannot be chosen.
        self.assertEqual(self.decide(ids=old_ids)[0], 409)
        status, _, first = self.decide(decision="reviewed_not_met")
        self.assertEqual(status, 201, first)
        self.assertEqual(self.score(self.third, "correctness", "4", occurrence=later)[0], 409)
        self.assertEqual(self.decide(decision="reviewed_not_met")[0], 409)
        self.rate(self.first, (4, 4, 4), occurrence=latest)
        read = lambda identifier: self.call("GET", DECISIONS + "/" + identifier, self.reviewer)[2]
        self.assertFalse(read(first["id"])["needs_re_review"])
        self.rate(self.second, (4, 4, 4), occurrence=latest)
        self.assertTrue(read(first["id"])["needs_re_review"])
        self.assertEqual(len({row["occurrence_id"] for row in self.evidence()[2]["data"]}), 3)
        status, _, second = self.decide()
        self.assertEqual(status, 201, second)
        self.assertEqual(str(self.admin("SELECT supersedes_id FROM competency.decision WHERE id = %s",
                                        (second["id"],))[0]), first["id"])
        self.assertFalse(read(second["id"])["needs_re_review"])

    def test_readers_and_scorers_stay_separate_across_role_switches(self):
        self.both_meet()
        self.assertEqual(self.evidence()[0], 200)
        identity = self.h.identities["reviewer"]
        self.role(identity, Role.TRAINER)
        self.duty(identity, "assessor")
        self.h.services["reviewer-as-trainer"] = self.h.fixture.m01_runtime(
            Identity(identity.tenant_id, identity.user_id, Role.TRAINER, 1))[0]()
        switched = self.h.sign_in("reviewer-as-trainer")
        later = self.new_occurrence("OCC-2", "2026-12-10T08:00:00Z")
        status, _, body = self.score(switched, "correctness", "4", occurrence=later)
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)
        # Having an assessor duty now closes the Expert's read as well.
        self.assertEqual(self.evidence()[0], 403)

    def test_an_assessor_cannot_become_the_decider(self):
        self.both_meet()
        ids = self.current_ids()
        identity = self.h.identities["assessor-1"]
        self.role(identity, Role.EXPERT_APPROVER)
        self.duty(identity, "reviewer")
        self.h.services["assessor-as-expert"] = self.h.fixture.m01_runtime(
            Identity(identity.tenant_id, identity.user_id, Role.EXPERT_APPROVER, 1))[0]()
        switched = self.h.step_up(self.h.sign_in("assessor-as-expert"))
        status, _, body = self.decide(switched, ids=ids)
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)

    def test_the_cohort_trainer_neither_scores_nor_decides(self):
        identity = self.h.identities["trainer"]
        self.duty(identity, "assessor")
        status, _, body = self.score(self.trainer, "correctness", "4")
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)
        self.both_meet()
        ids = self.current_ids()
        self.duty(self.h.identities["reviewer"], "trainer")
        status, _, body = self.decide(ids=ids)
        self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)

    def test_concurrent_first_decisions_leave_one_root_decision(self):
        self.both_meet()
        ids = self.current_ids()
        other = self.person("expert-2", Role.EXPERT_APPROVER, "reviewer")
        other = self.h.step_up(other)
        body = self.decision_body(ids=ids)
        statuses = []
        barrier = threading.Barrier(2)

        def run(actor):
            barrier.wait()
            statuses.append(self.call("POST", DECISIONS, actor, body)[0])

        threads = [threading.Thread(target=run, args=(actor,)) for actor in (self.reviewer, other)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(sorted(statuses), [201, 409])
        self.assertEqual(self.count("competency.decision"), 1)

    def test_a_retirement_in_progress_is_waited_for_and_closes_the_decision(self):
        self.both_meet()
        body = self.decision_body()
        statuses = []
        with self.h.fixture.connect() as sql:
            sql.execute("UPDATE defs.skill_version SET status = 'retired', version = version + 1 WHERE id = %s",
                        (self.rubric,))
            thread = threading.Thread(target=lambda: statuses.append(
                self.call("POST", DECISIONS, self.reviewer, body)[0]))
            thread.start()
            thread.join(2)
            self.assertTrue(thread.is_alive(), "the decision did not wait for the retirement")
        thread.join(30)
        self.assertEqual(statuses, [409])
        self.assertEqual(self.score(self.third, "correctness", "4")[0], 409)

    def test_evidence_is_immutable_and_linked_within_one_scope(self):
        self.both_meet()
        status, _, decision = self.decide()
        self.assertEqual(status, 201, decision)
        tables = ("competency.assessor_score", "competency.assessor_slot", "competency.decision",
                  "competency.decision_score", "competency.receipt", "competency.occurrence_order",
                  "competency.evidence_access", "competency.justification")
        for table in tables:
            with self.subTest(table):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    self.admin(f"DELETE FROM {table}")
                with self.h.fixture.connect() as sql:
                    sql.execute("SET ROLE qisha_f05_03_owner")
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        sql.execute(f"TRUNCATE {table} CASCADE")
        for table in ("defs.skill_version", "defs.synthetic_tenant", "defs.rubric_activation"):
            with self.subTest(table), self.h.fixture.connect() as sql:
                sql.execute("SET ROLE qisha_f05_03_owner")
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    sql.execute(f"TRUNCATE {table} CASCADE")
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin("UPDATE defs.skill_version SET content = content || '{\"title_en\":\"x\"}', "
                       "version = version + 1 WHERE id = %s", (self.rubric,))
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.admin("""INSERT INTO competency.decision_score
                SELECT tenant_id, decision_id, %s, trainee_id, rubric_id, occurrence_id, membership_id, synthetic
                FROM competency.decision_score LIMIT 1""", (uuid4(),))
        self.assertEqual(self.admin("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'competency' AND c.relkind = 'r' AND c.relname <> 'reason_code'
              AND NOT (c.relrowsecurity AND c.relforcerowsecurity)""")[0], 0)
        self.assertFalse(self.admin("SELECT has_table_privilege('qisha_app', 'competency.decision', 'SELECT')")[0])

    def test_tampered_canonical_content_stops_scoring(self):
        with self.h.fixture.connect() as sql:
            sql.execute("SET session_replication_role = replica")
            sql.execute("UPDATE defs.skill_version SET content_canonical = content_canonical || ' ' WHERE id = %s",
                        (self.rubric,))
        self.assertEqual(self.score(self.first, "correctness", "4")[0], 409)

    def test_program_scoped_rubric_is_refused(self):
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin("""INSERT INTO defs.skill_version (kind, tenant_id, id, program_id, namespace, code,
                    def_version, status, content, content_canonical, drafted_by, version)
                VALUES ('rubrics', %s, %s, %s, 'qisha', 'SYN-X', 'v1', 'draft', '{}', '{}', %s, 1)""",
                       (self.h.tenant_id, uuid4(), self.h.program_id, self.h.identities["trainer"].user_id))


UNDO_053 = """
    DROP FUNCTION app.m04_rubric_approver_independent(uuid, uuid);
    DROP FUNCTION passport.batch_limit(), app.m10_synthetic_label();
    DROP FUNCTION passport.passport_dimension_v(uuid, uuid, uuid);
    ALTER FUNCTION passport.passport_dimension_measured(uuid, uuid, uuid) RENAME TO passport_dimension_v;
    SET LOCAL session_replication_role = replica;
    DROP FUNCTION app.m10_record_score(text, text, text, jsonb), app.m10_read_scores(text, uuid, uuid),
        app.m10_decide(text, text, text, jsonb), app.m10_read_decision(text, uuid),
        app.m04_rubric_approvable(uuid), app.m04_occurrence_approvable(uuid);
    DELETE FROM defs.definition_reason_code WHERE catalogue_version = '1.2.0';
    SET LOCAL session_replication_role = origin;
    DROP SCHEMA competency CASCADE;
    DROP TABLE defs.synthetic_tenant, defs.rubric_activation, defs.verification_environment CASCADE;
    ALTER TABLE core.roster_membership DROP CONSTRAINT competency_member_trainee;
    ALTER TABLE defs.skill_version DROP CONSTRAINT competency_scope_check,
        DROP CONSTRAINT competency_cohort_check, DROP CONSTRAINT approved_rubric_scope;
    DROP FUNCTION defs.checked_definition_content(text, text), defs.batch2_links_current(defs.skill_version);
    ALTER FUNCTION defs.checked_definition_content_before_053(text, text) RENAME TO checked_definition_content;
    ALTER FUNCTION defs.batch2_links_current_before_053(defs.skill_version) RENAME TO batch2_links_current;
"""


@unittest.skipUnless(POSTGRES, "requires the guarded disposable PostgreSQL profile")
class UpgradeFromMainTests(unittest.TestCase):
    Lifecycle = rubric_tests.RubricLifecyclePostgresTests
    admin, request = Lifecycle.admin, Lifecycle.request
    draft, submit, approve, approved = Lifecycle.draft, Lifecycle.submit, Lifecycle.approve, Lifecycle.approved
    sources, register_synthetic = Lifecycle.sources, Lifecycle.register_synthetic
    authorize_environment, close_environment = Lifecycle.authorize_environment, Lifecycle.close_environment
    setUpClass = Lifecycle.__dict__["setUpClass"]

    def setUp(self):
        """The test replaces storage that later suites use, so they get an untouched copy of the database."""
        with rubric_tests.connect() as sql:
            port = sql.info.port

        def outside(*statements):
            with psycopg.connect(host="127.0.0.1", port=port, dbname="postgres", user="postgres",
                                 autocommit=True) as sql:
                for statement in statements:
                    sql.execute(statement)

        outside("CREATE DATABASE qisha_bl013_original TEMPLATE qisha_f05_03_test")
        self.addCleanup(
            outside, "DROP DATABASE qisha_f05_03_test WITH (FORCE)",
            "ALTER DATABASE qisha_bl013_original RENAME TO qisha_f05_03_test",
            "REVOKE CONNECT, TEMPORARY ON DATABASE qisha_f05_03_test FROM PUBLIC",
            "GRANT CONNECT ON DATABASE qisha_f05_03_test TO qisha_app, qisha_worker, qisha_int001_m01, qisha_dispatcher")
        self.Lifecycle.setUp(self)

    def test_the_competency_migrations_apply_over_populated_definitions(self):
        account = self.h.identities["me"].user_id
        sources = self.sources()
        local = Path(__file__).resolve().parents[1] / "infra" / "local"
        with self.h.fixture.connect() as sql:
            sql.execute(UNDO_053)
            for name in ("053_m10_competency.sql", "053_m10_competency_decisions.sql",
                         "059_m10_passport_competency.sql", "064_m10_passport_lineage.sql"):
                sql.execute((local / name).read_text(encoding="utf-8"))
        successor = (local / "069_m10_staff_identity.sql").read_text(encoding="utf-8")
        with self.h.fixture.connect() as sql:
            sql.execute("INSERT INTO competency.person_binding VALUES (%s, %s, %s, 'PR50-TEST')",
                        (self.h.tenant_id, account, uuid4()))
            with self.assertRaisesRegex(psycopg.errors.RaiseException, "staff identity registry first"):
                sql.execute(successor)
        with self.h.fixture.connect() as sql:
            sql.execute(successor)
        self.register_synthetic()
        identifier = self.approved("rubrics", "SYN-A", fixtures.fixture_a(*sources))[0]
        self.assertEqual(self.admin("SELECT competency.rubric_provenance(%s, %s)",
                                    (self.h.tenant_id, identifier))[0], "synthetic")


@unittest.skipUnless(POSTGRES, "requires the guarded disposable PostgreSQL profile")
class EvaluatorPinTests(unittest.TestCase):
    def test_evaluator_bodies_are_pinned(self):
        with rubric_tests.connect() as sql:
            found = {name: hashlib.sha256(body.replace("\r", "").encode()).hexdigest()[:16]
                     for name, body in sql.execute("""SELECT p.proname, p.prosrc FROM pg_proc p
                         JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'competency'
                         AND p.proname IN ('evaluate_v1', 'assessor_result', 'outcome', 'permitted', 'require',
                             'has_keys', 'decimal_value', 'check_text', 'check_rubric')""")}
        self.assertEqual(found, PINNED)


class CompetencySqlHygieneTests(unittest.TestCase):
    def test_competency_migrations_build_no_dynamic_sql(self):
        root = Path(__file__).resolve().parents[1] / "infra" / "local"
        files = sorted(root.glob("053_m10_competency*.sql"))
        self.assertEqual(len(files), 2)
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\bEXECUTE\s+(?!ON\b|FUNCTION\b)|\bformat\s*\(", text, re.I), path.name)


if __name__ == "__main__":
    unittest.main()
