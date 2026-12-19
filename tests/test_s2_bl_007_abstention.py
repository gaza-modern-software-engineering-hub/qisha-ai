"""S2-BL-007: abstention reasons and causality prevention."""
import unittest

from qisha.modules.m08.recommendations import (
    InMemoryRecommendationStore, RecommendationError,
    RecommendationService,
)
from tests.test_s2_bl_006_recommendations import (
    EX, ME, NOW, RULE, RUN, permit,
)

RUNS = {}
RUN = {**RUN, "metrics": {"attainment_pct": "5"}}


def make_service():
    store = InMemoryRecommendationStore()
    events = []
    service = RecommendationService(
        store, permit=permit, record_event=events.append,
        clock=lambda: NOW, history_proof=lambda *a: True,
        run_loader=lambda principal, run_id: RUNS.get(run_id))
    rule = service.create_rule(
        ME, {**RULE, "metric": "attainment_pct"},
        idempotency_key="r1")
    service.approve_rule(EX, rule["id"], reason="ok", if_match='"1"')
    return service, store, events


class AbstentionTests(unittest.TestCase):
    def generate_with(self, **overrides):
        service, store, events = make_service()
        RUNS["run1"] = {**RUN, **overrides}
        out = service.generate(ME, {"run_id": "run1"},
                               idempotency_key="g1")
        return service, store, out

    def test_no_target_conflict_and_instrument_abstain(self):
        for overrides, reason in (
                ({"target_status": "none"}, "no_approved_target"),
                ({"evidence_conflict": True}, "conflicting_evidence"),
                ({"instrument_equivalent": False},
                 "non_equivalent_instrument")):
            _, _, out = self.generate_with(**overrides)
            self.assertEqual(out["drafts"], [])
            self.assertEqual(out["abstentions"][0]["reason_code"],
                             reason)

    def test_abstention_persisted_with_safe_projection(self):
        service, store, out = self.generate_with(
            target_status="none")
        abstained = [r for r in store.recommendations.values()
                     if r.state == "abstained"]
        self.assertEqual(len(abstained), 1)
        item = service.get(ME, abstained[0].id)
        self.assertEqual(item["state"], "abstained")
        self.assertEqual(item["reason_code"], "no_approved_target")
        self.assertNotIn("observed", str(item))
        self.assertNotIn("threshold", str(item))
        self.assertEqual(item["claim_type"], "descriptive")

    def test_blame_wording_refused_at_approval(self):
        service, _, _ = make_service()
        for text in ("The trainer failed the cohort.",
                     "Trainees are lazy and negligent.",
                     "لوم المدرب على الفجوة",
                     "The trainer is responsible for the gap.",
                     "Due to the trainer, scores are low.",
                     "Incompetent teaching hurt results.",
                     "المدرب مسؤول عن ضعف النتائج"):
            with self.assertRaises(RecommendationError):
                service.create_rule(
                    ME, {**RULE, "rule_code": "RX",
                         "template_en": text},
                    idempotency_key=text[:5])

    def test_draft_labelled_descriptive(self):
        service, _, out = self.generate_with()
        self.assertEqual(out["drafts"][0]["claim_type"],
                         "descriptive")


    def test_link_on_abstained_refused(self):
        service, store, out = self.generate_with(
            target_status="none")
        abstained = next(r for r in store.recommendations.values()
                         if r.state == "abstained")
        with self.assertRaises(RecommendationError) as ctx:
            service.link_feedback(
                ME, abstained.id, {"kind": "no_feedback_evidence"},
                if_match='"1"')
        self.assertEqual(ctx.exception.status, 409)


    def test_malformed_flags_fail_closed(self):
        for overrides in ({"evidence_conflict": "yes"},
                          {"instrument_equivalent": "no"},
                          {"target_status": "NONE"},
                          {"evidence_conflict": 1},
                          {"instrument_equivalent": 0}):
            service, _, _ = make_service()
            RUNS["run1"] = {**RUN, **overrides}
            with self.assertRaises(RecommendationError):
                service.generate(ME, {"run_id": "run1"},
                                 idempotency_key="g1")

    def test_status_event_recorded(self):
        service, store, out = self.generate_with(
            target_status="none")
        self.assertEqual(len(store.status_events), 1)
        self.assertEqual(store.status_events[0]["to_state"],
                         "abstained")

    def test_reason_code_invariant_without_m11_proof(self):
        # Without any M11 history proof, the abstention projection
        # is byte-identical across different hidden observed values
        # and denominators: the fixed reason_code discloses no cell.
        projections = []
        for observed, denominator in (("1", 3), ("49", 4)):
            service, store, _ = make_service()
            service._history_proof = None
            RUNS["run1"] = {**RUN, "coverage_pct": "10",
                            "denominator": denominator,
                            "metrics": {"attainment_pct": observed}}
            out = service.generate(ME, {"run_id": "run1"},
                                   idempotency_key="g1")
            self.assertEqual(out["drafts"], [])
            abstained = next(
                r for r in store.recommendations.values()
                if r.state == "abstained")
            item = service.get(ME, abstained.id)
            item.pop("id")
            item.pop("draft_sha256")
            projections.append(item)
        self.assertEqual(projections[0], projections[1])
        self.assertEqual(projections[0]["reason_code"],
                         "insufficient_coverage")

    def test_no_permission_or_evidence_no_draft(self):
        from tests.test_s2_bl_006_recommendations import TRAINER
        service, store, _ = make_service()
        RUNS["run1"] = dict(RUN)
        with self.assertRaises(RecommendationError) as ctx:
            service.generate(TRAINER, {"run_id": "run1"},
                             idempotency_key="g1")
        self.assertEqual(ctx.exception.status, 403)
        RUNS["run1"] = {**RUN, "metrics": {}}
        out = service.generate(ME, {"run_id": "run1"},
                               idempotency_key="g2")
        self.assertEqual(out["drafts"], [])
        self.assertEqual(out["abstentions"][0]["reason_code"],
                         "evidence_unavailable")
