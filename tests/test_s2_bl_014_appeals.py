import json
import threading
import unittest
import urllib.error
import urllib.request
from wsgiref.simple_server import make_server

from qisha.composition import create_appeals_profile

TE = {"user_id": "te-1", "tenant_id": "tenant-a", "role": "Trainee",
      "program_id": "program-1", "trainee_in_program_id": "tip-1"}
ME = {"user_id": "me-2", "tenant_id": "tenant-a", "role": "MEOfficer",
      "step_up": True}
ME1 = {"user_id": "me-1", "tenant_id": "tenant-a", "role": "MEOfficer",
       "step_up": True}
TR = {"user_id": "tr-1", "tenant_id": "tenant-a", "role": "Trainer"}


class Source:
    def load_evidence(self, tenant, program, tip, ref):
        return {"tenant_id": tenant, "program_id": program,
                "trainee_in_program_id": tip,
                "original_decision_maker_id": "me-1",
                "assessor_id": "as-1", "competency_impact": False}

    def load_record(self, tenant, ref):
        return {"tenant_id": tenant, "program_id": "program-1",
                "state": "committed",
                "permitted_fields": {"score": "number"},
                "performer_id": "perf-1", "competency_impact": False}


class AppealsHttpTests(unittest.TestCase):
    def test_actual_http_appeal_and_correction(self):
        principals = {"te": TE, "me": ME, "me1": ME1, "tr": TR}
        events, commits = [], []
        app = create_appeals_profile(
            source=Source(),
            resolve_principal=lambda e: principals.get(
                e.get("HTTP_X_USER", "")),
            permit=lambda p, s: True, record_event=events.append,
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok",
            commit_accept=lambda r, e: commits.append((r, e)))
        server = make_server("127.0.0.1", 0, app)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def call(method, path, user, body=None, headers=None):
            req = urllib.request.Request(
                base + path, method=method,
                data=json.dumps(body).encode() if body else None,
                headers={"X-User": user,
                         "Content-Type": "application/json",
                         **(headers or {})})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.loads(e.read() or b"{}")
        try:
            status, appeal = call(
                "POST", "/api/v1/me/appeals", "te",
                {"evidence_item_ref": "ev-1", "reason_code": "wrong"},
                {"Idempotency-Key": "a1", "X-CSRF": "ok"})
            self.assertEqual(status, 201)
            self.assertNotIn("original_decision_maker_id", appeal)
            # Original decision-maker cannot decide (AC-244)
            status, _ = call(
                "POST", f"/api/v1/appeals/{appeal['id']}/decision", "me1",
                {"decision": "accepted", "reason": "ok"},
                {"X-CSRF": "ok", "If-Match": '"1"'})
            self.assertEqual(status, 403)
            status, decided = call(
                "POST", f"/api/v1/appeals/{appeal['id']}/decision", "me",
                {"decision": "accepted", "reason": "verified"},
                {"X-CSRF": "ok", "If-Match": '"1"'})
            self.assertEqual(status, 200)
            self.assertEqual(decided["state"], "accepted")
            self.assertEqual(commits[0][1]["propagation"],
                             ["correction", "stale", "recompute",
                              "needs_re_review"])
            status, correction = call(
                "POST", "/api/v1/corrections", "tr",
                {"record_ref": "rec-1", "field": "score",
                 "new_value": 42, "reason": "typo"},
                {"Idempotency-Key": "c1", "X-CSRF": "ok"})
            self.assertEqual(status, 201)
            status, approved = call(
                "POST", f"/api/v1/corrections/{correction['id']}/approve",
                "me", {"reason": "verified"},
                {"X-CSRF": "ok", "If-Match": '"1"'})
            self.assertEqual(status, 200)
            self.assertTrue(approved["original_preserved"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
