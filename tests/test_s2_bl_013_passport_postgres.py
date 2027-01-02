"""PR50 slice 5: the Passport's reviewed practical competency row and its re-review flag."""
import json
import os
from io import BytesIO
from types import SimpleNamespace
import unittest

import support_competency as fixtures
from qisha.modules.m15.catalogue import message_catalogue
import test_s2_bl_013_decisions_postgres as decisions

POSTGRES = os.environ.get("QISHA_BL025_POSTGRES") == "1"
if POSTGRES:
    import psycopg

    import test_s1_bl_027_passport_postgres as passport_tests

DIMENSIONS = ["attendance", "completion", "learning_improvement", "threshold_attainment",
              "evidence_sufficiency", "reviewed_practical_competency", "institutional_certification"]

# The decision suite's arrangement and request helpers, without its tests.
Arrangement = type("Arrangement", (unittest.TestCase,), {
    name: value for name, value in vars(decisions.CompetencyDecisionPostgresTests).items()
    if not name.startswith(("test_", "__"))})


@unittest.skipUnless(POSTGRES, "requires the guarded disposable PostgreSQL profile")
class CompetencyPassportPostgresTests(Arrangement):
    def setUp(self):
        super(CompetencyPassportPostgresTests, self).setUp()

        class Accounts(passport_tests.PassportFixture, unittest.TestCase):
            pass

        self.accounts = Accounts()
        self.accounts.addCleanup = self.addCleanup
        self.accounts.use(self.h.fixture)
        self.admin_session = self.accounts.session("OrgAdmin")
        self.owner = self.account(self.trainee)

    def account(self, trainee):
        program = self.admin("SELECT program_id FROM core.trainee_in_program WHERE id = %s", (trainee,))[0]
        return self.accounts.trainee(self.admin_session, trainee, program=program)

    def passport(self, actor=None):
        return self.accounts.read(actor or self.owner)

    def rows(self, actor=None):
        """The seven rows of the only skill, keyed by dimension."""
        skill, = self.passport(actor)["skills"]
        self.assertEqual([row["dimension"] for row in skill["dimensions"]], DIMENSIONS)
        self.assertEqual(skill["skill_version_id"], self.skill)
        return {row["dimension"]: row for row in skill["dimensions"]}

    def competency(self):
        return self.rows()["reviewed_practical_competency"]

    def test_nothing_recorded_shows_nothing(self):
        self.assertEqual(self.passport()["skills"], [])

    def test_recorded_evidence_is_pending_review_and_marked_synthetic(self):
        self.assertEqual(self.score(self.first, "quality", "4")[0], 201)
        self.assertEqual(self.competency(), {
            "dimension": "reviewed_practical_competency", "status": "pending_review",
            "needs_re_review": False, "reason_code": "SYNTHETIC_VERIFICATION"})
        rows = self.rows()
        self.assertEqual(
            [(rows[name]["status"], rows[name].get("value"), rows[name].get("source_ref")) for name in DIMENSIONS],
            [("unassessed", None, None), ("unassessed", None, None), ("unavailable", None, None),
             ("unavailable", None, None), ("insufficient", None, None), ("pending_review", None, None),
             ("external_not_recorded", None, None)])

    def test_the_reviewed_decision_is_the_row_and_no_other_trainee_sees_it(self):
        self.both_meet()
        status, _, decision = self.decide()
        self.assertEqual(status, 201, decision)
        self.assertEqual(self.competency(), {
            "dimension": "reviewed_practical_competency", "status": "reviewed_met",
            "needs_re_review": False, "reason_code": "SYNTHETIC_VERIFICATION", "source_ref": decision["id"]})
        trainee = self.accounts.enroll()[0]
        self.assertEqual(self.passport(self.account(trainee))["skills"], [])

    def test_a_later_complete_set_flags_re_review_until_the_successor(self):
        self.both_meet()
        first = self.decide()[2]
        later = self.new_occurrence("OCC-2", "2026-12-10T08:00:00Z")
        self.rate(self.first, (4, 4, 4), occurrence=later)
        self.assertFalse(self.competency()["needs_re_review"])
        self.rate(self.second, (4, 4, 4), occurrence=later)
        row = self.competency()
        self.assertEqual((row["status"], row["needs_re_review"], row["source_ref"]),
                         ("reviewed_met", True, first["id"]))
        second = self.decide()[2]
        row = self.competency()
        self.assertEqual((row["needs_re_review"], row["source_ref"]), (False, second["id"]))

    def test_a_later_recorded_mandatory_failure_flags_re_review(self):
        self.both_meet()
        self.assertEqual(self.decide()[0], 201)
        later = self.new_occurrence("OCC-2", "2026-12-10T08:00:00Z")
        self.assertEqual(self.score(self.third, "correctness", "1", occurrence=later)[0], 201)
        row = self.competency()
        self.assertEqual((row["status"], row["needs_re_review"]), ("reviewed_met", True))

    def test_a_retired_occurrence_flags_re_review(self):
        self.both_meet()
        status, _, decision = self.decide()
        self.assertEqual(status, 201, decision)
        path = decisions.BASE + "assessment-occurrences/" + self.occurrence
        current = self.request("GET", path, self.me)[1]["etag"]
        status, _, body = self.request("POST", path + "/retire", self.reviewer, etag=current,
                                       body={"reason": {"code": "definition_no_longer_in_use"}})
        self.assertEqual(status, 200, body)
        self.assertTrue(self.competency()["needs_re_review"])
        read = self.call("GET", decisions.DECISIONS + "/" + decision["id"], self.reviewer)[2]
        self.assertTrue(read["needs_re_review"])

    def test_nothing_synthetic_is_shown_outside_the_verification_environment(self):
        self.both_meet()
        self.assertEqual(self.decide()[0], 201)
        self.close_environment()
        self.assertEqual(self.passport()["skills"], [])

    def test_the_mounted_route_serves_the_row(self):
        from qisha.composition import create_app, create_postgres_passport_app
        self.both_meet()
        self.assertEqual(self.decide()[0], 201)
        app = create_app(sessions=self.h.sessions, passport_app=create_postgres_passport_app(
            open_application=self.accounts.application, session_policy=self.h.session_policy))
        seen = {}
        body = json.loads(b"".join(app(
            {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/v1/me/passport", "wsgi.input": BytesIO(b""),
             "HTTP_COOKIE": "__Host-qisha_session=" + self.owner.proof},
            lambda status, headers: seen.update(status=int(status[:3])))))
        self.assertEqual((seen["status"], body["meta"]["synthetic"]), (200, True), body)
        self.assertEqual(body["skills"][0]["dimensions"][5]["status"], "reviewed_met")

    def test_the_wrapped_derivation_is_not_executable_by_the_application(self):
        with self.h.fixture.connect("qisha_app") as sql:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                sql.execute("SELECT * FROM passport.passport_dimension_v(NULL,NULL,NULL)")

    def test_the_synthetic_reason_is_in_both_languages(self):
        for locale in ("ar", "en"):
            self.assertIn("SYNTHETIC_VERIFICATION", message_catalogue(locale)["status_dictionary"])


if __name__ == "__main__":
    unittest.main()
