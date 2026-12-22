"""S4 Batch 3 M09 evidence for AC-019/022/024/025/026/045/119/237/
238/240/241/242/246.  Synthetic L2 fixtures only; assertions are
paraphrased from the official criteria held outside Git.
"""

import json
import threading
import unittest
import urllib.error
import urllib.request
from datetime import timedelta
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m09.http import create_review_app
from qisha.modules.m09.review import ReviewError, ReviewService
from tests.test_s2_bl_006_recommendations import ME, NOW, permit
from tests.test_s2_bl_008_review import REVIEWER, TM, make
from tests.test_s2_bl_009_actions import BODY as ACTION_BODY
from tests.test_s2_bl_009_actions import OWNER, make as make_actions
from tests.test_s2_bl_010_followup import BODY as FOLLOWUP_BODY
from tests.test_s2_bl_010_followup import ME as FOLLOWUP_ME
from tests.test_s2_bl_010_followup import TM as FOLLOWUP_TM
from tests.test_s2_bl_010_followup import make as make_followup


def assign_expert(reviews, draft):
    return reviews.assign(
        TM, draft["id"],
        {"reviewer_id": "ex2", "reviewer_role": "ExpertApprover",
         "cohort_trainer_id": "tr1"}, if_match='"1"')


class ReviewEvidenceTests(unittest.TestCase):
    def test_ac019_reject_reason_saved_with_reviewer_time_version(self):
        _, reviews, store, _, draft = make()
        assigned = assign_expert(reviews, draft)
        with self.assertRaises(ReviewError):
            reviews.decide(
                REVIEWER, draft["id"],
                {"decision": "reject", "reason": "  ",
                 "draft_sha256": draft["draft_sha256"]},
                if_match=f'"{assigned["version"]}"')
        self.assertEqual(store.reviews, {})
        self.assertEqual(store.recommendations[draft["id"]].state,
                         "pending_review")
        decided = reviews.decide(
            REVIEWER, draft["id"],
            {"decision": "reject", "reason": "Evidence is insufficient.",
             "draft_sha256": draft["draft_sha256"]},
            if_match=f'"{assigned["version"]}"')
        record = store.reviews[decided["review_id"]]
        self.assertEqual(decided["state"], "rejected")
        self.assertEqual(record["reviewer_id"], "ex2")
        self.assertEqual(record["decided_at"], NOW.isoformat())
        self.assertEqual(record["draft_sha256"], draft["draft_sha256"])
        self.assertEqual(record["review_cycle"], 1)
        self.assertEqual(decided["version"], assigned["version"] + 1)
        self.assertFalse(any("certificate" in key
                             for key in record))
        self.assertFalse(any("certificate" in key for key in decided))

    def test_ac237_audit_field_set_and_retention_separation(self):
        _, reviews, store, events, draft = make()
        assigned = assign_expert(reviews, draft)
        decided = reviews.decide(
            REVIEWER, draft["id"],
            {"decision": "modify", "reason": "Synthetic private reason.",
             "modified_text": "Synthetic modified decision text.",
             "draft_sha256": draft["draft_sha256"]},
            if_match=f'"{assigned["version"]}"')
        audit = [e for e in events if e["action"] == "review.decided"]
        self.assertEqual(len(audit), 1)
        event = audit[0]
        self.assertEqual(set(event), {
            "action", "actor_id", "tenant_id", "cohort_id",
            "recommendation_id", "review_id", "decision",
            "reason_code", "reason_ref", "draft_sha256", "coi_result",
            "review_cycle", "version", "occurred_at"})
        self.assertEqual(event["actor_id"], "ex2")
        self.assertEqual(event["tenant_id"], "t1")
        self.assertEqual(event["cohort_id"], "c1")
        self.assertEqual(event["review_id"], decided["review_id"])
        self.assertEqual(event["decision"], "modify")
        self.assertEqual(event["reason_code"], "modify")
        self.assertEqual(event["version"], decided["version"])
        self.assertEqual(event["review_cycle"], 1)
        self.assertEqual(event["occurred_at"], NOW.isoformat())
        serialized = json.dumps(event)
        self.assertNotIn("Synthetic private reason", serialized)
        self.assertNotIn("Synthetic modified decision text", serialized)
        record = store.reviews[decided["review_id"]]
        self.assertEqual(record["reason_text"],
                         "Synthetic private reason.")
        self.assertEqual(record["modified_text"],
                         "Synthetic modified decision text.")

    def test_ac238_coi_http_wording_and_event(self):
        _, reviews, store, events, draft = make()
        principals = {"tm": TM}
        app = create_review_app(
            reviews,
            resolve_principal=lambda h: principals.get(
                h.get("x-test-principal")),
            check_unsafe=lambda h: h.get("x-csrf-token") == "csrf")
        server = make_server(
            "127.0.0.1", 0, app,
            handler_class=type("Q", (WSGIRequestHandler,),
                               {"log_message": lambda *a: None}))
        threading.Thread(target=server.serve_forever,
                         daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            for language, wording in (
                    ("en", "alternate reviewer"),
                    ("ar", "مراجعًا بديلًا")):
                request = urllib.request.Request(
                    f"{base}/api/v1/recommendations/{draft['id']}"
                    f"/reviewer-assignment?language={language}",
                    method="POST",
                    data=json.dumps({
                        "reviewer_id": "me1",
                        "reviewer_role": "ExpertApprover",
                        "cohort_trainer_id": "tr1"}).encode(),
                    headers={"x-test-principal": "tm",
                             "x-csrf-token": "csrf",
                             "content-type": "application/json",
                             "if-match": '"1"'})
                try:
                    with urllib.request.urlopen(request) as response:
                        status = response.status
                        body = json.loads(response.read())
                except urllib.error.HTTPError as error:
                    with error:
                        status = error.code
                        body = json.loads(error.read() or b"{}")
                self.assertEqual(status, 422)
                self.assertEqual(body["error"]["code"], "coi_violation")
                self.assertIn(wording, body["error"]["message"])
        finally:
            server.shutdown()
            server.server_close()
        blocked = [e for e in events
                   if e["action"] == "review.coi_blocked"]
        self.assertEqual(len(blocked), 2)
        self.assertTrue(all(
            e["reason_code"] == "alternate_reviewer_required"
            and e["reviewer_id"] == "me1"
            and e["tenant_id"] == "t1" and e["cohort_id"] == "c1"
            and e["occurred_at"] == NOW.isoformat()
            for e in blocked))
        self.assertEqual(store.recommendations[draft["id"]].state,
                         "draft")
        self.assertEqual(store.reviews, {})

    def test_ac238_coi_audit_never_stores_supplied_value(self):
        secret = "pass" + "word=synthetic-secret-value"
        for reviewer_id, result, code in (
                (secret, "invalid", "invalid_request"),
                ("outsider1", "ineligible", "coi_violation"),
                (["unhashable"], "invalid", "invalid_request"),
                (None, "invalid", "invalid_request")):
            with self.subTest(reviewer_id=repr(reviewer_id)):
                _, reviews, store, events, draft = make()
                escalation = reviews.assign(
                    TM, draft["id"], {"reviewer_id": None},
                    if_match='"1"')
                with self.assertRaises(ReviewError) as caught:
                    reviews.assign_escalation(
                        REVIEWER, escalation["escalation_id"],
                        {"reviewer_id": reviewer_id},
                        if_match=f'"{escalation["version"]}"')
                self.assertEqual(caught.exception.status, 422)
                self.assertEqual(caught.exception.code, code)
                blocked = [e for e in events
                           if e["action"] == "review.coi_blocked"]
                self.assertEqual(len(blocked), 1)
                self.assertEqual(blocked[0]["coi_result"], result)
                self.assertIsNone(blocked[0]["reviewer_id"])
                self.assertNotIn(secret, json.dumps(events))
                rec = store.recommendations[draft["id"]]
                self.assertEqual(rec.state, "pending_reviewer")
                self.assertEqual(rec.version, escalation["version"])
        # Secret-shaped ID on the direct assign path, and audit
        # failure on the refusal path fails closed with 503.
        _, reviews, store, events, draft = make()
        with self.assertRaises(ReviewError) as caught:
            reviews.assign(
                TM, draft["id"],
                {"reviewer_id": secret,
                 "reviewer_role": "ExpertApprover",
                 "cohort_trainer_id": "tr1"}, if_match='"1"')
        self.assertEqual(caught.exception.code, "invalid_request")
        self.assertNotIn(secret, json.dumps(events))
        self.assertEqual(
            store.recommendations[draft["id"]].version, 1)
        _, reviews, store, events, draft = make()
        reviews._record = lambda event: (_ for _ in ()).throw(
            RuntimeError("audit down"))
        with self.assertRaises(ReviewError) as caught:
            reviews.assign(
                TM, draft["id"],
                {"reviewer_id": "me1",
                 "reviewer_role": "ExpertApprover",
                 "cohort_trainer_id": "tr1"}, if_match='"1"')
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(
            store.recommendations[draft["id"]].state, "draft")

    def test_ac045_limited_evidence_escalation_institutional_decision(self):
        _, reviews, store, events, draft = make()
        escalation = reviews.escalate(
            ME, draft["id"],
            {"reason_code": "limited_evidence_publication"},
            idempotency_key="ac045")
        self.assertEqual(escalation["state"], "open")
        assigned = reviews.assign_escalation(
            REVIEWER, escalation["id"], {"reviewer_id": "tm1"},
            if_match='"1"')
        self.assertEqual(assigned["state"], "assigned")
        rec = store.recommendations[draft["id"]]
        decided = reviews.decide(
            {**TM, "step_up": True, "grants": ["DELEGATED_REVIEW"]},
            draft["id"],
            {"decision": "accept",
             "reason": "Limited evidence may be published with caveats.",
             "draft_sha256": draft["draft_sha256"]},
            if_match=f'"{rec.version}"')
        self.assertEqual(decided["state"], "accepted")
        self.assertEqual(
            store.reviews[decided["review_id"]]["reviewer_id"], "tm1")
        self.assertIn("escalation.raised",
                      [e["action"] for e in events])
        self.assertIn("escalation.assigned",
                      [e["action"] for e in events])

    def test_ac241_delegated_trainer_own_cohort_refused_and_referred(self):
        _, _, store, events, draft = make()
        reviews = ReviewService(
            store, permit=permit, record_event=events.append,
            clock=lambda: NOW, cohort_trainer=lambda cohort_id: "tr1",
            eligible_reviewers=lambda rec: {"tr1", "ex2", "tm1"})
        with self.assertRaises(ReviewError) as caught:
            reviews.assign(
                TM, draft["id"],
                {"reviewer_id": "tr1",
                 "reviewer_role": "ExpertApprover",
                 "cohort_trainer_id": "tr1"}, if_match='"1"')
        self.assertEqual(caught.exception.status, 422)
        pending = reviews.assign(
            TM, draft["id"],
            {"reviewer_id": None, "cohort_trainer_id": "tr1"},
            if_match='"1"')
        self.assertEqual(pending["state"], "pending_reviewer")
        self.assertTrue(pending["escalation_id"])
        trainer = {"tenant_id": "t1", "user_id": "tr1",
                   "role": "ExpertApprover", "step_up": True,
                   "grants": ["DELEGATED_REVIEW"]}
        with self.assertRaises(ReviewError):
            reviews.decide(
                trainer, draft["id"],
                {"decision": "accept", "reason": "ok",
                 "draft_sha256": draft["draft_sha256"]},
                if_match=f'"{pending["version"]}"')
        self.assertEqual(store.reviews, {})

    def test_ac242_deadline_passage_no_implicit_decision(self):
        _, reviews, store, events, draft = make()
        current = [NOW]
        reviews._clock = lambda: current[0]
        pending = reviews.assign(
            TM, draft["id"],
            {"reviewer_id": None, "cohort_trainer_id": "tr1"},
            if_match='"1"')
        current[0] = NOW + timedelta(days=3650)
        rec = store.recommendations[draft["id"]]
        self.assertEqual(rec.state, "pending_reviewer")
        self.assertEqual(rec.version, pending["version"])
        self.assertEqual(store.reviews, {})
        escalations = reviews.list_escalations(REVIEWER)
        self.assertEqual(len(escalations), 1)
        self.assertEqual(escalations[0]["id"],
                         pending["escalation_id"])
        with self.assertRaises(ReviewError):
            reviews.decide(
                REVIEWER, draft["id"],
                {"decision": "accept", "reason": "late",
                 "draft_sha256": draft["draft_sha256"]},
                if_match=f'"{pending["version"]}"')
        self.assertEqual(rec.state, "pending_reviewer")
        self.assertNotIn("review.decided",
                         [e["action"] for e in events])


class ActionFollowupEvidenceTests(unittest.TestCase):
    def test_ac022_accepted_without_due_date_refused(self):
        svc, events = make_actions()
        for body in ({k: v for k, v in ACTION_BODY.items()
                      if k != "due_date"},
                     {**ACTION_BODY, "due_date": None},
                     {**ACTION_BODY, "due_date": ""}):
            with self.assertRaises(ReviewError) as caught:
                svc.create(TM, "rev1", body, "ac022")
            self.assertEqual(caught.exception.status, 422)
        self.assertEqual(svc.actions, {})
        self.assertEqual(events, [])
        created = svc.create(TM, "rev1", dict(ACTION_BODY), "ac022-ok")
        self.assertEqual(created["state"], "open")

    def test_ac024_outside_window_and_unavailable_absence_reason(self):
        svc, _ = make_followup()
        fu = svc.declare(FOLLOWUP_ME, "act1", dict(FOLLOWUP_BODY),
                         "ac024-a")
        outcome = svc.outcome(
            FOLLOWUP_ME, fu["id"], {"outcome_run_id": "late"}, '"1"')
        self.assertEqual(outcome["label"], "inconclusive")

        svc, _ = make_followup()
        fu = svc.declare(FOLLOWUP_ME, "act1", dict(FOLLOWUP_BODY),
                         "ac024-b")
        # FR-025's canonical stored label for the AC-024 unavailable
        # case is no_data; the absence reason is mandatory.
        with self.assertRaises(ReviewError):
            svc.outcome(FOLLOWUP_ME, fu["id"],
                        {"absence_reason_code": ""}, '"1"')
        outcome = svc.outcome(
            FOLLOWUP_ME, fu["id"],
            {"absence_reason_code": "no_measurement"}, '"1"')
        self.assertEqual(outcome["label"], "no_data")
        self.assertEqual(outcome["absence_reason_code"],
                         "no_measurement")

    def test_ac025_done_action_and_inconclusive_followup_separate(self):
        actions, _ = make_actions()
        action = actions.create(TM, "rev1", dict(ACTION_BODY), "ac025")
        action = actions.patch(OWNER, action["id"],
                               {"state": "in_progress"}, '"1"')
        action = actions.patch(OWNER, action["id"],
                               {"state": "done"}, '"2"')
        followups, _ = make_followup()
        fu = followups.declare(FOLLOWUP_ME, "act1",
                               dict(FOLLOWUP_BODY), "ac025")
        fu = followups.outcome(FOLLOWUP_ME, fu["id"],
                               {"outcome_run_id": "late"}, '"1"')
        report = {"action_state": action["state"],
                  "follow_up_label": fu["label"]}
        self.assertEqual(report, {"action_state": "done",
                                  "follow_up_label": "inconclusive"})
        serialized = json.dumps(report).lower()
        for phrase in ("caused", "because of the action",
                       "attributable", "due to the action"):
            self.assertNotIn(phrase, serialized)

    def test_ac026_close_without_reason_refused_reopen_recorded(self):
        svc, events = make_followup()
        rec = {"id": "r1", "tenant_id": "t1", "cohort_id": "c1",
               "state": "accepted", "version": 3, "review_cycle": 1}
        reviewer = {"tenant_id": "t1", "user_id": "ex",
                    "role": "ExpertApprover", "step_up": True}
        for reason in ("", None):
            with self.assertRaises(ReviewError) as caught:
                svc.loop_event(reviewer, rec,
                               {"event": "close", "reason": reason},
                               '"3"')
            self.assertEqual(caught.exception.status, 422)
        self.assertEqual((rec["state"], rec["version"]),
                         ("accepted", 3))
        svc.loop_event(reviewer, rec,
                       {"event": "close", "reason": "complete"}, '"3"')
        reopened = svc.loop_event(
            reviewer, rec,
            {"event": "reopen", "reason": "new evidence"}, '"4"')
        self.assertEqual(rec["state"], "needs_re_review")
        self.assertEqual(reopened["event"], "reopen")
        self.assertEqual(reopened["review_cycle"], 2)
        self.assertEqual([e["action"] for e in events],
                         ["loop.closed", "loop.reopened"])

    def test_ac119_different_version_noncomparable_absence_reason(self):
        svc, _ = make_followup()
        svc._runs["different"] = {
            **svc._runs["out"], "instrument_version": "i2"}
        fu = svc.declare(FOLLOWUP_ME, "act1", dict(FOLLOWUP_BODY),
                         "ac119-a")
        outcome = svc.outcome(
            FOLLOWUP_ME, fu["id"], {"outcome_run_id": "different"},
            '"1"')
        self.assertEqual(outcome["label"], "inconclusive")

        svc, _ = make_followup()
        fu = svc.declare(FOLLOWUP_ME, "act1", dict(FOLLOWUP_BODY),
                         "ac119-b")
        with self.assertRaises(ReviewError):
            svc.outcome(FOLLOWUP_TM, fu["id"],
                        {"absence_reason_code": "no_measurement"},
                        '"1"')
        with self.assertRaises(ReviewError):
            svc.outcome(FOLLOWUP_ME, fu["id"],
                        {"absence_reason_code": "unknown"}, '"1"')
        self.assertIsNone(svc.follow_ups[fu["id"]]["label"])
        outcome = svc.outcome(
            FOLLOWUP_ME, fu["id"],
            {"absence_reason_code": "instrument_unavailable"}, '"1"')
        self.assertEqual(outcome["label"], "no_data")
        self.assertEqual(outcome["absence_reason_code"],
                         "instrument_unavailable")


class CrossRoleAndHumanGateTests(unittest.TestCase):
    def test_ac240_same_person_role_switch_cannot_approve_correction(self):
        from qisha.modules.m10.appeals import AppealError, AppealService
        from tests.test_s2_bl_014_appeals import Source
        events = []
        service = AppealService(
            Source(), permit=lambda p, s: True,
            record_event=events.append,
            commit_accept=lambda record, event: None)
        dual_me = {"user_id": "dual-1", "tenant_id": "tenant-a",
                   "role": "MEOfficer", "step_up": True}
        dual_tm = {**dual_me, "role": "TrainingManager"}
        created = service.request_correction(
            dual_me,
            {"record_ref": "rec-1", "field": "score",
             "new_value": 42, "reason": "synthetic correction"},
            idempotency_key="ac240")
        for approver in (dual_tm, dual_me):
            with self.assertRaises(AppealError) as caught:
                service.approve_correction(
                    approver, created["id"], {"reason": "verified"},
                    if_match=1)
            self.assertEqual(caught.exception.status, 403)
        self.assertEqual(
            service._corrections[created["id"]]["state"], "submitted")
        self.assertNotIn("correction.approved",
                         [e["event_type"] for e in events])

    def test_ac246_m09_automated_bypass_attempts_no_transition(self):
        _, reviews, store, events, draft = make()
        system = {"tenant_id": "t1", "user_id": "system",
                  "role": "ExpertApprover", "step_up": True}
        with self.assertRaises(ReviewError):
            reviews.assign(
                TM, draft["id"],
                {"reviewer_id": "me1",
                 "reviewer_role": "ExpertApprover",
                 "cohort_trainer_id": "tr1"}, if_match='"1"')
        assigned = assign_expert(reviews, draft)
        for principal, body in (
                ({**REVIEWER, "step_up": False},
                 {"decision": "accept", "reason": "auto",
                  "draft_sha256": draft["draft_sha256"]}),
                (REVIEWER,
                 {"decision": "accept", "reason": "",
                  "draft_sha256": draft["draft_sha256"]}),
                (system,
                 {"decision": "accept", "reason": "auto",
                  "draft_sha256": draft["draft_sha256"]})):
            with self.assertRaises(ReviewError):
                reviews.decide(
                    principal, draft["id"], body,
                    if_match=f'"{assigned["version"]}"')
        self.assertEqual(store.recommendations[draft["id"]].state,
                         "pending_review")
        self.assertEqual(store.reviews, {})

        actions, action_events = make_actions("reject")
        with self.assertRaises(ReviewError):
            actions.create(TM, "rev1", dict(ACTION_BODY), "ac246")
        self.assertEqual(actions.actions, {})
        self.assertEqual(action_events, [])

        followups, followup_events = make_followup()
        fu = followups.declare(FOLLOWUP_ME, "act1",
                               dict(FOLLOWUP_BODY), "ac246")
        with self.assertRaises(ReviewError):
            followups.outcome(
                FOLLOWUP_TM, fu["id"], {"outcome_run_id": "out"},
                '"1"')
        rec = {"id": "r1", "tenant_id": "t1", "cohort_id": "c1",
               "state": "accepted", "version": 3, "review_cycle": 1}
        with self.assertRaises(ReviewError):
            followups.loop_event(
                {"tenant_id": "t1", "user_id": "system",
                 "role": "ExpertApprover", "step_up": False},
                rec, {"event": "close", "reason": "auto"}, '"3"')
        self.assertEqual(rec["state"], "accepted")
        self.assertIsNone(followups.follow_ups[fu["id"]]["label"])
        self.assertNotIn("review.decided",
                         [e["action"] for e in events])
        self.assertNotIn("followup.recorded",
                         [e["action"] for e in followup_events])


if __name__ == "__main__":
    unittest.main()
