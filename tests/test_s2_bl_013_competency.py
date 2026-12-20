import unittest
from qisha.modules.m10.competency import CompetencyError, CompetencyService

EXPERT = {"user_id": "ex-1", "tenant_id": "tenant-a",
          "role": "ExpertApprover", "step_up": True}
PAYLOAD = {
    "trainee_in_program_id": "tip-1", "program_id": "program-1",
    "skill_code": "skill-1", "skill_version": "v1",
    "rubric_version_id": "rubric-1",
    "instrument_type": "observed_performance",
    "assessor_scores": [{"assessor_id": "as-1",
                         "indicator_ref": "ind-1", "score_ref": "sc-1"}],
    "agreement_plan_ref": "plan-1", "cohort_trainer_id": "tr-1",
    "decision": "reviewed_met", "reason": "observed"}


class Source:
    def load_rubric(self, tenant, rubric_id):
        return {"status": "approved", "tenant_id": tenant,
                "program_id": "program-1", "skill_code": "skill-1",
                "skill_version": "v1", "agreement_plan_ref": "plan-1"}

    def load_context(self, tenant, program, trainee, skill):
        return {"cohort_trainer_id": "tr-1",
                "rubric_version_id": "rubric-1",
                "assessor_scores": PAYLOAD["assessor_scores"]}


def service(events=None):
    return CompetencyService(
        Source(), permit=lambda p, s: True,
        record_event=(events.append if events is not None
                      else lambda e: None))


class CompetencyTests(unittest.TestCase):
    def test_decision_and_read(self):
        events = []
        svc = service(events)
        record = svc.decide(EXPERT, dict(PAYLOAD), "key-1")
        self.assertEqual(record["state"], "reviewed_met")
        self.assertEqual(events[0]["event_type"], "competency.decided")
        self.assertEqual(svc.get(EXPERT, record["id"])["id"], record["id"])
        self.assertEqual(svc.decide(EXPERT, dict(PAYLOAD), "key-1"), record)

    def test_reviewer_separation_and_gates(self):
        svc = service()
        bad = dict(PAYLOAD, cohort_trainer_id="ex-1")
        with self.assertRaises(CompetencyError):
            svc.decide(EXPERT, bad, "key-2")
        bad = dict(PAYLOAD, instrument_type="knowledge")
        with self.assertRaises(CompetencyError):
            svc.decide(EXPERT, bad, "key-3")
        bad = dict(PAYLOAD, assessor_scores=[])
        with self.assertRaises(CompetencyError):
            svc.decide(EXPERT, bad, "key-4")
        with self.assertRaises(CompetencyError):
            svc.decide(dict(EXPERT, step_up=False), dict(PAYLOAD), "key-5")


if __name__ == "__main__":
    unittest.main()
class CompetencyHttpTests(unittest.TestCase):
    def test_actual_http_journey_and_regressions(self):
        import json, threading, urllib.request, urllib.error
        from wsgiref.simple_server import make_server
        from qisha.composition import create_competency_profile
        principals = {
            "expert": EXPERT,
            "trainee": {"user_id": "te-1", "tenant_id": "tenant-a",
                        "role": "Trainee", "program_id": "program-1",
                        "trainee_in_program_id": "tip-1"}}
        events = []
        app = create_competency_profile(
            source=Source(),
            resolve_principal=lambda e: principals.get(
                e.get("HTTP_X_USER", "")),
            permit=lambda p, s: True, record_event=events.append,
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok")
        server = make_server("127.0.0.1", 0, app)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            def call(method, path, user, body=None, headers=None):
                req = urllib.request.Request(
                    base + path, method=method,
                    data=json.dumps(body).encode() if body else None,
                    headers={"X-User": user, "Content-Type":
                             "application/json", **(headers or {})})
                try:
                    with urllib.request.urlopen(req) as r:
                        return r.status, dict(r.headers), json.loads(
                            r.read() or b"{}")
                except urllib.error.HTTPError as e:
                    return e.code, dict(e.headers), json.loads(
                        e.read() or b"{}")
            # CSRF absent -> 403
            status, _, _ = call("POST", "/api/v1/competency-decisions",
                                "expert", PAYLOAD,
                                {"Idempotency-Key": "k1"})
            self.assertEqual(status, 403)
            status, headers, record = call(
                "POST", "/api/v1/competency-decisions", "expert",
                PAYLOAD, {"Idempotency-Key": "k1", "X-CSRF": "ok"})
            self.assertEqual(status, 201)
            self.assertIn("etag", headers)
            self.assertEqual(events[0]["event_type"],
                             "competency.decided")
            # Trainee read: role only, no reviewer identity/reason_ref
            status, _, view = call(
                "GET", f"/api/v1/competency-decisions/{record['id']}",
                "trainee")
            self.assertEqual(status, 200)
            self.assertNotIn("reviewer_id", view)
            self.assertNotIn("reason_ref", view)
            # Duplicate grain, new key -> 409 (permanent regression)
            status, _, _ = call(
                "POST", "/api/v1/competency-decisions", "expert",
                PAYLOAD, {"Idempotency-Key": "k2", "X-CSRF": "ok"})
            self.assertEqual(status, 409)
            # Unhashable inputs -> typed errors
            svc = service()
            with self.assertRaises(CompetencyError):
                svc.get(EXPERT, ["x"])
            with self.assertRaises(CompetencyError):
                svc.decide(dict(EXPERT, role=["ExpertApprover"]),
                           dict(PAYLOAD), "k3")
        finally:
            server.shutdown()
