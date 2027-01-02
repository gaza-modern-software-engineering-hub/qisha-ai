"""PR50 slices 1-2 on PostgreSQL: evaluator, rubric lifecycle, synthetic and activation gates."""

from fractions import Fraction
from io import BytesIO
import json
import os
import threading
import unittest
from uuid import uuid4

import support_competency as fixtures

# A person comes only from the staff identity registry, which the -Recommendations migrations hold.
POSTGRES = os.environ.get("QISHA_BL025_POSTGRES") == os.environ.get("QISHA_BL010_PG") == "1"
if POSTGRES:
    import psycopg
    from psycopg.types.json import Jsonb

    import test_qisha_int001_authority as authority_tests
    import test_s1_bl_004_skill_definitions_red as definitions

BASE = "/api/v1/definitions/"


def connect():
    return authority_tests.AuthorityFoundationTests().connect()


def _reason(code):
    return {"reason": {"code": code}}


@unittest.skipUnless(POSTGRES, "requires the guarded disposable PostgreSQL profile")
class CompetencyEvaluatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        authority_tests.AuthorityFoundationTests.setUpClass()

    def evaluate(self, rubric, ratings):
        with connect() as sql:
            return sql.execute("SELECT competency.evaluate_v1(%s, %s)", (Jsonb(rubric), Jsonb(ratings))).fetchone()[0]

    def assertOutcome(self, outcome, result, *reasons):
        self.assertEqual((outcome["result"], outcome["reasons"]), (result, list(reasons)), outcome)

    def percents(self, outcome):
        return [Fraction(n) / Fraction(d) for n, d in (row["percent"].split("/") for row in outcome["assessors"])]

    def test_offset_minimum_normalizes_exactly(self):
        rubric = fixtures.fixture_offset()
        ratings = lambda *values: [fixtures.rating("a1", zip(("accuracy", "pace", "care"), values))]
        outcome = self.evaluate(rubric, ratings("3.5", "3.5", "3.5"))
        self.assertEqual((outcome["state"], self.percents(outcome)), ("met", [Fraction(125, 2)]))
        outcome = self.evaluate(rubric, ratings("3.5", "3.5", "3"))
        self.assertEqual((outcome["state"], self.percents(outcome)), ("demonstrated_failure", [Fraction(175, 3)]))
        self.assertEqual(self.evaluate(rubric, ratings("0.5", "3", "3"))["state"], "invalid_evidence")

    def test_binary_three_assessors_and_the_four_findings(self):
        rubric = fixtures.fixture_c()
        rate = lambda name, a, b, **extra: fixtures.rating(name, {"isolated": a, "verified": b}, **extra)
        three = [rate("a1", "1", "1"), rate("a2", "1", "1"), rate("a3", "1", "1")]
        self.assertEqual(self.evaluate(rubric, three)["state"], "met")
        self.assertEqual(self.evaluate(rubric, three[:2])["state"], "missing_evidence")
        self.assertEqual(self.evaluate(rubric, three[:2] + [rate("a3", "1", "2")])["state"], "invalid_evidence")
        failed = [rate(name, "0", "1") for name in ("a1", "a2", "a3")]
        self.assertEqual(self.evaluate(rubric, failed)["state"], "demonstrated_failure")
        split = three[:2] + [rate("a3", "0", "1")]
        self.assertEqual(self.evaluate(rubric, split)["state"], "unresolved_disagreement")
        # Two against two with the additional rating stays open: it never overrides two originals.
        outcome = self.evaluate(rubric, split + [rate("a4", "0", "1", additional=True)])
        self.assertEqual(outcome["state"], "unresolved_disagreement", outcome)
        outcome = self.evaluate(rubric, split + [rate("a4", "1", "1", additional=True)])
        self.assertEqual(outcome["state"], "met", outcome)
        rubric["resolution"] = {"method": "none"}
        self.assertEqual(self.evaluate(rubric, split + [rate("a4", "1", "1", additional=True)])["state"],
                         "unresolved_disagreement")

    def verdict(self, originals, additional, required=None):
        """Binary rubric: each entry is the value an assessor gave the first indicator."""
        rubric = fixtures.fixture_c()
        rubric["assessors"]["required"] = required or len(originals)
        rows = [fixtures.rating(f"a{n}", {"isolated": value, "verified": "1"}) for n, value in enumerate(originals)]
        rows.append(fixtures.rating("x", {"isolated": additional, "verified": "1"}, additional=True))
        return self.evaluate(rubric, rows)

    def test_the_majority_of_all_ratings_decides_each_disputed_indicator(self):
        met, failed, open_ = "met", "demonstrated_failure", "unresolved_disagreement"
        for originals, additional, expected in (
                ("110", "1", met), ("110", "0", open_), ("001", "0", failed), ("001", "1", open_),
                ("1100", "1", met), ("1100", "0", failed), ("1110", "0", met), ("0001", "1", failed),
                ("11110", "0", met), ("00001", "1", failed), ("11100", "0", open_), ("11100", "1", met),
                ("00011", "1", open_), ("00011", "0", failed)):
            with self.subTest(originals=originals, additional=additional):
                outcome = self.verdict(list(originals), additional)
                self.assertEqual(outcome["state"], expected, outcome)

    def test_resolution_compares_numbers_and_keeps_every_original_result(self):
        rubric = fixtures.fixture_a()
        rows = fixtures.code_ratings((4, 4, 4), (1, 4, 4), third=(4, 4, 4))
        rows[2]["values"] = {"correctness": "4.0", "problem_solving": "4", "quality": "4"}
        outcome = self.evaluate(rubric, rows)
        self.assertEqual((outcome["state"], outcome["resolved"]), ("met", {"correctness": "4"}), outcome)
        # The dissenting assessor keeps the result of their own ratings.
        self.assertEqual([row["met"] for row in outcome["assessors"]], [True, False, True])

    def test_fixture_a_weighted_scenarios(self):
        rubric = fixtures.fixture_a()
        outcome = self.evaluate(rubric, fixtures.code_ratings((4, 3, 3), (3, 3, 4)))
        self.assertOutcome(outcome, "eligible_met")
        self.assertEqual(self.percents(outcome), [Fraction(85), Fraction(325, 4)])
        # Threshold 80 percent is met, but correctness is mandatory.
        self.assertOutcome(self.evaluate(rubric, fixtures.code_ratings((2, 4, 4), (2, 4, 4))),
                           "eligible_not_met", "mandatory_not_met")
        self.assertOutcome(self.evaluate(rubric, fixtures.code_ratings((3, 2, 2), (3, 2, 2))),
                           "eligible_not_met", "threshold_not_met")

    def test_threshold_is_exact(self):
        for threshold, result in (("81.25", "eligible_met"), ("81.2501", "eligible_not_met")):
            rubric = fixtures.fixture_a()
            rubric["aggregate"]["threshold_percent"] = threshold
            self.assertEqual(self.evaluate(rubric, fixtures.code_ratings((3, 3, 4), (3, 3, 4)))["result"], result)

    def test_disagreement_is_never_averaged(self):
        rubric = fixtures.fixture_a()
        pair = ((4, 3, 3), (4, 1, 3))
        for third, expected in (
                (None, ("blocked", "unresolved_disagreement")),
                ((4, 3, 3), ("eligible_met",)),
                ((4, 2, 3), ("blocked", "unresolved_disagreement")),
                # Contradicts a mandatory pass the two originals agree on.
                ((2, 3, 3), ("blocked", "unresolved_disagreement"))):
            with self.subTest(third=third):
                outcome = self.evaluate(rubric, fixtures.code_ratings(*pair, third=third))
                self.assertOutcome(outcome, *expected)
                self.assertEqual(outcome["disputed"], ["problem_solving"])
        rubric["resolution"] = {"method": "none"}
        self.assertOutcome(self.evaluate(rubric, fixtures.code_ratings(*pair, third=(4, 3, 3))),
                           "blocked", "unresolved_disagreement")

    def test_pass_and_overall_splits_are_disputes_within_tolerance(self):
        rubric = fixtures.fixture_a()
        mandatory = self.evaluate(rubric, fixtures.code_ratings((3, 4, 4), (2, 4, 4)))
        self.assertOutcome(mandatory, "blocked", "unresolved_disagreement")
        self.assertEqual(mandatory["disputed"], ["correctness"])
        overall = ((4, 3, 3), (3, 2, 3))
        self.assertOutcome(self.evaluate(rubric, fixtures.code_ratings(*overall)), "blocked", "unresolved_disagreement")
        self.assertOutcome(self.evaluate(rubric, fixtures.code_ratings(*overall, third=(4, 3, 3))), "eligible_met")
        self.assertOutcome(self.evaluate(rubric, fixtures.code_ratings(*overall, third=(3, 2, 3))),
                           "eligible_not_met", "threshold_not_met")

    def test_fixture_b_mandatory_scenarios(self):
        rubric = fixtures.fixture_b()
        ratings = fixtures.safety_ratings
        outcome = self.evaluate(rubric, ratings({}, {}))
        self.assertOutcome(outcome, "eligible_met")
        self.assertEqual([row["percent"] for row in outcome["assessors"]], [None, None])
        failed = {"hazard_identification": "1"}
        self.assertOutcome(self.evaluate(rubric, ratings(failed, failed)), "eligible_not_met", "mandatory_not_met")
        self.assertOutcome(self.evaluate(rubric, ratings({}, failed)), "blocked", "unresolved_disagreement")
        self.assertOutcome(self.evaluate(rubric, ratings({}, failed, third=failed)),
                           "eligible_not_met", "mandatory_not_met")
        self.assertOutcome(self.evaluate(rubric, ratings({}, failed, third={})), "eligible_met")
        self.assertOutcome(self.evaluate(rubric, ratings({}, failed, third={"hazard_identification": "0"})),
                           "blocked", "unresolved_disagreement")
        self.assertOutcome(self.evaluate(rubric, ratings({"emergency_procedure": None}, {})),
                           "blocked", "missing_evidence")

    def test_ordinal_scale_uses_level_order_and_steps(self):
        rubric = fixtures.ordinal_document()
        ratings = fixtures.safety_ratings
        one_step = {"hazard_identification": "1"}
        self.assertOutcome(self.evaluate(rubric, ratings({}, one_step)), "eligible_met")
        two_steps = {"hazard_identification": "0"}
        self.assertOutcome(self.evaluate(rubric, ratings({}, two_steps)), "blocked", "unresolved_disagreement")
        self.assertOutcome(self.evaluate(rubric, ratings({}, two_steps, third=two_steps)),
                           "eligible_not_met", "mandatory_not_met")
        # A third rating is ignored when nothing is disputed.
        self.assertOutcome(self.evaluate(rubric, ratings({}, {}, third=two_steps)), "eligible_met")

    def test_optional_indicator_never_blocks_or_needs_resolution(self):
        rubric = fixtures.fixture_b()
        differing = self.evaluate(rubric, fixtures.safety_ratings({}, {"workplace_organization": "0"}))
        self.assertOutcome(differing, "eligible_met")
        self.assertEqual((differing["disputed"], differing["advisory"]), ([], ["workplace_organization"]))
        absent = self.evaluate(rubric, fixtures.safety_ratings({"workplace_organization": None}, {}))
        self.assertOutcome(absent, "eligible_met")

    def test_counts_and_evidence_fail_closed(self):
        rubric = fixtures.fixture_a()
        good = fixtures.code_ratings((4, 3, 3), (4, 3, 3))
        self.assertOutcome(self.evaluate(rubric, good[:1]), "blocked", "insufficient_assessors")
        self.assertOutcome(self.evaluate(rubric, []), "blocked", "insufficient_assessors")
        cases = {
            "extra primary": fixtures.code_ratings((4, 3, 3), (4, 3, 3), (4, 3, 3)),
            "two additional": good + [fixtures.code_ratings((4, 3, 3), third=(4, 3, 3))[-1],
                                      {**good[0], "assessor": "a8", "additional": True}],
            "same assessor twice": [good[0], good[0]],
            "above scale": fixtures.code_ratings((5, 3, 3), (4, 3, 3)),
            "off step": fixtures.code_ratings(("3.5", 3, 3), (4, 3, 3)),
            "not a number": fixtures.code_ratings(("NaN", 3, 3), (4, 3, 3)),
            "unknown indicator": [good[0], {**good[1], "values": {**good[1]["values"], "extra": "1"}}],
        }
        for name, ratings in cases.items():
            with self.subTest(name):
                self.assertOutcome(self.evaluate(rubric, ratings), "blocked", "invalid_evidence")

    def test_one_and_three_assessor_plans(self):
        documents = fixtures.valid_documents()
        self.assertOutcome(self.evaluate(documents["single"], fixtures.code_ratings((4, 3, 3))), "eligible_met")
        three = documents["three"]
        self.assertOutcome(self.evaluate(three, fixtures.code_ratings((4, 3, 3), (4, 3, 3), (4, 4, 3))),
                           "eligible_met")
        self.assertOutcome(self.evaluate(three, fixtures.code_ratings((4, 3, 3), (4, 3, 3), (4, 1, 3))),
                           "blocked", "unresolved_disagreement")

    def test_sql_validator_agrees_with_the_application(self):
        for name, document in fixtures.valid_documents().items():
            with self.subTest(name), connect() as sql:
                sql.execute("SELECT competency.check_rubric(%s)", (Jsonb(document),))
        for name, document in fixtures.invalid_documents().items():
            with self.subTest(name), connect() as sql:
                with self.assertRaises(psycopg.errors.CheckViolation):
                    sql.execute("SELECT competency.check_rubric(%s)", (Jsonb(document),))
                sql.rollback()
                self.assertOutcome(self.evaluate(document, []), "blocked", "invalid_configuration")

    def test_application_role_cannot_evaluate_or_open_the_gates(self):
        with connect() as sql:
            row = sql.execute("""
                SELECT has_function_privilege('qisha_app', 'competency.evaluate_v1(jsonb,jsonb)', 'EXECUTE'),
                       has_function_privilege('qisha_app', 'competency.rubric_provenance(uuid,uuid)', 'EXECUTE'),
                       has_table_privilege('qisha_app', 'defs.synthetic_tenant', 'SELECT,INSERT,UPDATE,DELETE'),
                       has_table_privilege('qisha_app', 'defs.rubric_activation', 'SELECT,INSERT,UPDATE,DELETE'),
                       (SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class
                         WHERE oid IN ('defs.synthetic_tenant'::regclass, 'defs.rubric_activation'::regclass))
            """).fetchone()
        self.assertEqual(row, (False, False, False, False, True))


@unittest.skipUnless(POSTGRES, "requires the guarded disposable PostgreSQL profile")
class RubricLifecyclePostgresTests(unittest.TestCase):
    """API-D through create_app on the canonical session, authority and audit."""

    @classmethod
    def setUpClass(cls):
        definitions.PostgresSkillDefinitionHTTPContracts.setUpClass()

    def setUp(self):
        from qisha.composition import create_app, create_definitions_app

        self.h = definitions.PostgresSkillDefinitionHTTPContracts()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.close_environment()
        self.persons = fixtures.StaffRegistry(self.h.fixture.connect, self.h.tenant_id)
        self.people = {name: self.persons.bind(identity.user_id) for name, identity in self.h.identities.items()}
        self.trainer = self.h.trainer
        self.reviewer = self.h.step_up(self.h.reviewer)
        self.me = self.h.sign_in("me")
        self.app = create_app(sessions=self.h.sessions,
                              definitions_app=create_definitions_app(self.h.make_handler()))

    def request(self, method, path, actor, *, body=None, etag=None):
        raw = json.dumps(body).encode() if body is not None else b""
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": BytesIO(raw), "CONTENT_TYPE": "application/json", "HTTP_ACCEPT_LANGUAGE": "en",
            "HTTP_COOKIE": f"__Host-qisha_session={actor.identifier}", "HTTP_ORIGIN": definitions.ORIGIN,
            "HTTP_SEC_FETCH_SITE": "same-origin", "HTTP_X_CSRF_TOKEN": actor.csrf_token,
            "HTTP_IDEMPOTENCY_KEY": str(uuid4()),
        }
        if etag:
            environ["HTTP_IF_MATCH"] = etag
        seen = {}
        payload = b"".join(self.app(environ, lambda status, headers: seen.update(
            status=int(status.split()[0]), headers={k.lower(): v for k, v in headers})))
        return seen["status"], seen["headers"], json.loads(payload)

    def draft(self, kind, code, content, actor=None):
        status, headers, body = self.request("POST", BASE + kind, actor or self.trainer, body={
            "code": code, "def_version": "v1", "content": content, "scope": self.h.scope})
        self.assertEqual(status, 201, body)
        return BASE + kind + "/" + body["id"], headers["etag"], body["id"]

    def submit(self, path, etag, actor=None, prefix="definition"):
        return self.request("POST", path + "/submit", actor or self.trainer, etag=etag,
                            body=_reason(prefix + "_ready_for_review"))

    def approve(self, path, etag, prefix="definition"):
        return self.request("POST", path + "/approve", self.reviewer, etag=etag,
                            body=_reason(prefix + "_meets_review_requirements"))

    def approved(self, kind, code, content, actor=None):
        prefix = "skill" if kind == "skills" else "definition"
        path, etag, identifier = self.draft(kind, code, content, actor)
        status, headers, body = self.submit(path, etag, actor, prefix)
        self.assertEqual(status, 200, body)
        status, _, body = self.approve(path, headers["etag"], prefix)
        self.assertEqual(status, 200, body)
        return identifier, path, body

    def sources(self, suffix="1"):
        skill = self.approved("skills", "SKILL-" + suffix, {
            "title_ar": "مهارة", "title_en": "Skill", "outcome_ar": "ناتج", "outcome_en": "Outcome"})[0]
        instrument = self.approved("instruments", "OBS-" + suffix, {
            "measurement_type": "observed_performance", "scale_l": 0, "scale_u": 4,
            "items": [{"item_version_id": str(uuid4()), "def_version": "v1"}]})[0]
        return skill, instrument

    def admin(self, statement, parameters=()):
        with self.h.fixture.connect() as sql:
            cursor = sql.execute(statement, parameters)
            return cursor.fetchone() if cursor.description else None

    def authorize_environment(self):
        self.admin("""INSERT INTO defs.verification_environment (cluster_name, database_name, authority_reference)
            SELECT current_setting('cluster_name'), current_database(), 'PR50-TEST'
            ON CONFLICT DO NOTHING""")

    def close_environment(self):
        self.admin("TRUNCATE defs.verification_environment")

    def register_synthetic(self):
        self.authorize_environment()
        self.admin("INSERT INTO defs.synthetic_tenant (tenant_id, registered_reference) VALUES (%s, 'PR50-TEST')",
                   (self.h.tenant_id,))

    def provenance(self, rubric):
        return self.admin("SELECT competency.rubric_provenance(%s, %s)", (self.h.tenant_id, rubric))[0]

    def test_both_fixtures_are_approved_side_by_side_without_code_change(self):
        self.register_synthetic()
        first, second = self.sources("A"), self.sources("B")
        a, path, body = self.approved("rubrics", "SYN-A", fixtures.fixture_a(*first))
        b = self.approved("rubrics", "SYN-B", fixtures.fixture_b(*second))[0]
        self.assertEqual(body["status"], "approved")
        self.assertEqual((self.provenance(a), self.provenance(b)), ("synthetic", "synthetic"))
        status, _, listed = self.request("GET", BASE + "rubrics", self.trainer)
        self.assertEqual((status, {row["id"] for row in listed["data"]}), (200, {a, b}))
        self.assertEqual(self.admin("""
            SELECT array_agg(event_type ORDER BY occurred_at), bool_and(resource_type = 'R07')
            FROM audit.audit_event WHERE tenant_id = %s AND resource_id = %s AND event_type LIKE 'definition.%%'
        """, (self.h.tenant_id, a)), (["definition.drafted", "definition.submitted", "definition.approved"], True))

    def test_a_synthetic_tenant_alone_never_enables_a_synthetic_rubric(self):
        sources = self.sources()
        self.admin("INSERT INTO defs.synthetic_tenant (tenant_id, registered_reference) VALUES (%s, 'PR50-TEST')",
                   (self.h.tenant_id,))
        path, etag, identifier = self.draft("rubrics", "SYN-A", fixtures.fixture_a(*sources))
        etag = self.submit(path, etag)[1]["etag"]
        # Production configuration: no authorized verification environment.
        self.assertEqual(self.approve(path, etag)[0], 409)
        # A row naming another server authorizes nothing here.
        self.admin("""INSERT INTO defs.verification_environment (cluster_name, database_name, authority_reference)
            VALUES ('some-other-cluster', current_database(), 'PR50-TEST')""")
        self.assertEqual(self.approve(path, etag)[0], 409)
        self.authorize_environment()
        self.assertEqual(self.approve(path, etag)[0], 200)
        self.assertEqual(self.provenance(identifier), "synthetic")
        self.close_environment()
        self.assertIsNone(self.provenance(identifier))

    def test_institutional_activation_is_refused_in_a_verification_environment(self):
        sources = self.sources()
        document = fixtures.fixture_a(*sources)
        document["provenance"] = "institutional"
        identifier = self.approved("rubrics", "INST-A", document)[0]
        self.authorize_environment()
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin("""INSERT INTO defs.rubric_activation (tenant_id, rubric_id, content_sha256,
                    authority_reference) SELECT tenant_id, id, content_sha256, 'TEST-ONLY'
                    FROM defs.skill_version WHERE id = %s""", (identifier,))

    def test_a_second_account_of_the_drafter_cannot_approve(self):
        self.register_synthetic()
        path, etag, identifier = self.draft("rubrics", "SYN-A", fixtures.fixture_a(*self.sources()))
        etag = self.submit(path, etag)[1]["etag"]
        reviewer = self.h.identities["reviewer"].user_id
        for operation, person in (("correct", self.people["trainer"]), ("revoke", self.people["trainer"])):
            with self.subTest(operation):
                self.persons.bind(reviewer, person, operation)
                status, _, body = self.approve(path, etag)
                self.assertEqual((status, body["code"]), (403, "separation_of_duties"), body)
                self.assertEqual(self.admin("SELECT status FROM defs.skill_version WHERE id = %s", (identifier,)),
                                 ("submitted",))
        self.assertEqual(self.admin("""SELECT count(*) FROM audit.audit_event WHERE tenant_id = %s
            AND event_type = 'definition.write_denied' AND outcome = 'denied'
            AND reason_code = 'separation_of_duties'""", (self.h.tenant_id,)), (2,))
        # Storage refuses it too, whoever writes the row.
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.admin("""UPDATE defs.skill_version SET status = 'approved', version = version + 1, approved_by = %s,
                content_sha256 = encode(sha256(convert_to(content_canonical, 'UTF8')), 'hex') WHERE id = %s""",
                       (reviewer, identifier))

    def test_every_kind_of_approved_definition_is_frozen_whoever_writes_it(self):
        self.register_synthetic()
        self.approved("rubrics", "SYN-A", fixtures.fixture_a(*self.sources()))
        approved, = self.admin("""SELECT jsonb_object_agg(kind, id) FROM (SELECT DISTINCT ON (kind) kind, id
            FROM defs.skill_version WHERE tenant_id = %s AND status = 'approved') v""", (self.h.tenant_id,))
        self.assertLessEqual({"skills", "instruments", "rubrics"}, set(approved))
        changed = "content = content || '{\"title_en\": \"changed\"}', version = version + 1"
        for kind, identifier in approved.items():
            for change in (changed, changed + ", status = 'retired'", "approved_by = drafted_by, version = version + 1",
                           "content_sha256 = repeat('0', 64), version = version + 1, status = 'retired'"):
                with self.subTest(kind, change=change), self.assertRaises(psycopg.errors.CheckViolation):
                    self.admin(f"UPDATE defs.skill_version SET {change} WHERE id = %s", (identifier,))
            with self.subTest(kind), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.admin("DELETE FROM defs.skill_version WHERE id = %s", (identifier,))

    def test_binary_and_offset_scale_rubrics_are_approved(self):
        self.register_synthetic()
        first, second = self.sources("C"), self.sources("D")
        a = self.approved("rubrics", "SYN-C", fixtures.fixture_c(*first))[0]
        b = self.approved("rubrics", "SYN-D", fixtures.fixture_offset(*second))[0]
        self.assertEqual((self.provenance(a), self.provenance(b)), ("synthetic", "synthetic"))

    def test_the_approvability_port_is_for_the_application_only(self):
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.admin("SELECT app.m04_rubric_approvable(%s)", (str(uuid4()),))

    def test_environment_and_activation_gates_wait_for_each_other(self):
        statement = """INSERT INTO defs.rubric_activation (tenant_id, rubric_id, content_sha256, authority_reference)
            VALUES (%s, %s, %s, 'TEST-ONLY')"""
        refused = []

        def activate():
            try:
                self.admin(statement, (self.h.tenant_id, uuid4(), "0" * 64))
            except psycopg.errors.Error as error:
                refused.append(type(error))

        with self.h.fixture.connect() as sql:
            sql.execute("""INSERT INTO defs.verification_environment
                (cluster_name, database_name, authority_reference) VALUES ('other', 'other', 'PR50-TEST')""")
            thread = threading.Thread(target=activate)
            thread.start()
            thread.join(2)
            self.assertTrue(thread.is_alive(), "activation did not wait for the environment authorization")
        thread.join(30)
        self.assertEqual(refused, [psycopg.errors.CheckViolation])

    def test_occurrence_is_drafted_by_me_and_approved_by_the_expert(self):
        self.register_synthetic()
        skill, instrument = self.sources()
        rubric = self.approved("rubrics", "SYN-A", fixtures.fixture_a(skill, instrument))[0]
        identifier, _, body = self.approved("assessment-occurrences", "OCC-1", {
            "instrument_version_id": instrument, "rubric_version_id": rubric, "occasion": "practical-1",
            "opens_at": "2026-12-01T08:00:00Z", "closes_at": "2030-12-01T08:00:00Z"}, self.me)
        self.assertEqual(body["status"], "approved")
        self.assertEqual(self.admin(
            "SELECT DISTINCT resource_type FROM audit.audit_event WHERE resource_id = %s "
            "AND event_type = 'definition.approved'", (identifier,)), ("R08",))

    def test_a_second_approved_rubric_for_the_same_pair_is_refused_until_retired(self):
        self.register_synthetic()
        sources = self.sources()
        first, first_path, _ = self.approved("rubrics", "SYN-A", fixtures.fixture_a(*sources))
        path, etag, second = self.draft("rubrics", "SYN-A2", fixtures.fixture_a(*sources))
        etag = self.submit(path, etag)[1]["etag"]
        self.assertEqual(self.approve(path, etag)[0], 409)
        current = self.request("GET", first_path, self.trainer)[1]["etag"]
        self.assertEqual(self.request("POST", first_path + "/retire", self.reviewer, etag=current,
                                      body=_reason("definition_no_longer_in_use"))[0], 200)
        self.assertEqual(self.approve(path, etag)[0], 200)
        self.assertEqual((self.provenance(first), self.provenance(second)), (None, "synthetic"))

    def test_database_refuses_content_that_skips_the_application(self):
        content = fixtures.invalid_documents()["no effective criterion"]
        with self.h.fixture.connect() as sql, self.assertRaises(psycopg.errors.CheckViolation):
            sql.execute("SELECT defs.checked_definition_content('rubrics', %s)", (json.dumps(content),))

    def test_synthetic_rubric_is_refused_in_an_unregistered_tenant(self):
        sources = self.sources()
        path, etag, identifier = self.draft("rubrics", "SYN-A", fixtures.fixture_a(*sources))
        etag = self.submit(path, etag)[1]["etag"]
        self.assertEqual(self.approve(path, etag)[0], 409)
        self.assertIsNone(self.provenance(identifier))

    def test_institutional_use_is_closed_until_activated_for_the_exact_content(self):
        sources = self.sources()
        document = fixtures.fixture_a(*sources)
        document["provenance"] = "institutional"
        identifier = self.approved("rubrics", "INST-A", document)[0]
        self.assertIsNone(self.provenance(identifier))
        digest = self.admin("SELECT content_sha256 FROM defs.skill_version WHERE id = %s", (identifier,))[0]
        activate = """INSERT INTO defs.rubric_activation
            (tenant_id, rubric_id, content_sha256, authority_reference) VALUES (%s, %s, %s, 'TEST-ONLY')"""
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin(activate, (self.h.tenant_id, identifier, "0" * 64))
        self.admin(activate, (self.h.tenant_id, identifier, digest))
        self.assertEqual(self.provenance(identifier), "institutional")
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.register_synthetic()

    def test_synthetic_and_institutional_tenants_are_exclusive(self):
        self.register_synthetic()
        document = fixtures.fixture_a(*self.sources())
        document["provenance"] = "institutional"
        path, etag, identifier = self.draft("rubrics", "INST-A", document)
        etag = self.submit(path, etag)[1]["etag"]
        self.assertEqual(self.approve(path, etag)[0], 409)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin("""INSERT INTO defs.rubric_activation
                (tenant_id, rubric_id, content_sha256, authority_reference) VALUES (%s, %s, %s, 'TEST-ONLY')""",
                       (self.h.tenant_id, identifier, "0" * 64))
        for statement in ("UPDATE defs.synthetic_tenant SET registered_reference = 'x'",
                          "DELETE FROM defs.synthetic_tenant"):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.admin(statement)

    def test_author_cannot_approve_and_step_up_is_required(self):
        self.register_synthetic()
        path, etag, _ = self.draft("rubrics", "SYN-A", fixtures.fixture_a(*self.sources()))
        etag = self.submit(path, etag)[1]["etag"]
        self.assertIn(self.request("POST", path + "/approve", self.trainer, etag=etag,
                                   body=_reason("definition_meets_review_requirements"))[0], (403, 404))
        for actor in (self.h.sign_in("reviewer"), self.h.sign_in("other-reviewer")):
            self.assertIn(self.request("POST", path + "/approve", actor, etag=etag,
                                       body=_reason("definition_meets_review_requirements"))[0], (401, 403, 404))
        self.assertEqual(self.request("GET", path, self.trainer)[2]["status"], "submitted")


if __name__ == "__main__":
    unittest.main()
