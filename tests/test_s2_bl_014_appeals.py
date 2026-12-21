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


class PropagationIntegrationTests(unittest.TestCase):
    """AC-110/BR-070/BR-072 actual propagation with existing M06."""

    def _run(self, score):
        from qisha.modules.m06.engine import compute
        from qisha.modules.m06.provenance import CalculationRun
        snap = self._snapshot(score)
        run = CalculationRun.create(
            snapshot=snap,
            result=compute(eligible=snap["eligible"],
                           observations=snap["observations"],
                           target="80", universal_applicability=True))
        run.input_observation_ids = ("rec-1",)
        return run

    def _snapshot(self, score):
        return {"eligible": ["p1"],
                "observations": [
                    {"member": "p1", "occasion": "pre", "score": "70",
                     "status": "accepted"},
                    {"member": "p1", "occasion": "post", "score": str(score),
                     "status": "accepted"}],
                "target": "80", "universal_applicability": True,
                "versions": {"roster": "r1", "definitions": "d1",
                             "instrument": "i1"}}

    def _approve(self, new_value):
        from qisha.modules.m10.appeals import AppealService
        from qisha.modules.m10.propagation import correction_propagation
        observations = [{"id": "rec-1", "obs_version": 1, "value": 90,
                         "member": "p1", "occasion": "post",
                         "tenant_id": "tenant-a",
                         "program_id": "program-1"}]
        run = self._run(90)
        runs = [run]
        dependent = {"id": "rec-decision", "run_id": run.id,
                     "state": "accepted"}
        events = []
        service = AppealService(
            Source(), permit=lambda p, s: True,
            record_event=events.append,
            commit_accept=correction_propagation(
                observations=observations, runs=runs,
                dependents=[dependent],
                record_event=events.append))
        created = service.request_correction(
            TR, {"record_ref": "rec-1", "field": "score",
                 "new_value": new_value, "reason": "wrong score"},
            idempotency_key="k1")
        approved = service.approve_correction(
            ME, created["id"], {"reason": "verified"},
            if_match=1)
        return approved, observations, runs, dependent, events

    def test_differing_metrics_needs_re_review_original_preserved(self):
        approved, observations, runs, dependent, events = \
            self._approve(95)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(len(observations), 2)
        self.assertEqual(observations[0]["value"], 90)
        self.assertEqual(observations[1]["supersedes_id"], "rec-1")
        self.assertEqual(observations[1]["obs_version"], 2)
        self.assertEqual(runs[0].state, "superseded")
        self.assertEqual(runs[1].state, "current")
        self.assertEqual(dependent["state"], "needs_re_review")
        self.assertEqual(dependent["run_id"], runs[1].id)

    def test_equal_metrics_preserve_prior_decision(self):
        approved, observations, runs, dependent, events = \
            self._approve(90)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(runs[0].state, "superseded")
        self.assertEqual(runs[1].state, "current")
        self.assertEqual(dependent["state"], "accepted")
        self.assertEqual(dependent["run_id"], runs[1].id)

    def test_multiple_runs_recompute_independently(self):
        # Codex case: run1 pre70/post90, run2 pre60/post90,
        # correction post->95 must yield 25 and 35 respectively.
        from qisha.modules.m10.propagation import correction_propagation
        observations = [{"id": "rec-1", "obs_version": 1, "value": 90,
                         "member": "p1", "occasion": "post",
                         "tenant_id": "tenant-a",
                         "program_id": "program-1"}]
        run1 = self._run(90)
        snap2 = self._snapshot(90)
        snap2["observations"][0]["score"] = "60"
        from qisha.modules.m06.engine import compute
        from qisha.modules.m06.provenance import CalculationRun
        run2 = CalculationRun.create(
            snapshot=snap2,
            result=compute(eligible=["p1"],
                           observations=snap2["observations"],
                           target="80", universal_applicability=True))
        run2.input_observation_ids = ("rec-1",)
        runs = [run1, run2]
        dep1 = {"run_id": run1.id, "state": "accepted"}
        dep2 = {"run_id": run2.id, "state": "accepted"}
        commit = correction_propagation(
            observations=observations, runs=runs,
            dependents=[dep1, dep2])
        outcome = commit(
            {"record_ref": "rec-1", "new_value": 95,
             "tenant_id": "tenant-a", "program_id": "program-1"},
            {"action": "correction.approved"})
        self.assertEqual(len(outcome["new_runs"]), 2)
        values = sorted(
            str(r.result["improvement_pp"]) for r in outcome["new_runs"])
        self.assertEqual(values, ["25", "35"])
        self.assertNotEqual(dep1["run_id"], dep2["run_id"])
        self.assertEqual(dep1["state"], "needs_re_review")
        self.assertEqual(dep2["state"], "needs_re_review")
        self.assertEqual(run1.state, "superseded")
        self.assertEqual(run2.state, "superseded")
