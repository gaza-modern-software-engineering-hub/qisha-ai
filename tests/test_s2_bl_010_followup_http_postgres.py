"""API-C-16/17/18 as mounted by create_app, on canonical runs and the application login (migration 056)."""

from datetime import UTC, datetime, timedelta
import io
import json
import os
from types import SimpleNamespace
import unittest
from uuid import uuid4

from psycopg import errors

import test_s1_bl_027_aggregate_command_postgres as producer
from test_s2_bl_006_postgres import CONTENT

OWNER_ONLY = ("follow_up", "follow_up_command", "follow_up_outcome", "follow_up_outcome_command", "corrective_action")
FUNCTIONS = ("m09_open_follow_up", "m09_declare_follow_up", "m09_record_follow_up")


@unittest.skipUnless(os.getenv("QISHA_BL010_PG") == "1" and os.getenv("QISHA_BL025_POSTGRES") == "1",
                     "requires the guarded follow-up profile")
class FollowUpHttpTests(unittest.TestCase):
    def with_app(self, check):
        # The producer pins real assessment times; the later run is measured in three days.
        self.measured = datetime.now(UTC) + timedelta(days=3)

        def run(client, me, application, requests):
            from qisha.composition import create_app, create_postgres_followups_app

            self.client, self.me, self.application = client, me, application
            app = create_app(
                sessions=SimpleNamespace(policy=client.session_policy),
                followups_app=create_postgres_followups_app(
                    open_application=application, session_policy=client.session_policy),
                allowed_origins=client.session_policy.allowed_origins)
            origin = next(iter(client.session_policy.allowed_origins))

            def call(method, path, body=None, *, session=me, csrf=True, raw=None,
                     content_type="application/json", query="", **headers):
                data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
                environ = {"REQUEST_METHOD": method, "PATH_INFO": "/api/v1" + path, "HTTP_ORIGIN": origin,
                           "QUERY_STRING": query,
                           "HTTP_SEC_FETCH_SITE": "same-origin", "wsgi.input": io.BytesIO(data),
                           "CONTENT_TYPE": content_type, "CONTENT_LENGTH": str(len(data)),
                           **{"HTTP_" + name.upper(): value for name, value in headers.items()}}
                if session is not None:
                    environ["HTTP_COOKIE"] = "__Host-qisha_session=" + session.identifier
                    if csrf:
                        environ["HTTP_X_CSRF_TOKEN"] = session.csrf_token
                captured = {}
                answer = b"".join(app(environ, lambda status, sent: captured.update(
                    status=int(status[:3]), headers={name.lower(): value for name, value in sent})))
                return captured["status"], captured["headers"], json.loads(answer)

            self.call = call
            self.baseline, self.later = requests
            self.action = self.seed_action(self.baseline)
            self.path = f"/corrective-actions/{self.action}/follow-ups"
            self.body = {"indicator": self.indicator, "window": self.window,
                         "baseline_run_id": self.baseline["run_id"]}
            check()

        producer.AggregateCommandPostgresTests._exercise_two_group_source(
            self, raw_only=False, after_sources=run, later_run=self.measured)

    def admin(self, statement, *values):
        with self.client.fixture.connect() as db:
            cursor = db.execute(statement, values or None)
            return cursor.fetchall() if cursor.description else None

    def seed_action(self, run):
        """Store a reviewed action. C-04 to C-11 have no canonical producer in this profile."""
        action, digest, review, user = str(uuid4()), uuid4().hex * 2, uuid4(), self.client.identities["me"].user_id
        definitions, = self.admin("""
            SELECT b.destination->'versions' FROM "import".import_batch b JOIN measure.calculation_run r
            ON (r.tenant_id, r.batch_id) = (b.tenant_id, b.id) WHERE r.id = %s""", run["run_id"])[0]
        self.indicator = {"metric_code": "mean_post_pct", **{
            name + "_version_id": definitions[kind]["id"]
            for name, kind in (("instrument", "instruments"), ("skill", "skills"), ("target", "targets"))}}
        self.window = {"start": (self.measured - timedelta(days=1)).date().isoformat(),
                       "end": (self.measured + timedelta(days=1)).date().isoformat()}
        scope = [run[name] for name in ("tenant_id", "program_id", "cohort_id")]
        rule = str(uuid4())
        evidence = {
            "metric": "improvement_pp", "observed": "5/2", "denominator": 20, "coverage_pct": "80",
            "instrument_version": "v1", "rule_version": 1, "rule_version_id": rule,
            "threshold": CONTENT["threshold"], "template_en": CONTENT["template_en"],
            "template_ar": CONTENT["template_ar"], "output_type": CONTENT["output_type"],
            "rule_content_sha256": "b" * 64, "period": "2030-Q1", "limitations": "L2",
            "claim_type": "descriptive", "run_id": run["run_id"], "manifest_sha256": "a" * 64}
        with self.client.fixture.connect() as db:
            db.execute("SET session_replication_role = replica")
            db.execute("""
                INSERT INTO decision.recommendation
                    (tenant_id, program_id, cohort_id, id, rule_id, run_id, draft_sha256, evidence)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """, (*scope, digest[:32], rule, run["run_id"], digest, json.dumps(evidence)))
            db.execute("INSERT INTO decision.review_cycle (tenant_id, recommendation_id, cycle, draft_sha256, "
                       "effective_version) VALUES (%s, %s, 1, %s, 1)", (scope[0], digest[:32], digest))
            db.execute("""
                INSERT INTO decision.corrective_action (
                    tenant_id, program_id, cohort_id, group_id, id, recommendation_id, review_id, review_cycle,
                    effective_version, draft_sha256, run_id, owner_id, due_date, metric_code, instrument_version,
                    skill_version, target_version, follow_up_start, follow_up_end
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 1, %s, %s, %s, current_date, %s, %s, %s, %s, %s, %s)
                """, (*scope, run["group_id"], action, digest[:32], review, digest, run["run_id"], user,
                      *self.indicator.values(), *self.window.values()))
            db.execute("""
                INSERT INTO decision.corrective_action_command (
                    tenant_id, actor_id, idempotency_key, request_sha256, action_id, review_id, overdue_on_create,
                    audit_event_id) VALUES (%s, %s, %s, %s, %s, %s, false, %s)
                """, (scope[0], user, str(uuid4()), digest, action, review, str(uuid4())))
        return action

    def declare(self, body=None, key=None, path=None, **options):
        return self.call("POST", path or self.path, body or self.body, idempotency_key=key or str(uuid4()), **options)

    def problem(self, expected, answer):
        status, headers, body = answer
        self.assertEqual((status, body["code"]), expected)
        self.assertEqual(set(body), {"type", "title", "status", "code", "request_id"})
        self.assertNotIn("etag", headers)
        self.assertEqual(headers["cache-control"], "no-store")
        return {name: value for name, value in body.items() if name != "request_id"}, len(json.dumps(body))

    def denials(self):
        return [row for row, in self.admin("""
            SELECT reason_code FROM audit.audit_event
            WHERE outcome = 'denied' AND resource_type = 'R19' ORDER BY occurred_at""")]

    def test_declaration_and_measured_outcome_from_canonical_runs(self):
        def check():
            # These operations need no step-up (W04-03 section 7).
            self.admin("UPDATE core.session SET step_up_expires_at = NULL, step_up_factor_verified = false")
            key = str(uuid4())
            status, headers, declared = self.declare(key=key)
            self.assertEqual((status, headers["etag"], headers["cache-control"]), (201, '"1"', "no-store"), declared)
            self.assertNotIn("idempotent-replayed", headers)
            self.assertEqual({name: declared[name] for name in ("action_id", "window", "baseline_run_id", "version")},
                             {"action_id": self.action, "window": self.window, "version": 1,
                              "baseline_run_id": self.baseline["run_id"]})
            status, headers, replay = self.declare(key=key)
            self.assertEqual((status, headers["idempotent-replayed"], replay), (201, "true", declared))
            self.problem((409, "idempotency_key_reused"), self.declare(
                self.body | {"baseline_run_id": self.later["run_id"]}, key=key))
            self.problem((409, "state_conflict"), self.declare())
            other = self.body | {"indicator": self.indicator | {"metric_code": "mean_gap_pp"}}
            second = self.declare(other)[2]

            path = f"/follow-ups/{declared['id']}"
            outcome = {"outcome_run_id": self.later["run_id"]}
            self.problem((428, "precondition_required"), self.call("POST", path + "/outcome", outcome))
            self.problem((412, "precondition_failed"), self.call("POST", path + "/outcome", outcome, if_match='"2"'))
            status, headers, recorded = self.call("POST", path + "/outcome", outcome, if_match='"1"')
            self.assertEqual((status, headers["etag"], recorded), (200, '"2"', declared | {"version": 2}))
            self.assertEqual(self.call("GET", path)[::2], (200, recorded))
            self.problem((412, "precondition_failed"), self.call("POST", path + "/outcome", outcome, if_match='"1"'))
            absent = self.call("POST", f"/follow-ups/{second['id']}/outcome",
                               {"absence_reason_code": "no_measurement"}, if_match='"1"')
            self.assertEqual((absent[0], absent[2]["label"], absent[2]["label_reason_code"]),
                             (200, "no_data", "no_measurement"))
            self.assertEqual(self.admin("""
                SELECT o.label, c.measured_from, c.measured_to FROM decision.follow_up_outcome o
                JOIN decision.follow_up_outcome_command c USING (tenant_id, follow_up_id) ORDER BY o.recorded_at
                """), [("descriptive", self.measured, self.measured), ("no_data", None, None)])
            self.assertEqual(self.denials(), ["idempotency_key_reused", "state_conflict", "precondition_required",
                                              "precondition_failed", "precondition_failed"])
        self.with_app(check)

    def test_session_csrf_role_and_request_refusals(self):
        def check():
            manager = self.client.sign_in("manager")
            self.problem((401, "unauthenticated"), self.declare(session=None))
            self.problem((403, "csrf_rejected"), self.declare(csrf=False))
            self.problem((403, "forbidden"), self.declare(session=manager))
            # A wrong role is refused before the body is examined.
            self.problem((403, "forbidden"), self.call("POST", self.path, raw=b"{", session=manager))
            self.assertEqual(self.denials(), ["csrf_rejected", "forbidden", "forbidden"])
            self.problem((400, "malformed_request"), self.call("POST", self.path, raw=b"{"))
            self.problem((415, "unsupported_media_type"),
                         self.call("POST", self.path, self.body, content_type="text/plain"))
            self.problem((422, "validation_failed"), self.call("POST", self.path, self.body))
            self.problem((422, "validation_failed"), self.declare(key="not-a-uuid"))
            self.problem((422, "validation_failed"), self.declare(self.body | {"tenant_id": str(uuid4())}))
            self.problem((405, "method_not_allowed"), self.call("GET", self.path))
            self.problem((400, "unknown_parameter"), self.call("GET", f"/follow-ups/{uuid4()}", query="limit=1"))
            self.problem((413, "payload_too_large"), self.call("POST", self.path, raw=b" " * (16 * 1024 + 1)))
            refused = ["malformed_request", "unsupported_media_type", *["validation_failed"] * 3,
                       "method_not_allowed", "unknown_parameter", "payload_too_large"]
            self.assertEqual(self.denials(), ["csrf_rejected", "forbidden", "forbidden", *refused])
            self.assertEqual(self.admin("SELECT DISTINCT actor_id, actor_role FROM audit.audit_event "
                                        "WHERE reason_code = ANY(%s)", refused),
                             [(self.client.identities["me"].user_id, "MEOfficer")])
            # Without a session there is no tenant whose audit could hold the refusal.
            self.problem((405, "method_not_allowed"), self.call("GET", self.path, session=None))
            self.assertEqual(self.admin("SELECT count(*) FROM decision.follow_up"), [(0,)])
        self.with_app(check)

    def test_every_unavailable_resource_looks_the_same_and_is_audited(self):
        def check():
            declared = self.declare()[2]
            path = f"/follow-ups/{declared['id']}"
            unknown = [self.problem((404, "not_found"), answer) for answer in (
                self.call("GET", f"/follow-ups/{uuid4()}"), self.call("GET", "/follow-ups/not-a-uuid"),
                self.declare(path=f"/corrective-actions/{uuid4()}/follow-ups"),
                self.declare({}, path=f"/corrective-actions/{uuid4()}/follow-ups"),
                self.declare(self.body | {"baseline_run_id": str(uuid4()),
                                          "indicator": self.indicator | {"metric_code": "mean_gap_pp"}}))]
            self.admin("UPDATE core.staff_assignment SET revoked_at = clock_timestamp(), revocation_reason = "
                       "'synthetic_scope_revoked' WHERE user_id = %s", self.client.identities["me"].user_id)
            revoked = [self.problem((404, "not_found"), answer) for answer in (
                self.call("GET", path), self.declare(), self.call(
                    "POST", path + "/outcome", {"absence_reason_code": "no_measurement"}, if_match='"1"'))]
            self.assertEqual(len({json.dumps(answer) for answer in (*unknown, *revoked)}), 1)
            self.assertEqual(self.denials(), ["not_found"] * 8)
            self.assertEqual(self.admin("SELECT DISTINCT resource_id, reference FROM audit.audit_event "
                                        "WHERE outcome = 'denied' AND resource_type = 'R19'"), [(None, None)])
        self.with_app(check)

    def test_the_application_login_reaches_follow_ups_only_through_the_functions(self):
        def check():
            proof, csrf = self.me.identifier, self.me.csrf_token
            declare = "SELECT app.m09_declare_follow_up(%s, %s, %s, %s, %s, %s, '{}', 'mean_post_pct', '{}', %s, %s)"
            values = (self.action, uuid4(), "a" * 64, self.baseline["run_id"], *self.window.values())
            attempts = [(f"SELECT 1 FROM decision.{table}", ()) for table in OWNER_ONLY]
            attempts += [(declare, (proof, "wrong", *values)), (declare, ("unknown", csrf, *values)),
                         ("SELECT decision.open_follow_up(%s, %s, 'C', %s)", (proof, csrf, self.action))]
            for statement, arguments in attempts:
                with self.subTest(statement), self.assertRaises(errors.InsufficientPrivilege):
                    with self.application(proof) as db:
                        db.execute(statement, arguments or None)
            self.assertEqual(self.admin("""
                SELECT p.proname, p.prosecdef, p.proconfig, r.rolname FROM pg_proc p
                CROSS JOIN LATERAL aclexplode(p.proacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
                WHERE p.proname LIKE 'm09%follow_up' AND a.grantee <> p.proowner ORDER BY p.proname
                """), [(name, True, ["search_path=pg_catalog"], "qisha_app")
                                         for name in sorted(FUNCTIONS)])
            self.assertEqual(self.admin("SELECT count(*) FROM decision.follow_up"), [(0,)])
        self.with_app(check)


if __name__ == "__main__":
    unittest.main()
