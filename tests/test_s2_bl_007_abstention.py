"""Card 27 abstention, protected projection and wording reference tests."""
import io
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from qisha.modules.m08.http import create_recommendation_app
from qisha.modules.m08.recommendations import (
    InMemoryRecommendationStore, RecommendationError, RecommendationService, _sha,
)
from tests.test_s2_bl_006_recommendations import (
    EX, ME, RULE, RUN, TRAINER, permit, synthetic_release_proof,
)


class AbstentionTests(unittest.TestCase):
    def service(self, *, evidence=None, rule=None, proof=synthetic_release_proof, audit=None):
        source = RUN | (evidence or {})
        store = InMemoryRecommendationStore()
        events = []
        service = RecommendationService(
            store, permit=permit, record_event=audit or events.append,
            run_loader=lambda principal, run_id: source, prove_release=proof,
        )
        if rule is not False:
            self.approve(service, RULE | (rule or {}))
        return service, store, events, source

    @staticmethod
    def approve(service, rule):
        drafted = service.create_rule(ME, rule, idempotency_key=rule["rule_code"])
        return service.approve_rule(EX, drafted["id"], reason="reviewed", if_match='"1"')

    def generate(self, service, key="generate", principal=ME):
        return service.generate(principal, {"run_id": RUN["run_id"]}, idempotency_key=key)

    def test_controlled_reasons_and_minimal_evidence(self):
        cases = (
            ("insufficient_coverage", {"coverage_pct": "10"}, {}),
            ("no_approved_target", {"measurement_status": "NO_APPROVED_TARGET"},
             {"metric": "attainment_pct"}),
            ("conflicting_evidence", {"evidence_conflict": True}, {}),
            ("non_equivalent_instrument", {"instrument_equivalent": False}, {}),
            ("evidence_unavailable", {"metrics": {}}, {}),
            ("evidence_incomplete", {"denominator": None}, {}),
            ("evidence_incomplete", {"metrics": {"improvement_pp": "invalid"}}, {}),
            ("no_match", {"metrics": {"improvement_pp": "75"}}, {}),
            ("rule_abstain", {}, {"output_type": "abstain"}),
            ("evidence_requested", {}, {"output_type": "evidence_request"}),
            ("exception_applies", {}, {"exceptions": ["exclude_cohort:c1"]}),
        )
        for reason, evidence, rule in cases:
            with self.subTest(reason=reason, evidence=evidence):
                service, store, events, _ = self.service(evidence=evidence, rule=rule)
                outcome = self.generate(service)
                self.assertEqual(outcome["drafts"], [])
                item, = outcome["abstentions"]
                self.assertEqual(item["reason_code"], reason)
                self.assertEqual(item["state"], "abstained")
                visible = service.get(ME, item["id"])
                self.assertEqual(set(visible), {
                    "id", "state", "version", "draft_sha256", "reason_code", "claim_type",
                })
                self.assertEqual(visible["claim_type"], "descriptive")
                record = store.recommendations[item["id"]]
                self.assertEqual(set(record.evidence), {
                    "run_id", "manifest_sha256", "rule_version_id", "rule_version",
                    "rule_content_sha256", "claim_type",
                })
                (status,) = store.status_events
                self.assertEqual((status.recommendation_id, status.to_state, status.reason_code),
                                 (item["id"], "abstained", reason))
                self.assertEqual(events[-1]["action"], "rec.abstained")

    def test_empty_rule_set_has_coded_receipt_without_fictional_rule(self):
        service, store, events, _ = self.service(rule=False)
        self.assertEqual(self.generate(service), {
            "drafts": [], "abstentions": [{"reason_code": "no_match"}],
        })
        self.assertEqual(store.recommendations, {})
        self.assertEqual(store.status_events, ())
        self.assertEqual(events[-1]["action"], "rec.abstained")

    def test_target_independence_and_raw_only_restrictions(self):
        cases = (
            ("NO_APPROVED_TARGET", "improvement_pp", None),
            ("RAW_UNITS_ONLY", "improvement_raw", None),
            ("RAW_UNITS_ONLY", "improvement_pp", "evidence_unavailable"),
            ("RAW_UNITS_ONLY", "attainment_pct", "evidence_unavailable"),
            ("OK", "improvement_raw", "evidence_unavailable"),
        )
        for state, metric, reason in cases:
            with self.subTest(state=state, metric=metric):
                service, _, _, _ = self.service(
                    evidence={"measurement_status": state, "metrics": {metric: "5"}},
                    rule={"metric": metric},
                )
                out = self.generate(service)
                if reason is None:
                    draft, = out["drafts"]
                    self.assertEqual(draft["claim_type"], "descriptive")
                else:
                    self.assertEqual(out["drafts"], [])
                    self.assertEqual(out["abstentions"][0]["reason_code"], reason)

    def test_untrusted_flags_and_malformed_authoritative_source_fail_closed(self):
        for evidence in ({"evidence_conflict": "false"}, {"instrument_equivalent": 1},
                         {"instrument_equivalent": None}, {"measurement_status": "unknown"},
                         {"measurement_status": []}):
            with self.subTest(evidence=evidence):
                service, store, _, _ = self.service(evidence=evidence)
                with self.assertRaisesRegex(RecommendationError, "evidence_incomplete"):
                    self.generate(service)
                self.assertEqual(store.recommendations, {})
        service, store, _, source = self.service()
        with self.assertRaisesRegex(RecommendationError, "invalid_request"):
            service.generate(ME, {"run_id": RUN["run_id"], "evidence_conflict": False},
                             idempotency_key="generate")
        del source["instrument_equivalent"]
        with self.assertRaisesRegex(RecommendationError, "evidence_incomplete"):
            self.generate(service)
        self.assertEqual(store.recommendations, {})

    def test_unauthorized_or_noncurrent_sources_cannot_generate(self):
        service, store, _, source = self.service()
        with self.assertRaisesRegex(RecommendationError, "forbidden"):
            self.generate(service, principal=TRAINER)
        with self.assertRaisesRegex(RecommendationError, "forbidden"):
            self.generate(service, principal=ME | {"denied_programs": [source["program_id"]]})
        for state in ("stale", "superseded"):
            source["temporal_status"] = state
            with self.assertRaisesRegex(RecommendationError, "run_not_current"):
                self.generate(service)
        source.update(temporal_status="current", run_id="different-run")
        with self.assertRaisesRegex(RecommendationError, "not_found"):
            self.generate(service)
        self.assertEqual(store.recommendations, {})

    def test_unproved_responses_are_identical_across_reasons_and_drafts(self):
        cases = (
            {"coverage_pct": "10", "denominator": 3},
            {"instrument_equivalent": False, "denominator": 4},
            {"metrics": {"improvement_pp": "30"}},
            {"metrics": {"improvement_pp": "5"}},
        )
        responses = []
        for evidence in cases:
            service, store, _, _ = self.service(evidence=evidence, proof=None)
            app = create_recommendation_app(
                service, resolve_principal=lambda _: ME, check_unsafe=lambda _: True,
            )

            def request(path, body=None, key="request"):
                payload = json.dumps(body).encode() if body is not None else b""
                headers = []
                result = app({
                    "REQUEST_METHOD": "POST" if body is not None else "GET",
                    "PATH_INFO": path, "CONTENT_LENGTH": str(len(payload)),
                    "wsgi.input": io.BytesIO(payload), "HTTP_IDEMPOTENCY_KEY": key,
                }, lambda *args: headers.extend(args))
                return headers, result

            first = request("/api/v1/recommendation-generations", {"run_id": RUN["run_id"]})
            self.assertEqual(first, request(
                "/api/v1/recommendation-generations", {"run_id": RUN["run_id"]}))
            record, = store.recommendations.values()
            hidden = request(f"/api/v1/recommendations/{record.id}")
            absent = request("/api/v1/recommendations/absent")
            self.assertEqual(hidden, absent)
            self.assertNotIn("etag", dict(hidden[0][1]))
            responses.append((first, hidden, request("/api/v1/recommendations")))
        self.assertTrue(all(response == responses[0] for response in responses))
        self.assertEqual(responses[0][0][1], [b'{"state": "withheld"}'])
        self.assertEqual(responses[0][2][1], [b'{"items": []}'])

    def test_unproved_source_failures_share_the_fixed_generation_response(self):
        service, store, _, source = self.service(evidence={"evidence_conflict": "false"})
        service._prove_release = None
        self.assertEqual(self.generate(service), {"state": "withheld"})
        self.assertEqual(store.recommendations, {})
        source["evidence_conflict"] = True
        self.assertEqual(self.generate(service), {"state": "withheld"})
        source["evidence_conflict"] = False
        self.assertEqual(self.generate(service), {"state": "withheld"})
        source["temporal_status"] = "superseded"
        self.assertEqual(self.generate(service), {"state": "withheld"})
        self.assertEqual(len(store.status_events), 1)

    def test_proof_binds_replays_to_current_audience_history_and_projection(self):
        flags = {}
        def prove(principal, operation, scope, candidate):
            return replace(synthetic_release_proof(principal, operation, scope, candidate), **flags)
        service, store, _, _ = self.service(evidence={"evidence_conflict": True}, proof=prove)
        outcome = self.generate(service)
        item, = outcome["abstentions"]
        for invalid in ({"current": False}, {"withheld": True}, {"history_sha256": ""},
                        {"release_sha256": "0" * 64}, {"protections": frozenset()}):
            flags.clear()
            flags.update(invalid)
            self.assertEqual(self.generate(service), {"state": "withheld"})
            self.assertEqual(service.list_recommendations(ME), [])
            with self.assertRaisesRegex(RecommendationError, "not_found"):
                service.get(ME, item["id"])
        flags.clear()
        self.assertEqual(self.generate(service), outcome)
        self.assertEqual(len(store.status_events), 1)

    def test_source_change_in_same_run_is_refused(self):
        service, store, _, source = self.service(evidence={"evidence_conflict": True})
        first = self.generate(service)
        source["evidence_conflict"] = False
        for key in ("generate", "different"):
            with self.assertRaisesRegex(RecommendationError, "run_changed"):
                self.generate(service, key)
        self.assertEqual(len(store.recommendations), 1)
        self.assertEqual(first["abstentions"][0]["reason_code"], "conflicting_evidence")

    def test_concurrent_generation_and_audit_failure_are_atomic(self):
        audits = []
        def audit(event):
            if event["action"] == "rec.abstained" and not audits:
                raise RuntimeError("synthetic audit outage")
            audits.append(event)

        service, store, _, _ = self.service(
            evidence={"evidence_conflict": True}, audit=audit, rule=False,
        )
        self.approve(service, RULE)
        audits.clear()
        with self.assertRaisesRegex(RecommendationError, "audit_unavailable"):
            self.generate(service)
        self.assertEqual(store.recommendations, {})
        self.assertEqual(store.status_events, ())
        self.assertFalse(any(key[2] == "generate" for key in store.idempotency))

        audits.append({"action": "binding_restored"})
        start = threading.Barrier(2)
        def generate():
            start.wait(timeout=5)
            return self.generate(service)
        with ThreadPoolExecutor(max_workers=2) as threads:
            results = [threads.submit(generate) for _ in range(2)]
            first, replay = (result.result(timeout=5) for result in results)
        self.assertEqual(first, replay)
        self.assertEqual(self.generate(service, "second-key"), first)
        self.assertEqual(len(store.status_events), 1)
        self.assertEqual(len(store.recommendations), 1)
        self.assertEqual(sum(event["action"] == "rec.abstained" for event in audits), 2)

    def test_exact_bilingual_policy_applies_at_draft_approval_execution_and_release(self):
        service, store, _, _ = self.service()
        variations = (
            ("template_en", "The instructor is responsible for the results."),
            ("template_en", "The trainees are to blame."),
            ("template_en", "The syllabus ruined the outcome."),
            ("template_en", "Remove the lowest scoring trainees."),
            ("template_en", "ＯＦＦＩＣＩＡＬ certification"),
            ("template_en", "The group is anticipated to excel."),
            ("template_en", "Consider additional practice sessions!"),
            ("template_ar", "المدرب مسـؤول عن النتيجة"),
            ("template_ar", "المتدربون سبب التراجع"),
            ("template_ar", "يجب معاقبتهم"),
            ("template_ar", "البرنامج غير مناسب للإناث"),
        )
        for field, value in variations:
            with self.subTest(value=value):
                with self.assertRaisesRegex(RecommendationError, "wording_not_permitted"):
                    service.create_rule(ME, RULE | {field: value}, idempotency_key=value)

        drafted = service.create_rule(ME, RULE | {"rule_code": "R2"}, idempotency_key="r2")
        store.rules[drafted["id"]].content["template_ar"] = "المدرب مسـؤول عن النتيجة"
        with self.assertRaisesRegex(RecommendationError, "wording_not_permitted"):
            service.approve_rule(EX, drafted["id"], reason="reviewed", if_match='"1"')

        outcome = self.generate(service)
        item, = outcome["drafts"]
        approved = next(rule for rule in store.rules.values() if rule.state == "approved")
        approved.content["template_en"] = "The trainer is to blame."
        approved.content_sha256 = _sha({"content": approved.content, "version": approved.version})
        with self.assertRaisesRegex(RecommendationError, "wording_not_permitted"):
            self.generate(service, "fresh")
        store.recommendations[item["id"]].evidence["template_en"] = approved.content["template_en"]
        with self.assertRaisesRegex(RecommendationError, "not_found"):
            service.get(ME, item["id"])
        self.assertEqual(service.list_recommendations(ME), [])
