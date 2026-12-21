"""S2-BL-006: rule catalog, deterministic draft, evidence."""
import json
import threading
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m08.recommendations import (
    InMemoryRecommendationStore, RecommendationError,
    RecommendationService,
)
from qisha.modules.m08.http import create_recommendation_app

ME = {"tenant_id": "t1", "user_id": "me1", "role": "MEOfficer"}
EX = {"tenant_id": "t1", "user_id": "ex1", "role": "ExpertApprover",
      "step_up": True}
TRAINER = {"tenant_id": "t1", "user_id": "tr1", "role": "Trainer",
           "cohort_ids": ["c1"]}

RULE = {"rule_code": "R1", "metric": "improvement_pp",
        "operator": "lt", "threshold": "10",
        "coverage_threshold": "50", "output_type": "training_action",
        "template_en": "Consider additional practice sessions.",
        "template_ar": "يُنصح بجلسات تدريب إضافية.",
        "exceptions": [], "required_evidence": ["denominator",
                                                 "coverage_pct"]}
RUN = {"run_id": "run1", "tenant_id": "t1", "program_id": "p1",
       "cohort_id": "c1", "manifest_sha256": "a" * 64,
       "temporal_status": "current",
       "privacy_level": "L2", "metrics": {"improvement_pp": "5"},
       "denominator": 20, "coverage_pct": "80",
       "instrument_version": "inst-v1", "period": "2030-Q1",
       "limitations": "Synthetic L2 only.",
       "claim_type": "descriptive"}


def permit(principal, resource, action, scope):
    if principal["tenant_id"] != scope["tenant_id"]:
        return False
    if scope.get("step_up_required") and not principal.get("step_up"):
        return False
    if scope.get("program_id") in principal.get("denied_programs", ()):
        return False
    roles = {"R09": {"C": {"MEOfficer"}, "A": {"ExpertApprover"}},
             "R16": {"R": {"TrainingManager", "Trainer", "MEOfficer",
                           "ExpertApprover"}}}
    return principal["role"] in roles.get(resource, {}).get(action, set())


RUNS = {"run1": RUN}


def make_service(audit=None):
    store = InMemoryRecommendationStore()
    events = audit if audit is not None else []
    service = RecommendationService(
        store, permit=permit, record_event=events.append,
        run_loader=lambda principal, run_id: RUNS.get(run_id))
    return service, store, events


def approved_rule(service):
    rule = service.create_rule(ME, dict(RULE), idempotency_key="r1")
    return service.approve_rule(EX, rule["id"], reason="reviewed",
                                if_match='"1"')


class RecommendationTests(unittest.TestCase):
    def test_unapproved_rule_never_executes_and_sod(self):
        service, _, _ = make_service()
        rule = service.create_rule(ME, dict(RULE), idempotency_key="r1")
        out = service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
        self.assertEqual(out["drafts"], [])
        with self.assertRaises(RecommendationError) as ctx:
            service.approve_rule(ME, rule["id"], reason="self",
                                 if_match='"1"')
        self.assertIn(ctx.exception.status, (403, 422))
        approved = service.approve_rule(EX, rule["id"],
                                        reason="reviewed",
                                        if_match='"1"')
        self.assertEqual(approved["state"], "approved")
        self.assertTrue(approved["content_sha256"])

    def test_deterministic_draft_with_complete_evidence(self):
        service, _, events = make_service()
        approved_rule(service)
        first = service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
        second = service.generate(ME, {"run_id": "run1"}, idempotency_key="g2")
        self.assertEqual(len(first["drafts"]), 1)
        self.assertEqual(first["drafts"][0]["draft_sha256"],
                         second["drafts"][0]["draft_sha256"])
        self.assertEqual(first["drafts"][0]["id"],
                         second["drafts"][0]["id"])
        draft = service.get(ME, first["drafts"][0]["id"])
        for field in ("evidence", "denominator", "coverage_pct",
                      "instrument_version", "rule_version", "period",
                      "limitations", "claim_type"):
            self.assertIn(field, draft)
        self.assertIn("rec.generated", [e["action"] for e in events])

    def test_abstain_on_insufficient_coverage_and_stale_run(self):
        service, _, _ = make_service()
        approved_rule(service)
        RUNS["run1"] = {**RUN, "coverage_pct": "10"}
        try:
            out = service.generate(ME, {"run_id": "run1"},
                                   idempotency_key="g1")
        finally:
            RUNS["run1"] = RUN
        self.assertEqual(out["drafts"], [])
        self.assertEqual(out["abstentions"][0]["reason_code"],
                         "insufficient_coverage")
        RUNS["run1"] = {**RUN, "temporal_status": "stale"}
        try:
            with self.assertRaises(RecommendationError) as ctx:
                service.generate(ME, {"run_id": "run1"},
                                 idempotency_key="g2")
        finally:
            RUNS["run1"] = RUN
        self.assertEqual(ctx.exception.status, 409)

    def test_demographic_and_causal_rule_refused(self):
        service, _, _ = make_service()
        for bad in ({**RULE, "metric": "gender"},
                    {**RULE, "threshold": "1e1000"},
                    {**RULE, "template_en": "This caused improvement."},
                    {**RULE, "template_en": "Trainees are certified."}):
            with self.assertRaises(RecommendationError) as ctx:
                service.create_rule(ME, bad,
                                    idempotency_key=f"b{hash(str(bad))}")
            self.assertEqual(ctx.exception.status, 422)

    def test_feedback_command_is_closed_under_read_authority(self):
        service, store, events = make_service()
        approved_rule(service)
        draft = service.generate(ME, {"run_id": "run1"},
                                 idempotency_key="g1")["drafts"][0]
        self.assertEqual(draft["feedback_evidence"], "no_feedback_evidence")
        for body in ({"kind": "theme_aggregate", "theme_code": "assessment",
                      "taxonomy_version": "tax-v1"},
                     {"kind": "no_feedback_evidence"}):
            with self.assertRaises(RecommendationError) as ctx:
                service.link_feedback(ME, draft["id"], body, if_match='"1"')
            self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(store.recommendations[draft["id"]].version, 1)
        self.assertNotIn("rec.evidence_linked", [e["action"] for e in events])

    def test_audit_failure_rolls_back_with_503(self):
        def boom(event):
            if event["action"] == "rec.generated":
                raise RuntimeError("audit down")
        service, store, _ = make_service()
        approved_rule(service)
        service._record = boom
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(store.recommendations, {})
        self.assertNotIn(("t1", "me1", "generate", "g1"), store.idempotency)

    def test_real_http_journey(self):
        service, _, _ = make_service()
        principals = {"me": ME, "ex": EX, "tr": TRAINER}
        app = create_recommendation_app(
            service,
            resolve_principal=lambda h: principals.get(
                h.get("x-test-principal")),
            check_unsafe=lambda h: h.get("x-csrf-token") == "csrf")
        server = make_server("127.0.0.1", 0, app,
                             handler_class=type("Q", (WSGIRequestHandler,),
                                                {"log_message":
                                                 lambda *a: None}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            def call(path, token, method="GET", body=None, extra=None):
                req = urllib.request.Request(
                    base + path, method=method,
                    data=json.dumps(body).encode() if body else None,
                    headers={"x-test-principal": token,
                             "content-type": "application/json",
                             "x-csrf-token": "csrf", **(extra or {})})
                try:
                    with urllib.request.urlopen(req) as resp:
                        return resp.status, json.loads(resp.read())
                except urllib.error.HTTPError as e:
                    with e:
                        return e.code, json.loads(e.read())
            status, rule = call(
                "/api/v1/definitions/recommendation-rules", "me",
                method="POST", body=RULE,
                extra={"idempotency-key": "r1"})
            self.assertEqual(status, 201)
            status, _ = call(
                f"/api/v1/definitions/recommendation-rules/"
                f"{rule['id']}/approve", "ex", method="POST",
                body={"reason": "reviewed"}, extra={"if-match": '"1"'})
            self.assertEqual(status, 200)
            status, out = call("/api/v1/recommendation-generations",
                               "me", method="POST", body={"run_id": "run1"},
                               extra={"idempotency-key": "g1"})
            self.assertEqual(status, 202)
            self.assertEqual(len(out["drafts"]), 1)
            status, listing = call("/api/v1/recommendations", "tr")
            self.assertEqual(status, 200)
            self.assertEqual(len(listing["items"]), 1)
            self.assertEqual(call("/api/v1/recommendations?assigned_to=me", "tr")[0], 422)
            self.assertEqual(call("/api/v1/recommendations?cohort_id=c1&cohort_id=c2", "tr")[0], 422)
        finally:
            server.shutdown()
            server.server_close()


class RegressionTests(unittest.TestCase):
    def test_abstain_output_and_idempotency_conflict(self):
        service, _, _ = make_service()
        rule = service.create_rule(
            ME, {**RULE, "rule_code": "R2", "output_type": "abstain"},
            idempotency_key="r2")
        service.approve_rule(EX, rule["id"], reason="ok",
                             if_match='"1"')
        out = service.generate(ME, {"run_id": "run1"},
                               idempotency_key="g1")
        self.assertEqual(out["drafts"], [])
        self.assertEqual(out["abstentions"][0]["reason_code"],
                         "rule_abstain")
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(ME, {"run_id": "other"},
                             idempotency_key="g1")
        self.assertEqual(ctx.exception.status, 409)

    def test_caller_fabricated_run_refused(self):
        service, _, _ = make_service()
        approved_rule(service)
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(ME, dict(RUN), idempotency_key="g1")
        self.assertEqual(ctx.exception.status, 422)

    def test_wording_bypass_and_trainer_scope(self):
        service, _, _ = make_service()
        with self.assertRaises(RecommendationError):
            service.create_rule(
                ME, {**RULE, "template_en":
                     "For female trainees; training is the cause."},
                idempotency_key="bad")
        approved_rule(service)
        service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
        outsider = {**TRAINER, "cohort_ids": ["c2"]}
        self.assertEqual(service.list_recommendations(outsider), [])
        self.assertEqual(
            len(service.list_recommendations(TRAINER)), 1)


class FinalRegressionTests(unittest.TestCase):
    def test_exception_and_unevaluable_rule_refused(self):
        service, _, _ = make_service()
        with self.assertRaises(RecommendationError):
            service.create_rule(
                ME, {**RULE, "exceptions": ["cohort c1 excluded"]},
                idempotency_key="x1")
        with self.assertRaises(RecommendationError):
            service.create_rule(
                ME, {**RULE,
                     "required_evidence": ["nonexistent_xyz"]},
                idempotency_key="x2")
        rule = service.create_rule(
            ME, {**RULE, "rule_code": "R3",
                 "exceptions": ["exclude_cohort:c1"]},
            idempotency_key="x3")
        service.approve_rule(EX, rule["id"], reason="ok",
                             if_match='"1"')
        out = service.generate(ME, {"run_id": "run1"},
                               idempotency_key="g1")
        self.assertEqual(out["drafts"], [])
        self.assertEqual(out["abstentions"][0]["reason_code"],
                         "exception_applies")


class SecurityRegressionTests(unittest.TestCase):
    def test_trainer_cannot_generate_and_wording_stems(self):
        service, _, _ = make_service()
        approved_rule(service)
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(TRAINER, {"run_id": "run1"},
                             idempotency_key="g1")
        self.assertEqual(ctx.exception.status, 403)
        for text in ("Causation is established.",
                     "Certification is assured."):
            with self.assertRaises(RecommendationError):
                service.create_rule(
                    ME, {**RULE, "template_en": text},
                    idempotency_key=text[:4])

    def test_snapshot_and_replay_immutable(self):
        service, _, _ = make_service()
        body = {**RULE, "exceptions": []}
        rule = service.create_rule(ME, body, idempotency_key="r9")
        service.approve_rule(EX, rule["id"], reason="ok",
                             if_match='"1"')
        body["exceptions"].append("exclude_cohort:c1")
        out = service.generate(ME, {"run_id": "run1"},
                               idempotency_key="g1")
        self.assertEqual(len(out["drafts"]), 1)
        out["drafts"].clear()
        replay = service.generate(ME, {"run_id": "run1"},
                                  idempotency_key="g1")
        self.assertEqual(len(replay["drafts"]), 1)

    def test_scope_checked_before_replay_and_projection(self):
        service, _, _ = make_service()
        approved_rule(service)
        draft = service.generate(ME, {"run_id": "run1"},
                                 idempotency_key="g1")["drafts"][0]
        revoked = {**ME, "denied_programs": ["p1"]}
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(revoked, {"run_id": "run1"}, idempotency_key="g1")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(service.list_recommendations(revoked), [])
        with self.assertRaises(RecommendationError) as ctx:
            service.get(revoked, draft["id"])
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(draft["evidence"]["manifest_sha256"], RUN["manifest_sha256"])
        RUNS["run1"] = {**RUN, "tenant_id": "t2"}
        try:
            with self.assertRaises(RecommendationError) as ctx:
                service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
            self.assertEqual(ctx.exception.status, 404)
        finally:
            RUNS["run1"] = RUN

    def test_latest_approved_snapshot_only_and_fixed_create_receipt(self):
        service, store, _ = make_service()
        first = service.create_rule(ME, RULE, idempotency_key="r1")
        service.approve_rule(EX, first["id"], reason="ok", if_match='"1"')
        self.assertEqual(service.create_rule(ME, RULE, idempotency_key="r1"), first)
        updated = service.create_rule(ME, {**RULE, "threshold": "8"}, idempotency_key="r2")
        with self.assertRaises(RecommendationError) as ctx:
            service.approve_rule({**EX, "step_up": False}, updated["id"],
                                 reason="ok", if_match='"2"')
        self.assertEqual(ctx.exception.status, 403)
        service.approve_rule(EX, updated["id"], reason="ok", if_match='"2"')
        result = service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
        self.assertEqual([d["rule_version"] for d in result["drafts"]], [2])
        store.rules[updated["id"]].content["threshold"] = "9"
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(ME, {"run_id": "run1"}, idempotency_key="g2")
        self.assertEqual(ctx.exception.code, "rule_snapshot_invalid")

    def test_concurrent_replay_audits_once(self):
        service, store, events = make_service()
        approved_rule(service)
        barrier = threading.Barrier(2)
        def generate():
            barrier.wait(timeout=5)
            return service.generate(ME, {"run_id": "run1"}, idempotency_key="g1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(generate) for _ in range(2)]
            results = [request.result(timeout=5) for request in requests]
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(store.recommendations), 1)
        self.assertEqual([e["action"] for e in events].count("rec.generated"), 1)
