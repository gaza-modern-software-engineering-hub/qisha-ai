import unittest
from datetime import datetime, timezone

from qisha.modules.m05.quarantine import (
    QuarantineError, QuarantineService)

ME = {"tenant_id": "t1", "user_id": "me2", "role": "MEOfficer",
      "step_up": True}
UPLOADER = {"tenant_id": "t1", "user_id": "me1", "role": "MEOfficer",
            "step_up": True}


def make(competency=False):
    cases = {"case1": {
        "tenant_id": "t1", "cohort_id": "c1", "state": "open",
        "version": 1, "decision": None, "uploader_id": "me1",
        "requester_id": "me9", "record_ids": ["r1", "r2"],
        "competency_affecting": competency}}
    events = []
    service = QuarantineService(
        cases, permit=lambda *a: True,
        record_event=events.append,
        clock=lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    return service, cases, events


class QuarantineTests(unittest.TestCase):
    def test_independent_resolve_appends_events(self):
        service, cases, events = make()
        result = service.resolve(
            ME, "case1",
            {"decision": "accept_record", "reason": "verified",
             "accepted_record_id": "r1"}, if_match='"1"')
        self.assertEqual(result["state"], "resolved")
        self.assertEqual(len(service.decisions), 1)
        self.assertEqual(
            [e["status"] for e in service.status_events],
            ["accepted", "rejected"])
        self.assertEqual(events[0]["action"], "quarantine.resolved")
        self.assertNotIn("verified", str(events))

    def test_uploader_cannot_resolve(self):
        service, _, _ = make()
        with self.assertRaises(QuarantineError) as ctx:
            service.resolve(
                UPLOADER, "case1",
                {"decision": "reject_all", "reason": "x"},
                if_match='"1"')
        self.assertEqual(ctx.exception.status, 403)

    def test_competency_requires_escalation_then_expert(self):
        service, cases, _ = make(competency=True)
        with self.assertRaises(QuarantineError) as ctx:
            service.resolve(
                ME, "case1",
                {"decision": "reject_all", "reason": "x"},
                if_match='"1"')
        self.assertEqual(ctx.exception.code, "escalation_required")
        service.escalate(ME, "case1", {"reason": "competency"},
                         if_match='"1"')
        expert = {"tenant_id": "t1", "user_id": "ex1",
                  "role": "ExpertApprover", "step_up": True}
        result = service.resolve(
            expert, "case1",
            {"decision": "reject_all", "reason": "reviewed"},
            if_match='"2"')
        self.assertEqual(result["state"], "resolved")
        self.assertEqual(len(service.decisions), 2)

    def test_audit_failure_rolls_back(self):
        service, cases, _ = make()
        service._record = lambda event: (_ for _ in ()).throw(
            RuntimeError("audit down"))
        with self.assertRaises(QuarantineError) as ctx:
            service.resolve(
                ME, "case1",
                {"decision": "reject_all", "reason": "x"},
                if_match='"1"')
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(cases["case1"]["state"], "open")
        self.assertEqual(service.decisions, [])


    def test_http_resolve_journey(self):
        from qisha.modules.m05.quarantine_http import (
            create_quarantine_app)
        import io
        import json as jsonlib
        service, cases, _ = make()
        app = create_quarantine_app(
            service, resolve_principal=lambda env: ME,
            check_unsafe=lambda env, p: True)
        body = jsonlib.dumps(
            {"decision": "reject_all", "reason": "x"}).encode()
        status = []
        result = app({
            "PATH_INFO": "/api/v1/quarantine-cases/case1/resolve",
            "REQUEST_METHOD": "POST",
            "CONTENT_LENGTH": str(len(body)),
            "HTTP_IF_MATCH": '"1"',
            "wsgi.input": io.BytesIO(body)},
            lambda s, h: status.append(s))
        self.assertTrue(status[0].startswith("200"))
        self.assertEqual(cases["case1"]["state"], "resolved")


    def test_csrf_required(self):
        from qisha.modules.m05.quarantine_http import (
            create_quarantine_app)
        import io
        import json as jsonlib
        service, cases, _ = make()
        app = create_quarantine_app(
            service, resolve_principal=lambda env: ME)
        body = jsonlib.dumps(
            {"decision": "reject_all", "reason": "x"}).encode()
        status = []
        app({"PATH_INFO": "/api/v1/quarantine-cases/case1/resolve",
             "REQUEST_METHOD": "POST",
             "CONTENT_LENGTH": str(len(body)),
             "HTTP_IF_MATCH": '"1"',
             "wsgi.input": io.BytesIO(body)},
            lambda s, h: status.append(s))
        self.assertTrue(status[0].startswith("403"))
        self.assertEqual(cases["case1"]["state"], "open")


    def test_committed_resolution_marks_runs_stale(self):
        from types import SimpleNamespace
        service, cases, events = make()
        cases["case1"]["batch_state"] = "committed"
        run = SimpleNamespace(id="run1", state="current",
                              stale_reason=None)
        from qisha.modules.m06.provenance import mark_stale
        service._mark_stale = mark_stale
        service._dependent_runs = [run]
        service._dependents = [{"run_id": "run1"}]
        service.resolve(
            ME, "case1",
            {"decision": "reject_all", "reason": "x"},
            if_match='"1"')
        self.assertEqual(run.state, "stale")
        self.assertTrue(service._dependents[0]["stale"])


if __name__ == "__main__":
    unittest.main()
