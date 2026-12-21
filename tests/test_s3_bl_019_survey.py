import unittest
from datetime import datetime, timezone

from qisha.modules.m13.survey import SurveyError, SurveyService

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
ME = {"user_id": "me-1", "tenant_id": "t-1", "role": "MEOfficer"}
PAYLOAD = {"cohort_id": "c-1", "instrument_version": "sat-1",
           "closes_at": "2026-12-22T00:00:00Z"}


def make(invited=5, proof=None, fail_audit=False):
    def source(kind, payload, principal):
        return {"tenant_id": "t-1", "cohort_id": "c-1",
                "instrument_version": "sat-1",
                "instrument_approved": True,
                "instrument_type": "satisfaction",
                "purpose_notice_channel": "survey",
                "purpose_notice_approved": True,
                "purpose_notice_version": "pn-s1",
                "invited_ids": [f"tip-{i}" for i in range(invited)],
                "items": [{"item_id": "q-1", "choices": [
                    "agree", "disagree", "not_applicable"]}]}
    def record(event):
        if fail_audit:
            raise RuntimeError
    return SurveyService(source, permit=lambda p, s: True,
                         record_event=record,
                         disclosure_proof=proof, clock=lambda: NOW,
                         commit_response=lambda r, e: None)


def te(i):
    return {"user_id": f"te-{i}", "tenant_id": "t-1", "role": "Trainee",
            "trainee_id": f"tip-{i}"}


class SurveyTests(unittest.TestCase):
    def test_ac041_separate_withheld_cells(self):
        svc = make(invited=5)
        s = svc.create_survey(ME, PAYLOAD, "k-1")
        self.assertEqual(len(svc.my_surveys(te(0))["items"]), 1)
        for i in range(3):
            svc.submit_response(te(i), s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "agree"}}, f"k-r{i}")
        view = svc.get_survey(ME, s["id"])
        # 3 respondents / 2 non-respondents: separate slots, suppressed
        self.assertEqual(view["respondents"], {"state": "withheld"})
        self.assertEqual(view["non_respondents"], {"state": "withheld"})
        self.assertEqual(view["not_applicable"], {"state": "withheld"})
        self.assertEqual(len(svc.my_responses(te(0))["items"]), 1)
        self.assertEqual(svc.my_responses(te(4))["items"], [])

    def test_release_only_with_proof_and_floor(self):
        svc = make(invited=12, proof=lambda scope: True)
        s = svc.create_survey(ME, PAYLOAD, "k-1")
        for i in range(6):
            svc.submit_response(te(i), s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "agree"}}, f"k-r{i}")
        view = svc.get_survey(ME, s["id"])
        self.assertEqual(view["respondents"],
                         {"state": "available", "n": 6})
        self.assertEqual(view["non_respondents"],
                         {"state": "available", "n": 6})
        svc2 = make(invited=12, proof=lambda scope: False)
        s2 = svc2.create_survey(ME, PAYLOAD, "k-1")
        for i in range(6):
            svc2.submit_response(te(i), s2["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "agree"}}, f"k-r{i}")
        self.assertEqual(svc2.get_survey(ME, s2["id"])["respondents"],
                         {"state": "withheld"})

    def test_purpose_free_text_and_duplicate_refused(self):
        svc = make()
        s = svc.create_survey(ME, PAYLOAD, "k-1")
        with self.assertRaises(SurveyError):
            svc.submit_response(te(0), s["id"], {
                "purpose_notice_version": "missing",
                "answers": {"q-1": "agree"}}, "k-a")
        with self.assertRaises(SurveyError):
            svc.submit_response(te(0), s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "my free text"}}, "k-b")
        with self.assertRaises(SurveyError):
            svc.submit_response(te(0), s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "agree"}, "note": "x"}, "k-c")
        svc.submit_response(te(0), s["id"], {
            "purpose_notice_version": "pn-s1",
            "answers": {"q-1": "not_applicable"}}, "k-d")
        with self.assertRaises(SurveyError) as cm:
            svc.submit_response(te(0), s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "agree"}}, "k-e")
        self.assertEqual(cm.exception.status, 409)
        outsider = {"user_id": "te-9", "tenant_id": "t-1",
                    "role": "Trainee", "trainee_id": "tip-99"}
        with self.assertRaises(SurveyError) as cm:
            svc.submit_response(outsider, s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "agree"}}, "k-f")
        self.assertEqual(cm.exception.status, 404)

    def test_audit_failure_rolls_back(self):
        svc = make(fail_audit=True)
        with self.assertRaises(SurveyError) as cm:
            svc.create_survey(ME, PAYLOAD, "k-1")
        self.assertEqual(cm.exception.status, 503)


class SurveyComplementTests(unittest.TestCase):
    def test_substantive_complement_below_floor_withheld(self):
        svc = make(invited=12, proof=lambda scope: True)
        s = svc.create_survey(ME, PAYLOAD, "k-1")
        for i in range(5):
            svc.submit_response(te(i), s["id"], {
                "purpose_notice_version": "pn-s1",
                "answers": {"q-1": "not_applicable"}}, f"k-n{i}")
        svc.submit_response(te(5), s["id"], {
            "purpose_notice_version": "pn-s1",
            "answers": {"q-1": "agree"}}, "k-n5")
        view = svc.get_survey(ME, s["id"])
        self.assertEqual(view["respondents"], {"state": "withheld"})
        self.assertEqual(view["not_applicable"], {"state": "withheld"})


class SurveyHttpTests(unittest.TestCase):
    def test_http_journey(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from wsgiref.simple_server import WSGIRequestHandler, make_server
        from qisha.composition import create_assessment_profile
        from qisha.modules.m13.assessment import AssessmentService
        svc = make()
        assessment = AssessmentService(
            lambda *a: {}, permit=lambda p, s: True,
            record_event=lambda e: None,
            commit_attempt=lambda r, e: None, clock=lambda: NOW)
        principals = {"me": ME, "te": te(0)}
        app = create_assessment_profile(
            assessment=assessment, survey=svc,
            resolve_principal=lambda e: principals.get(
                e.get("HTTP_X_USER")),
            check_unsafe=lambda e, p: e.get("HTTP_X_CSRF") == "ok")

        class Quiet(WSGIRequestHandler):
            def log_message(self, *a):
                pass
        server = make_server("127.0.0.1", 0, app, handler_class=Quiet)
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(method, path, user, payload=None, headers=None):
            req = urllib.request.Request(
                base + path, method=method,
                data=json.dumps(payload).encode() if payload else None,
                headers={"X-User": user, "X-CSRF": "ok",
                         "Content-Type": "application/json",
                         **(headers or {})})
            try:
                with urllib.request.urlopen(req) as resp:
                    return resp.status, json.loads(resp.read())
            except urllib.error.HTTPError as exc:
                with exc:
                    return exc.code, json.loads(exc.read())
        try:
            status, s = call("POST", "/api/v1/surveys", "me", PAYLOAD,
                             {"Idempotency-Key": "h-1"})
            self.assertEqual(status, 201)
            status, mine = call("GET", "/api/v1/me/surveys", "te")
            self.assertEqual((status, len(mine["items"])), (200, 1))
            status, r = call(
                "POST", f"/api/v1/me/surveys/{s['id']}/responses", "te",
                {"purpose_notice_version": "pn-s1",
                 "answers": {"q-1": "agree"}},
                {"Idempotency-Key": "h-2"})
            self.assertEqual(status, 201)
            status, view = call("GET", f"/api/v1/surveys/{s['id']}", "me")
            self.assertEqual(view["respondents"], {"state": "withheld"})
            status, own = call("GET", "/api/v1/me/feedback-responses",
                               "te")
            self.assertEqual(len(own["items"]), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
