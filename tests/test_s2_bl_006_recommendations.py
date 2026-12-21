"""S2-BL-006: rule catalog, deterministic draft, evidence."""
import json
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m01.contracts import Role
from qisha.modules.m02.policy import (
    Action, Decision, FeatureFlags, Principal, Resource, R16_FEEDBACK_PURPOSE,
    authorize,
)
from qisha.modules.m02.ports import StaffAssignmentView
from qisha.modules.m08.recommendations import (
    DISCLOSURE_PROTECTIONS, RecommendationDisclosureProof,
    recommendation_release_digest, InMemoryRecommendationStore, RecommendationError,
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
       "claim_type": "descriptive", "measurement_status": "OK",
       "evidence_conflict": False, "instrument_equivalent": True}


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


def synthetic_release_proof(principal, operation, scope, candidate):
    audience = {key: principal[key] for key in ("tenant_id", "user_id", "role")}
    return RecommendationDisclosureProof(
        recommendation_release_digest(audience, operation, scope, candidate),
        "a" * 64, DISCLOSURE_PROTECTIONS, current=True, withheld=False,
    )


def make_service(audit=None, feedback_command=None):
    store = InMemoryRecommendationStore()
    events = audit if audit is not None else []
    service = RecommendationService(
        store, permit=permit, record_event=events.append,
        run_loader=lambda principal, run_id: RUNS.get(run_id),
        feedback_command=feedback_command, prove_release=synthetic_release_proof)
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

    def test_feedback_command_is_closed_without_durable_binding(self):
        service, store, events = make_service()
        approved_rule(service)
        draft = service.generate(ME, {"run_id": "run1"},
                                 idempotency_key="g1")["drafts"][0]
        self.assertEqual(draft["feedback_evidence"], "no_feedback_evidence")
        for body in ({"mode": "theme_aggregate", "theme_codes": ["assessment"],
                      "taxonomy_version_id": "10010000-0000-4000-8000-000000000001"},
                     {"mode": "no_feedback_evidence"}):
            with self.assertRaises(RecommendationError) as ctx:
                service.link_feedback(ME, draft["id"], body, if_match='"1"',
                                      idempotency_key="link")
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
            for token in ("me", "ex", "tr"):
                with self.subTest(token=token):
                    self.assertEqual(
                        call("/api/v1/recommendations?assigned_to=me", token),
                        (200, {"items": []}),
                    )
            self.assertEqual(
                call("/api/v1/recommendations?assigned_to=me&cohort_id=other", "ex"),
                (200, {"items": []}),
            )
            for query in ("assigned_to=ex1", "assigned_to=me&assigned_to=me"):
                with self.subTest(query=query):
                    self.assertEqual(call(f"/api/v1/recommendations?{query}", "ex")[0], 422)
            recommendation_id = out["drafts"][0]["id"]
            for path, method in (
                (f"/api/v1/recommendations/{recommendation_id}/reviewer-assignment", "POST"),
                (f"/api/v1/recommendations/{recommendation_id}/reviews", "POST"),
                (f"/api/v1/recommendations/{recommendation_id}/escalations", "POST"),
                ("/api/v1/escalations", "GET"),
                ("/api/v1/escalations/example/assign", "POST"),
            ):
                with self.subTest(path=path):
                    self.assertEqual(call(path, "ex", method=method)[0], 404)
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


class FeedbackAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, tzinfo=timezone.utc)
        self.actor = Principal("t1", "actor", Role.ME_OFFICER, "session", 1)
        self.resource = Resource("t1", "R16", "rec", "p1", "c1", None, "draft", "L2")
        self.assignment = StaffAssignmentView(
            "t1", "actor", "p1", "c1", "me",
            self.now - timedelta(days=1), self.now + timedelta(days=1), None,
        )

    def decide(self, *, assignments=None, **overrides):
        rows = [self.assignment] if assignments is None else assignments

        class AssignmentReader:
            def assignments(self, **scope):
                return rows

        return authorize(**{
            "principal": self.actor, "resource": self.resource,
            "action": Action.CREATE, "purpose": R16_FEEDBACK_PURPOSE,
            "as_of": self.now, "features": FeatureFlags(False, False, False),
            "assignments": AssignmentReader(), "assignment_duty": "me",
            "grant": None, "resolve_audit_reference": None, "fresh_step_up": False,
            "authority_current": lambda *a: True, "artifact_parties": None,
            "eligible_reviewers": None, "record_event": lambda event: True,
            **overrides,
        })

    def test_only_api_c04_has_scoped_create_and_read_is_preserved(self):
        permit = self.decide()
        self.assertIs(permit.decision, Decision.PERMIT)
        self.assertTrue(permit.obligations.suppress_required)
        self.assertEqual(permit.obligations.suppression_floor, 5)
        self.assertTrue(permit.obligations.complementary_suppression)
        self.assertIs(self.decide(action=Action.READ, purpose="API-C-03").decision, Decision.PERMIT)
        cases = (
            {"purpose": "other_write"}, {"action": Action.UPDATE},
            {"action": Action.DELETE}, {"action": Action.APPROVE},
            {"principal": replace(self.actor, active_role=Role.TRAINER)},
            {"resource": replace(self.resource, state="pending_review")},
            {"resource": replace(self.resource, resource_id=None)},
            {"features": FeatureFlags(True, False, False)},
        )
        for case in cases:
            with self.subTest(case=case):
                self.assertIsNot(self.decide(**case).decision, Decision.PERMIT)

    def test_no_cross_scope_expired_revoked_or_unbound_authority(self):
        for mismatch in (
                {"tenant_id": "t2"}, {"program_id": "p2"}, {"cohort_id": "c2"},
                {"cohort_id": None}, {"group_id": "g1"}, {"duty": "trainer"},
                {"valid_from": self.now + timedelta(seconds=1)},
                {"valid_until": self.now}, {"revoked_at": self.now}):
            with self.subTest(mismatch=mismatch):
                assignment = replace(self.assignment, **mismatch)
                self.assertIsNot(self.decide(assignments=[assignment]).decision, Decision.PERMIT)
        self.assertIs(self.decide(
            resource=replace(self.resource, tenant_id="t2")).decision, Decision.NOT_FOUND)
        self.assertIs(self.decide(authority_current=lambda *a: False).decision, Decision.DENY)


class FeedbackHttpTests(unittest.TestCase):
    def test_c04_routes_headers_and_preserves_draft_hash(self):
        from io import BytesIO

        calls = []
        digest = "a" * 64

        class BoundCommand:
            def link_feedback(self, principal, recommendation_id, body, *, if_match, idempotency_key):
                calls.append((principal, recommendation_id, body, if_match, idempotency_key))
                return {"id": recommendation_id, "version": 2, "draft_sha256": digest,
                        "state": "draft", "evidence": {"feedback_evidence": "no_feedback_evidence"}}

        service, _, _ = make_service(feedback_command=BoundCommand())
        app = create_recommendation_app(
            service, resolve_principal=lambda headers: ME,
            check_unsafe=lambda headers: headers.get("x-csrf-token") == "token",
        )
        body = {"mode": "no_feedback_evidence"}

        def request(*, csrf="token", path="/api/v1/recommendations/rec/feedback-evidence"):
            raw = json.dumps(body).encode()
            metadata = []
            result = app({
                "REQUEST_METHOD": "POST", "PATH_INFO": path,
                "HTTP_IF_MATCH": '"1"', "HTTP_IDEMPOTENCY_KEY": "link-1",
                "HTTP_X_CSRF_TOKEN": csrf, "CONTENT_LENGTH": str(len(raw)),
                "wsgi.input": BytesIO(raw),
            }, lambda status, headers: metadata.extend((status, dict(headers))))
            return metadata, json.loads(b"".join(result))

        status, response = request()
        self.assertEqual(status[0], "200 OK")
        self.assertEqual(status[1]["etag"], '"2"')
        self.assertEqual(response["draft_sha256"], digest)
        self.assertEqual(calls, [(ME, "rec", body, '"1"', "link-1")])
        self.assertEqual(request(csrf="bad")[0][0], "403 Error")
        self.assertEqual(request(path="/api/v1/recommendations/rec/other/feedback-evidence")[0][0],
                         "404 Error")
        self.assertEqual(len(calls), 1)
