"""S4 Batch 3 G7 M10 evidence: AC-032/033/035/143/205/206/207/
243/244/245/256. Synthetic L2 only; paraphrased criteria."""

import copy
import json
import threading
import unittest
import urllib.error
import urllib.request
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.composition import create_appeals_profile
from qisha.modules.m10.appeals import AppealError, AppealService
from qisha.modules.m10.competency import CompetencyError, CompetencyService
from qisha.modules.m10.passport import PassportError, PassportService
from qisha.modules.m10.passport_http import create_passport_app
from tests.test_s2_bl_012_passport import DIMS, RAW, TENANT, TRAINEE, Source as PassportSource
from tests.test_s2_bl_013_competency import EXPERT, PAYLOAD, Source as CompetencySource
from tests.test_s2_bl_014_appeals import ME, ME1, TE, TR, Source as AppealSource
from tests import test_s2_bl_014_appeals as appeals_fixture


def passport_service(source=None, events=None):
    return PassportService(
        source or PassportSource(), permit=lambda *args: True,
        record_event=(events.append if events is not None
                      else lambda event: None))


def dims(evidence):
    result = copy.deepcopy(DIMS)
    result["evidence_sufficiency"] = evidence
    return result


class PassportEvidenceTests(unittest.TestCase):
    def test_ac032_all_sufficiency_states_with_instrument_source(self):
        cases = [
            ("sufficient", {"state": "sufficient",
                            "instrument_type": "observed_performance",
                            "instrument_version": "inst-v2",
                            "source_ref": "evidence-1"}),
            ("partial", {"state": "partial",
                         "instrument_type": "knowledge",
                         "instrument_version": "inst-v1",
                         "source_ref": "evidence-2"}),
            ("self_reported", {"state": "self_reported",
                               "instrument_type": "self_report",
                               "instrument_version": "survey-v1",
                               "source_ref": "evidence-3"}),
            ("insufficient", {"state": "insufficient",
                              "instrument_type": "knowledge",
                              "instrument_version": "inst-v1",
                              "source_ref": "evidence-4"}),
            ("unassessed", {"state": "unassessed"}),
        ]
        raw = copy.deepcopy(RAW)
        raw["skills"] = [
            {"skill_code": f"skill-{index}", "skill_version": "v1",
             "dimensions": dims(cell)}
            for index, (_state, cell) in enumerate(cases, 1)]
        result = passport_service(PassportSource(raw)).own(TRAINEE, "en")
        shown = [skill["dimensions"]["evidence_sufficiency"]
                 for skill in result["skills"]]
        self.assertEqual([cell["state"] for cell in shown],
                         [state for state, _cell in cases])
        self.assertEqual(shown, [cell for _state, cell in cases])
        self.assertNotEqual(shown[2]["state"], "sufficient")
        # Self-report can never be relabelled sufficient.
        raw["skills"] = [{"skill_code": "skill-x", "skill_version": "v1",
                          "dimensions": dims({
                              "state": "sufficient",
                              "instrument_type": "self_report",
                              "instrument_version": "survey-v1",
                              "source_ref": "evidence-x"})}]
        with self.assertRaises(PassportError) as caught:
            passport_service(PassportSource(raw)).own(TRAINEE, "en")
        self.assertEqual(caught.exception.status, 422)

    def test_ac205_other_trainee_uniform_not_found_no_name_count(self):
        # Service own-surface mismatch is a uniform 404.
        other = dict(TRAINEE, trainee_in_program_id="tip-2")
        with self.assertRaises(PassportError) as caught:
            passport_service().own(other, "en")
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (404, "not_found"))
        # HTTP institutional route as a trainee must also be the same
        # not-found shape, with no name/count/existence detail.
        app = create_passport_app(
            PassportSource(), resolve_principal=lambda environ: TRAINEE,
            permit=lambda *args: True, record_event=lambda event: None)
        bodies = []
        for path in ("/api/v1/passports/tip-2",
                     "/api/v1/passports/tip-missing"):
            seen = []
            body = b"".join(app(
                {"REQUEST_METHOD": "GET", "PATH_INFO": path,
                 "QUERY_STRING": "language=en"},
                lambda status, headers: seen.append(status)))
            self.assertTrue(seen[0].startswith("404"), (path, seen, body))
            bodies.append(json.loads(body))
        self.assertEqual(bodies[0], bodies[1])
        serialized = json.dumps(bodies[0]).lower()
        for forbidden in ("trainee-a1", "tip-2", "count", "total", "name"):
            self.assertNotIn(forbidden, serialized)

    def test_ac206_two_programs_separate_never_merged(self):
        records = {}
        for program, tip, skill in (
                ("program-1", "tip-1", "skill-one"),
                ("program-2", "tip-2", "skill-two")):
            raw = copy.deepcopy(RAW)
            raw.update(program_id=program, trainee_in_program_id=tip,
                       pseudonym=f"pseudo-{program}")
            raw["skills"] = [{"skill_code": skill, "skill_version": "v1",
                              "dimensions": copy.deepcopy(DIMS)}]
            records[(program, tip)] = raw

        class TwoProgramSource:
            def load_passport(self, principal, ident):
                return copy.deepcopy(records.get(
                    (principal["program_id"], ident), {}))

            def load_activity(self, principal):
                return []

        service = passport_service(TwoProgramSource())
        first = service.own(TRAINEE, "en")
        second_principal = dict(
            TRAINEE, program_id="program-2", trainee_in_program_id="tip-2")
        second = service.own(second_principal, "en")
        self.assertEqual(first["program_id"], "program-1")
        self.assertEqual(second["program_id"], "program-2")
        self.assertEqual([s["skill_code"] for s in first["skills"]],
                         ["skill-one"])
        self.assertEqual([s["skill_code"] for s in second["skills"]],
                         ["skill-two"])
        self.assertNotIn("program-2", json.dumps(first))
        self.assertNotIn("skill-two", json.dumps(first))
        self.assertNotIn("program-1", json.dumps(second))
        # Asking for program-2's record from program-1 context: 404.
        crossed = dict(TRAINEE, trainee_in_program_id="tip-2")
        with self.assertRaises(PassportError) as caught:
            service.own(crossed, "en")
        self.assertEqual(caught.exception.status, 404)

    def test_ac207_rich_source_no_raw_feedback_or_appeal_history(self):
        raw = copy.deepcopy(RAW)
        raw.update(raw_feedback_text="RAW-FEEDBACK-MARKER",
                   appeal_history=[{"state": "rejected",
                                    "reason": "APPEAL-MARKER"}],
                   handler_name="HANDLER-MARKER")
        raw["skills"][0].update(raw_feedback_text="RAW-FEEDBACK-MARKER",
                                appeal_history="APPEAL-MARKER")
        raw["skills"][0]["dimensions"] = dims({
            "state": "sufficient", "instrument_type": "knowledge",
            "instrument_version": "inst-v1", "source_ref": "evidence-1"})
        roles = [
            ({"user_id": "tr-1", "tenant_id": TENANT, "role": "Trainer",
              "program_id": "program-1"}, True),
            ({"user_id": "tm-1", "tenant_id": TENANT,
              "role": "TrainingManager", "program_id": "program-1"}, True),
            ({"user_id": "tm-2", "tenant_id": TENANT,
              "role": "TrainingManager", "program_id": "program-1",
              "tm_individual_grant": True}, False),
            ({"user_id": "me-1", "tenant_id": TENANT, "role": "MEOfficer",
              "program_id": "program-1"}, False),
            ({"user_id": "ex-1", "tenant_id": TENANT,
              "role": "ExpertApprover", "program_id": "program-1"}, False),
        ]
        for principal, summary in roles:
            with self.subTest(role=principal["role"], summary=summary):
                events = []
                result = passport_service(
                    PassportSource(raw), events).institutional(
                        principal, "tip-1", "en")
                serialized = json.dumps(result)
                for marker in ("RAW-FEEDBACK-MARKER", "APPEAL-MARKER",
                               "HANDLER-MARKER", "raw_feedback",
                               "appeal_history", "handler_name"):
                    self.assertNotIn(marker, serialized)
                dimensions = result["skills"][0]["dimensions"]
                self.assertEqual(len(dimensions), 7)
                self.assertIn("evidence_sufficiency", dimensions)
                if summary:
                    self.assertTrue(all(
                        set(cell) == {"state"}
                        for cell in dimensions.values()))
                else:
                    self.assertEqual(
                        dimensions["evidence_sufficiency"]["source_ref"],
                        "evidence-1")
                self.assertEqual(events[0]["action"],
                                 "passport.viewed_by_non_owner")

    def test_ac256_backend_notice_and_no_share_download_routes(self):
        principals = {"te": TRAINEE}
        app = create_passport_app(
            PassportSource(),
            resolve_principal=lambda environ: principals.get(
                environ.get("HTTP_X_USER", "")),
            permit=lambda *args: True, record_event=lambda event: None)
        server = make_server(
            "127.0.0.1", 0, app,
            handler_class=type("Q", (WSGIRequestHandler,),
                               {"log_message": lambda *args: None}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def call(path, method="GET"):
            request = urllib.request.Request(
                base + path, method=method, headers={"X-User": "te"})
            try:
                with urllib.request.urlopen(request) as response:
                    return response.status, json.loads(response.read() or b"{}")
            except urllib.error.HTTPError as error:
                with error:
                    return error.code, json.loads(error.read() or b"{}")

        try:
            status, english = call("/api/v1/me/passport?language=en")
            self.assertEqual(status, 200)
            self.assertIn("not a certificate", english["notice"])
            self.assertFalse(english["download_available"])
            self.assertFalse(english["share_available"])
            status, arabic = call("/api/v1/me/passport?language=ar")
            self.assertEqual(status, 200)
            self.assertIn("ليس شهادة", arabic["notice"])
            for path in ("/api/v1/me/passport/share",
                         "/api/v1/me/passport/download",
                         "/api/v1/me/passport.pdf",
                         "/api/v1/me/passport/certificate",
                         "/api/v1/public/passports/tip-1"):
                status, _body = call(path)
                self.assertEqual(status, 404, path)
            status, _body = call("/api/v1/me/passport/share", "POST")
            self.assertEqual(status, 405)
        finally:
            server.shutdown()
            server.server_close()


class CompetencyEvidenceTests(unittest.TestCase):
    def service(self, source=None, events=None):
        return CompetencyService(
            source or CompetencySource(), permit=lambda p, s: True,
            record_event=(events.append if events is not None
                          else lambda event: None))

    def assert_refused(self, payload, *, principal=EXPERT, source=None,
                       status=None):
        events = []
        service = self.service(source, events)
        with self.assertRaises(CompetencyError) as caught:
            service.decide(principal, payload, "evidence-key")
        if status is not None:
            self.assertEqual(caught.exception.status, status)
        self.assertEqual(events, [])
        self.assertEqual(service._decisions, {})

    def test_ac033_non_observed_attempts_and_separation_refused(self):
        for instrument in ("knowledge", "self_report", "satisfaction",
                           "attainment"):
            with self.subTest(instrument=instrument):
                self.assert_refused(
                    dict(PAYLOAD, instrument_type=instrument), status=422)
        for extra in ("attainment_pct", "score", "self_report",
                      "satisfaction"):
            with self.subTest(extra=extra):
                payload = dict(PAYLOAD)
                payload[extra] = "claimed"
                self.assert_refused(payload, status=422)
        # Reviewer is the assessor.
        self.assert_refused(
            dict(PAYLOAD, assessor_scores=[{
                "assessor_id": "ex-1", "indicator_ref": "ind-1",
                "score_ref": "sc-1"}]), status=403)
        # Reviewer is the cohort trainer (existing gate, pinned here).
        self.assert_refused(dict(PAYLOAD, cohort_trainer_id="ex-1"),
                            status=403)
        # Unapproved rubric.
        class Unapproved(CompetencySource):
            def load_rubric(self, tenant, rubric_id):
                rubric = super().load_rubric(tenant, rubric_id)
                rubric["status"] = "draft"
                return rubric
        self.assert_refused(dict(PAYLOAD), source=Unapproved(), status=422)
        # The complete observed-performance path remains accepted.
        events = []
        record = self.service(events=events).decide(
            EXPERT, dict(PAYLOAD), "valid-key")
        self.assertEqual(record["state"], "reviewed_met")
        self.assertEqual(record["instrument_type"], "observed_performance")
        self.assertEqual(len(events), 1)

    def test_ac143_missing_or_mismatched_agreement_plan_no_claim(self):
        for plan in (None, "", "plan-other"):
            with self.subTest(plan=plan):
                self.assert_refused(
                    dict(PAYLOAD, agreement_plan_ref=plan), status=422)
        payload = dict(PAYLOAD)
        del payload["agreement_plan_ref"]
        self.assert_refused(payload, status=422)

        class NoPlanRubric(CompetencySource):
            def load_rubric(self, tenant, rubric_id):
                rubric = super().load_rubric(tenant, rubric_id)
                rubric["agreement_plan_ref"] = None
                return rubric
        self.assert_refused(dict(PAYLOAD), source=NoPlanRubric(), status=422)


class AppealCorrectionEvidenceTests(unittest.TestCase):
    def service(self, source=None, events=None, commits=None):
        return AppealService(
            source or AppealSource(), permit=lambda p, s: True,
            record_event=(events.append if events is not None
                          else lambda event: None),
            commit_accept=(lambda record, event: commits.append(
                (record, event))) if commits is not None else None)

    def test_ac035_submitted_appeal_trackable_over_http(self):
        principals = {"te": TE, "other": dict(
            TE, user_id="te-2", trainee_in_program_id="tip-2")}
        events, commits = [], []
        app = create_appeals_profile(
            source=AppealSource(),
            resolve_principal=lambda environ: principals.get(
                environ.get("HTTP_X_USER", "")),
            permit=lambda p, s: True, record_event=events.append,
            check_unsafe=lambda environ, p:
                environ.get("HTTP_X_CSRF") == "ok",
            commit_accept=lambda record, event: commits.append((record, event)))
        server = make_server(
            "127.0.0.1", 0, app,
            handler_class=type("Q", (WSGIRequestHandler,),
                               {"log_message": lambda *args: None}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def call(method, path, user, body=None, headers=None):
            request = urllib.request.Request(
                base + path, method=method,
                data=json.dumps(body).encode() if body else None,
                headers={"X-User": user, "Content-Type": "application/json",
                         **(headers or {})})
            try:
                with urllib.request.urlopen(request) as response:
                    return response.status, json.loads(response.read() or b"{}")
            except urllib.error.HTTPError as error:
                with error:
                    return error.code, json.loads(error.read() or b"{}")

        try:
            status, appeal = call(
                "POST", "/api/v1/me/appeals", "te",
                {"evidence_item_ref": "ev-1", "reason_code": "wrong_score",
                 "note": "synthetic score looks wrong"},
                {"Idempotency-Key": "ac035", "X-CSRF": "ok"})
            self.assertEqual(status, 201, appeal)
            self.assertEqual(appeal["state"], "submitted")
            self.assertEqual(appeal["history"],
                             [{"state": "submitted", "handler_role": None}])
            status, listing = call("GET", "/api/v1/me/appeals", "te")
            self.assertEqual(status, 200)
            self.assertEqual([item["id"] for item in listing["items"]],
                             [appeal["id"]])
            self.assertEqual(listing["items"][0]["state"], "submitted")
            status, detail = call(
                "GET", f"/api/v1/appeals/{appeal['id']}", "te")
            self.assertEqual(status, 200)
            self.assertEqual(detail["reason_code"], "wrong_score")
            status, other_listing = call("GET", "/api/v1/me/appeals", "other")
            self.assertEqual(status, 200)
            self.assertEqual(other_listing["items"], [])
            status, _body = call(
                "GET", f"/api/v1/appeals/{appeal['id']}", "other")
            self.assertEqual(status, 404)
        finally:
            server.shutdown()
            server.server_close()

    def test_ac243_correction_separation_tm_quarantine_expert(self):
        events, commits = [], []
        service = self.service(events=events, commits=commits)
        # M&E requests; the same M&E and a TM summary role cannot approve.
        created = service.request_correction(
            ME, {"record_ref": "rec-1", "field": "score", "new_value": 42,
                 "reason": "synthetic typo"}, idempotency_key="ac243-me")
        with self.assertRaises(AppealError) as caught:
            service.approve_correction(
                ME, created["id"], {"reason": "self"}, if_match=1)
        self.assertEqual(caught.exception.status, 403)
        tm = {"user_id": "tm-1", "tenant_id": "tenant-a",
              "role": "TrainingManager", "step_up": True}
        with self.assertRaises(AppealError) as caught:
            service.approve_correction(
                tm, created["id"], {"reason": "summary"}, if_match=1)
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(commits, [])
        independent = dict(ME, user_id="me-9")
        approved = service.approve_correction(
            independent, created["id"], {"reason": "evidence checked"},
            if_match=1)
        self.assertEqual(approved["state"], "approved")
        self.assertTrue(approved["original_preserved"])
        self.assertEqual(approved["request_reason"], "synthetic typo")
        self.assertTrue(approved["decision_reason_ref"])
        self.assertEqual(commits[0][1]["propagation"],
                         ["new_observation_version", "corrected", "stale",
                          "recompute", "needs_re_review"])

        # Quarantined/non-committed records cannot enter correction.
        class QuarantineSource(AppealSource):
            def load_record(self, tenant, ref):
                record = super().load_record(tenant, ref)
                record["state"] = "quarantined"
                return record
        with self.assertRaises(AppealError) as caught:
            self.service(QuarantineSource(), commits=[]).request_correction(
                TR, {"record_ref": "rec-q", "field": "score",
                     "new_value": 1, "reason": "attempt"},
                idempotency_key="ac243-q")
        self.assertEqual(caught.exception.status, 404)

        # Competency impact: M&E is refused, Expert approves.
        class CompetencySource(AppealSource):
            def load_record(self, tenant, ref):
                record = super().load_record(tenant, ref)
                record["competency_impact"] = True
                return record
        commits2 = []
        service2 = self.service(CompetencySource(), commits=commits2)
        created2 = service2.request_correction(
            TR, {"record_ref": "rec-1", "field": "score", "new_value": 43,
                 "reason": "competency evidence"}, idempotency_key="ac243-c")
        with self.assertRaises(AppealError) as caught:
            service2.approve_correction(
                ME, created2["id"], {"reason": "me attempt"}, if_match=1)
        self.assertEqual(caught.exception.status, 409)
        expert = {"user_id": "ex-1", "tenant_id": "tenant-a",
                  "role": "ExpertApprover", "step_up": True}
        approved2 = service2.approve_correction(
            expert, created2["id"], {"reason": "expert checked"}, if_match=1)
        self.assertEqual(approved2["approver_role"], "ExpertApprover")
        self.assertEqual(len(commits2), 1)

    def test_ac244_original_maker_blocked_independent_outcome_visible(self):
        # Separation, status history and the Batch 1 AC-036 explicit
        # in-app trainee notification, now in the same tree.
        events, commits = [], []
        service = self.service(events=events, commits=commits)
        appeal = service.submit_appeal(
            TE, {"evidence_item_ref": "ev-1", "reason_code": "wrong"},
            idempotency_key="ac244")
        with self.assertRaises(AppealError) as caught:
            service.decide_appeal(
                ME1, appeal["id"], {"decision": "rejected",
                                    "reason": "own decision"}, if_match=1)
        self.assertEqual(caught.exception.status, 403)
        decided = service.decide_appeal(
            ME, appeal["id"], {"decision": "rejected",
                               "reason": "evidence stands"}, if_match=1)
        self.assertEqual(decided["state"], "rejected")
        own = service.get_appeal(TE, appeal["id"])
        self.assertEqual(own["state"], "rejected")
        self.assertNotIn("decision_reason", own)
        self.assertEqual(own["notification"], {
            "channel": "in_app", "state": "available",
            "outcome": "rejected", "handler_role": "MEOfficer",
            "reason": "evidence stands"})
        self.assertEqual(own["handler_role"], "MEOfficer")
        self.assertEqual(own["history"][-1],
                         {"state": "rejected", "handler_role": "MEOfficer"})
        for forbidden in ("me-1", "me-2", "as-1", "handler_id",
                          "original_decision_maker_id", "assessor_id"):
            self.assertNotIn(forbidden, json.dumps(own))

    def test_ac245_prior_decision_retained_when_re_review_required(self):
        fixture = appeals_fixture.PropagationIntegrationTests()
        # Reuse the propagation fixture but retain a prior decision record
        # on the dependent to prove it survives relink/re-review.
        from qisha.modules.m10.appeals import AppealService
        from qisha.modules.m10.propagation import correction_propagation
        observations = [{"id": "rec-1", "obs_version": 1, "value": 90,
                         "member": "p1", "occasion": "post",
                         "tenant_id": "tenant-a", "program_id": "program-1"}]
        run = fixture._run(90)
        runs = [run]
        prior = {"decision_id": "decision-1", "state": "accepted",
                 "reviewer_role": "MEOfficer", "reason_ref": "reason-1",
                 "run_id": run.id}
        dependent = {"id": "rec-decision", "run_id": run.id,
                     "state": "accepted", "prior_decision": copy.deepcopy(prior),
                     "decision_history": [copy.deepcopy(prior)]}
        events = []
        service = AppealService(
            AppealSource(), permit=lambda p, s: True,
            record_event=events.append,
            commit_accept=correction_propagation(
                observations=observations, runs=runs,
                dependents=[dependent], record_event=events.append))
        created = service.request_correction(
            TR, {"record_ref": "rec-1", "field": "score", "new_value": 95,
                 "reason": "wrong score"}, idempotency_key="ac245")
        approved = service.approve_correction(
            ME, created["id"], {"reason": "verified"}, if_match=1)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(dependent["state"], "needs_re_review")
        self.assertNotEqual(dependent["run_id"], run.id)
        self.assertEqual(dependent["prior_decision"], prior)
        self.assertEqual(dependent["decision_history"], [prior])
        self.assertEqual(run.state, "superseded")
        self.assertIn(run, runs)
        self.assertEqual(observations[0]["value"], 90)
        self.assertEqual(observations[1]["supersedes_id"], "rec-1")
        propagation_events = [event for event in events
                              if event.get("action") == "correction.propagation"]
        self.assertEqual(len(propagation_events), 1)
        actions = [event.get("action") or event.get("event_type")
                   for event in propagation_events[0]["events"]]
        self.assertIn("record.corrected", actions)
        self.assertIn("correction.approved", actions)


if __name__ == "__main__":
    unittest.main()
