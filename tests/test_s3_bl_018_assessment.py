import json
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.composition import create_assessment_profile
from qisha.modules.m13.assessment import AssessmentError, AssessmentService

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
TR = {"user_id": "tr-1", "tenant_id": "t-1", "role": "Trainer"}
TE = {"user_id": "te-1", "tenant_id": "t-1", "role": "Trainee",
      "trainee_id": "tip-1"}


def source(kind, payload, principal):
    if kind == "assessor":
        return {"tenant_id": "t-1", "cohort_id": "c-1",
                "assessor_id": "tr-1", "assessor_duty": True,
                "rubric_approved": True, "rubric_version": "rub-1",
                "agreement_plan": True, "membership_id": "tip-1",
                "indicator": "ind-1", "instrument_version": "inst-1",
                "occurrence_id": "occ-1", "score_min": 0, "score_max": 5,
                "instrument_type": "observed_performance"}
    return {"tenant_id": "t-1", "cohort_id": "c-1",
            "instrument_version": "inst-1", "occurrence_id": "occ-1",
            "instrument_approved": True, "instrument_type": "knowledge",
            "occurrence_approved": True, "attempt_policy_approved": True,
            "max_attempts": 2, "purpose_notice_channel":
            "internal_assessment", "purpose_notice_approved": True,
            "purpose_notice_version": "pn-1",
            "items": [{"item_id": "i-1", "item_version": "iv-1",
                       "min_value": 0, "max_value": 100}],
            "trainee_ids": ["tip-1", "tip-2"]}


def make(events=None, commits=None, fail_audit=False):
    def record(event):
        if fail_audit:
            raise RuntimeError
        (events if events is not None else []).append(event)
    return AssessmentService(
        source, permit=lambda p, s: True, record_event=record,
        commit_attempt=lambda r, e: (commits if commits is not None
                                     else []).append((r, e)),
        clock=lambda: NOW)


PAYLOAD = {"cohort_id": "c-1", "instrument_version": "inst-1",
           "occurrence_id": "occ-1",
           "window_start": "2026-12-21T00:00:00Z",
           "window_end": "2026-12-22T00:00:00Z"}


class AssessmentTests(unittest.TestCase):
    def test_journey_lock_and_versioned_observation(self):
        events, commits = [], []
        svc = make(events, commits)
        s = svc.create_session(TR, PAYLOAD, "k-1")
        self.assertEqual(svc.create_session(TR, PAYLOAD, "k-1"), s)
        self.assertEqual(len(svc.my_assessments(TE)["items"]), 1)
        a = svc.start_attempt(TE, s["id"],
                              {"purpose_notice_version": "pn-1"}, "k-2")
        self.assertEqual(a["attempt_seq"], 1)
        r = svc.submit_attempt(TE, s["id"], a["id"],
                               {"answers": {"i-1": 80}}, 1, "k-3")
        self.assertEqual(r["observation_count"], 1)
        obs = commits[0][0]["observations"][0]
        self.assertEqual((obs["item_version"], obs["attempt_seq"]),
                         ("iv-1", 1))
        # replay does not duplicate effect
        svc.submit_attempt(TE, s["id"], a["id"],
                           {"answers": {"i-1": 80}}, 1, "k-3")
        self.assertEqual(len(commits), 1)
        locked = svc.lock_session(TR, s["id"], 1)
        self.assertEqual(locked["state"], "locked")
        with self.assertRaises(AssessmentError) as cm:
            svc.start_attempt(TE, s["id"],
                              {"purpose_notice_version": "pn-1"}, "k-4")
        self.assertEqual((cm.exception.status, cm.exception.code),
                         (409, "assessment_locked"))

    def test_scope_policy_and_audit_failure(self):
        svc = make(fail_audit=True)
        with self.assertRaises(AssessmentError) as cm:
            svc.create_session(TR, PAYLOAD, "k-1")
        self.assertEqual(cm.exception.status, 503)
        svc = make()
        s = svc.create_session(TR, PAYLOAD, "k-1")
        outsider = dict(TE, trainee_id="tip-9")
        with self.assertRaises(AssessmentError) as cm:
            svc.start_attempt(outsider, s["id"],
                              {"purpose_notice_version": "pn-1"}, "k-9")
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(AssessmentError):
            svc.start_attempt(TE, s["id"],
                              {"purpose_notice_version": "pn-old"}, "k-8")
        for i in range(2):
            svc.start_attempt(TE, s["id"],
                              {"purpose_notice_version": "pn-1"},
                              f"k-a{i}")
        with self.assertRaises(AssessmentError) as cm:
            svc.start_attempt(TE, s["id"],
                              {"purpose_notice_version": "pn-1"}, "k-a3")
        self.assertEqual(cm.exception.status, 409)

    def test_assessor_score_separate_grain(self):
        svc = make()
        payload = {"membership_id": "tip-1", "indicator": "ind-1",
                   "instrument_version": "inst-1",
                   "occurrence_id": "occ-1", "rubric_version": "rub-1",
                   "cohort_id": "c-1", "score": 4}
        r = svc.create_assessor_score(TR, payload, "k-s1")
        self.assertNotIn("competency", r)
        with self.assertRaises(AssessmentError) as cm:
            svc.create_assessor_score(TR, payload, "k-s2")
        self.assertEqual(cm.exception.status, 409)

    def test_http_journey(self):
        svc = make()
        principals = {"tr": TR, "te": TE}
        app = create_assessment_profile(
            assessment=svc,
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
            status, s = call("POST", "/api/v1/assessment-sessions", "tr",
                             PAYLOAD, {"Idempotency-Key": "h-1"})
            self.assertEqual(status, 201)
            status, a = call(
                "POST", f"/api/v1/me/assessments/{s['id']}/attempts",
                "te", {"purpose_notice_version": "pn-1"},
                {"Idempotency-Key": "h-2"})
            self.assertEqual(status, 201)
            status, r = call(
                "POST",
                f"/api/v1/me/assessments/{s['id']}/attempts/{a['id']}"
                "/submit", "te", {"answers": {"i-1": 70}},
                {"Idempotency-Key": "h-3", "If-Match": '"1"'})
            self.assertEqual((status, r["state"]), (200, "submitted"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class TraineePermitTests(unittest.TestCase):
    def test_trainee_permit_denial_blocks_attempt(self):
        svc = AssessmentService(
            source,
            permit=lambda p, s: p["role"] != "Trainee",
            record_event=lambda e: None,
            commit_attempt=lambda r, e: None, clock=lambda: NOW)
        s = svc.create_session(TR, PAYLOAD, "k-1")
        with self.assertRaises(AssessmentError) as cm:
            svc.start_attempt(TE, s["id"],
                              {"purpose_notice_version": "pn-1"}, "k-2")
        self.assertEqual(cm.exception.status, 403)
