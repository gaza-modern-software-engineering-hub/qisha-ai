"""v1.20: canonical data layer, feature profiles, snapshots, readiness and prediction responses. SYNTHETIC records only."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for sub in ("canonical", "xai"):
    sys.path.insert(0, str(ROOT / "pipeline" / "l2" / sub))
import canon_features as cf  # noqa: E402
import canon_profiles as pf  # noqa: E402
import canon_readiness as rd  # noqa: E402
import canon_schema as cs  # noqa: E402
import canon_store as st  # noqa: E402
import prediction_response as pr  # noqa: E402


def env(tenant, **extra):
    base = {"tenant_id": tenant, "source_id": "src1", "source_version": "1", "provenance": {"dataset": "synthetic-test"}, "rights_context": "SYNTHETIC_ONLY", "coverage_status": "OBSERVED"}
    base.update(extra)
    return base


def rec(tenant, **fields):
    return env(tenant, **fields)


def enrolment(tenant, learner="L1", course="C1", coverage="OBSERVED", at=0.0):
    return rec(tenant, learner_id=learner, course_id=course, enrolled_at=at, engagement_coverage=coverage, event_time=at, availability_time=at)


def session(tenant, sid, when, modality="PHYSICAL", course="C1"):
    return rec(tenant, session_id=sid, course_id=course, modality=modality, scheduled_at=when, event_time=when, availability_time=when)


def attend(tenant, sid, status, when, learner="L1", avail=None):
    return rec(tenant, learner_id=learner, session_id=sid, status=status, event_time=when, availability_time=when if avail is None else avail)


def engage(tenant, when, count=3, learner="L1", course="C1", kind="LMS_ACTIVITY", avail=None):
    return rec(tenant, learner_id=learner, course_id=course, kind=kind, count=count, event_time=when, availability_time=when if avail is None else avail)


def assessment(tenant, aid, due, kind="ACADEMIC", delivery="ONLINE", course="C1", max_score=None):
    r = rec(tenant, assessment_id=aid, course_id=course, kind=kind, delivery=delivery, due_at=due, event_time=0.0, availability_time=0.0)
    if max_score:
        r["max_score"] = max_score
    return r


def submit(tenant, aid, when, learner="L1", score=None, passed=None):
    r = rec(tenant, learner_id=learner, assessment_id=aid, submitted_at=when, event_time=when, availability_time=when)
    if score is not None:
        r["score"] = score
    if passed is not None:
        r["passed"] = passed
    return r


def loaded(tenant, entity_records):
    s = st.CanonicalStore()
    for entity, r in entity_records:
        s.ingest(entity, r, tenant)
    return s


class Schema(unittest.TestCase):
    def test_valid_record(self):
        self.assertEqual(cs.validate("enrollment", enrolment("T1")), [])

    def test_unknown_field_rejected(self):
        r = enrolment("T1")
        r["grade"] = 5
        self.assertIn("unknown_field:grade", cs.validate("enrollment", r))

    def test_missing_required_field(self):
        r = enrolment("T1")
        del r["enrolled_at"]
        self.assertIn("missing:enrolled_at", cs.validate("enrollment", r))

    def test_bad_enum(self):
        r = attend("T1", "S1", "SLEEPING", 1.0)
        self.assertIn("invalid:status", cs.validate("attendance_event", r))

    def test_negative_nan_and_bool_times_are_invalid(self):
        for bad in (-1.0, float("nan"), float("inf"), True):
            r = engage("T1", 1.0)
            r["event_time"] = bad
            self.assertIn("invalid:event_time", cs.validate("engagement_event", r), bad)

    def test_availability_cannot_precede_the_event(self):
        r = engage("T1", 5.0, avail=4.0)
        self.assertIn("availability_before_event", cs.validate("engagement_event", r))

    def test_unknown_entity(self):
        self.assertEqual(cs.validate("grades", {}), ["unknown_entity"])

    def test_skill_score_must_sit_inside_its_scale(self):
        r = rec("T1", learner_id="L1", skill_id="K1", instrument_id="I1", instrument_version="1", occasion="PRE", score=11.0, scale_min=0.0, scale_max=10.0, assessor_basis="single", event_time=1.0, availability_time=1.0)
        self.assertIn("score_outside_scale", cs.validate("skill_assessment", r))

    def test_every_entity_has_a_json_schema(self):
        js = cs.json_schema()
        self.assertEqual(set(js["entities"]), set(cs.ENTITIES))
        for e in js["entities"].values():
            self.assertIn("tenant_id", e["required"])
            self.assertFalse(e["additionalProperties"])

    def test_every_entity_has_a_natural_key(self):
        self.assertEqual(set(cs.NATURAL_KEY), set(cs.ENTITIES))


class Store(unittest.TestCase):
    def test_ingestion_is_idempotent(self):
        s = st.CanonicalStore()
        self.assertEqual(s.ingest("enrollment", enrolment("T1"), "T1"), "INGESTED")
        self.assertEqual(s.ingest("enrollment", enrolment("T1"), "T1"), "DUPLICATE_IGNORED")
        self.assertEqual(s.view("T1").count("enrollment"), 1)

    def test_conflict_keeps_the_first_and_quarantines_the_second(self):
        s = st.CanonicalStore()
        s.ingest("attendance_event", attend("T1", "S1", "PRESENT", 1.0), "T1")
        self.assertEqual(s.ingest("attendance_event", attend("T1", "S1", "ABSENT", 1.0), "T1"), "CONFLICT_QUARANTINED")
        self.assertEqual(s.view("T1").records("attendance_event")[0]["status"], "PRESENT")
        self.assertEqual(s.quarantine[-1]["reason"], "CONFLICT")

    def test_invalid_record_is_quarantined_without_its_values(self):
        s = st.CanonicalStore()
        r = engage("T1", 1.0)
        r["count"] = -4
        self.assertEqual(s.ingest("engagement_event", r, "T1"), "INVALID_QUARANTINED")
        self.assertEqual(s.view("T1").count("engagement_event"), 0)
        self.assertNotIn("-4", str(s.quarantine))

    def test_ingest_for_another_tenant_is_refused(self):
        with self.assertRaises(st.TenantViolation):
            st.CanonicalStore().ingest("enrollment", enrolment("T2"), "T1")

    def test_cross_tenant_read_is_refused(self):
        s = loaded("T1", [("enrollment", enrolment("T1"))])
        with self.assertRaises(st.TenantViolation):
            s.view("T1").read_other_tenant("T2", "enrollment")

    def test_same_ids_in_two_tenants_do_not_mix(self):
        s = st.CanonicalStore()
        s.ingest("enrollment", enrolment("T1", at=1.0), "T1")
        s.ingest("enrollment", enrolment("T2", at=9.0), "T2")
        self.assertEqual([r["enrolled_at"] for r in s.view("T1").records("enrollment")], [1.0])
        self.assertEqual([r["enrolled_at"] for r in s.view("T2").records("enrollment")], [9.0])

    def test_snapshot_is_immutable(self):
        s = st.CanonicalStore()
        snap, _ = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["ONLINE"])
        s.ingest("feature_snapshot", snap, "T1")
        changed = copy.deepcopy(snap)
        changed["content_sha256"] = "0" * 64
        with self.assertRaises(st.ImmutableSnapshot):
            s.ingest("feature_snapshot", changed, "T1")

    def test_outcome_versions_and_availability(self):
        def outcome(version, value, when, avail):
            return rec("T1", learner_id="L1", course_id="C1", outcome_type="WITHDRAWAL", value=value, outcome_version=version, maturity="MATURE", event_time=when, availability_time=avail)
        s = loaded("T1", [("outcome_event", outcome(1, False, 10.0, 10.0)), ("outcome_event", outcome(2, True, 10.0, 30.0))])
        v = s.view("T1")
        self.assertEqual(v.outcome_as_of("L1", "C1", "WITHDRAWAL", 20.0)["outcome_version"], 1)  # version 2 was not yet known
        self.assertEqual(v.outcome_as_of("L1", "C1", "WITHDRAWAL", 31.0)["outcome_version"], 2)
        self.assertIsNone(v.outcome_as_of("L1", "C1", "WITHDRAWAL", 5.0))

    def test_late_arriving_record_is_invisible_before_its_availability(self):
        s = loaded("T1", [("engagement_event", engage("T1", 3.0, avail=9.0))])
        self.assertEqual(len(s.view("T1").records("engagement_event", available_at=5.0)), 0)
        self.assertEqual(len(s.view("T1").records("engagement_event", available_at=9.0)), 1)


class Profiles(unittest.TestCase):
    def test_hybrid_includes_every_profile(self):
        self.assertEqual(set(pf.select_profiles(["HYBRID"])), set(pf.PROFILES))

    def test_online_only_tenant_has_no_attendance_features(self):
        s = loaded("T1", [("enrollment", enrolment("T1")), ("engagement_event", engage("T1", 1.0))])
        a = pf.availability(s.view("T1"), pf.select_profiles(["HYBRID"]))
        self.assertEqual(a["O-ACTIVE-DAYS"]["status"], "AVAILABLE")
        self.assertEqual(a["F-ATTENDANCE-RATE"]["status"], "UNAVAILABLE")
        self.assertTrue(pf.profile_summary(a)["usable"])
        self.assertFalse(pf.profile_summary(a)["complete"])

    def test_attendance_needs_physical_sessions(self):
        s = loaded("T1", [("training_session", session("T1", "S1", 1.0, "ONLINE_SYNC")), ("attendance_event", attend("T1", "S1", "PRESENT", 1.0))])
        a = pf.availability(s.view("T1"), ["FACE_TO_FACE"])
        self.assertIn("no_physical_sessions", a["F-ATTENDANCE-RATE"]["reasons"])

    def test_lms_clicks_never_map_to_attendance(self):
        for fid in ("F-ATTENDANCE-RATE", "F-ABSENCE-COUNT", "F-MAX-CONSECUTIVE-ABSENCES", "V-SESSION-PARTICIPATION"):
            self.assertEqual(pf.map_source("LMS_CLICKS", fid), "INCOMPATIBLE")
        self.assertEqual(pf.map_source("PHYSICAL_ATTENDANCE", "O-ACTIVE-DAYS"), "INCOMPATIBLE")

    def test_unlisted_mapping_is_unknown_not_assumed(self):
        self.assertEqual(pf.map_source("ACADEMIC_ASSESSMENT", "F-ATTENDANCE-RATE"), "UNKNOWN_MAPPING")
        self.assertEqual(pf.map_source("TELEPATHY", "O-ACTIVE-DAYS"), "UNKNOWN_SOURCE_KIND")

    def test_competency_count_needs_a_pass_flag(self):
        s = loaded("T1", [("assessment", assessment("T1", "A1", 5.0, "COMPETENCY", "IN_PERSON")), ("assessment_submission", submit("T1", "A1", 4.0))])
        self.assertIn("institution_records_no_pass_flag", pf.availability(s.view("T1"), ["VOCATIONAL"])["V-COMPETENCY-ATTAINED-COUNT"]["reasons"])

    def test_every_feature_belongs_to_one_profile_and_has_semantics(self):
        for fid, f in pf.FEATURES.items():
            self.assertIn(fid, pf.PROFILES[f["profile"]])
            self.assertTrue(f["semantics"])


class Features(unittest.TestCase):
    def test_zero_is_zero_only_when_coverage_is_declared(self):
        for coverage, state in (("OBSERVED", "OBSERVED_ZERO"), ("UNOBSERVED", "UNKNOWN")):
            s = loaded("T1", [("enrollment", enrolment("T1", coverage=coverage)), ("engagement_event", engage("T1", 1.0, learner="L2"))])
            _, f = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["ONLINE"])
            self.assertEqual(f["O-ACTIVE-DAYS"]["state"], state)
            self.assertEqual(f["O-ACTIVE-DAYS"]["value"], 0.0 if state == "OBSERVED_ZERO" else None)

    def test_a_missing_feature_never_has_a_value(self):
        s = loaded("T1", [("enrollment", enrolment("T1", coverage="UNOBSERVED")), ("engagement_event", engage("T1", 1.0, learner="L2"))])
        _, f = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["HYBRID"])
        for fid, v in f.items():
            if v["state"] in ("UNKNOWN", "UNAVAILABLE"):
                self.assertIsNone(v["value"], fid)

    def test_attendance_rate_excludes_excused_and_unrecorded_sessions(self):
        recs = [("training_session", session("T1", "S%d" % i, float(i))) for i in range(1, 6)]
        recs += [("attendance_event", attend("T1", "S1", "PRESENT", 1.0)), ("attendance_event", attend("T1", "S2", "ABSENT", 2.0)), ("attendance_event", attend("T1", "S3", "EXCUSED", 3.0)),
                 ("attendance_event", attend("T1", "S4", "LATE", 4.0)), ("enrollment", enrolment("T1"))]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 10.0, ["FACE_TO_FACE"])
        self.assertAlmostEqual(f["F-ATTENDANCE-RATE"]["value"], 2 / 3)
        self.assertEqual(f["F-ABSENCE-COUNT"]["value"], 1.0)
        self.assertAlmostEqual(f["F-SESSION-RECORD-COVERAGE"]["value"], 4 / 5)  # S5 has no record: it is unknown, not an absence

    def test_consecutive_absences_are_not_broken_by_excused(self):
        statuses = ["PRESENT", "ABSENT", "EXCUSED", "ABSENT", "ABSENT", "PRESENT", "ABSENT"]
        recs = [("training_session", session("T1", "S%d" % i, float(i))) for i in range(1, 8)]
        recs += [("attendance_event", attend("T1", "S%d" % (i + 1), s, float(i + 1))) for i, s in enumerate(statuses)]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 20.0, ["FACE_TO_FACE"])
        self.assertEqual(f["F-MAX-CONSECUTIVE-ABSENCES"]["value"], 3.0)  # absent, (excused ignored), absent, absent

    def test_late_arriving_attendance_does_not_leak_into_an_earlier_snapshot(self):
        recs = [("training_session", session("T1", "S1", 1.0)), ("attendance_event", attend("T1", "S1", "ABSENT", 1.0, avail=8.0))]
        view = loaded("T1", recs).view("T1")
        _, early = cf.compute(view, "L1", "C1", 5.0, ["FACE_TO_FACE"])
        _, late = cf.compute(view, "L1", "C1", 9.0, ["FACE_TO_FACE"])
        self.assertIsNone(early["F-ABSENCE-COUNT"]["value"])
        self.assertIn(early["F-ABSENCE-COUNT"]["state"], ("UNKNOWN", "UNAVAILABLE"))
        self.assertEqual(late["F-ABSENCE-COUNT"]["value"], 1.0)

    def test_future_events_are_ignored(self):
        s = loaded("T1", [("enrollment", enrolment("T1")), ("engagement_event", engage("T1", 3.0)), ("engagement_event", engage("T1", 30.0))])
        _, f = cf.compute(s.view("T1"), "L1", "C1", 10.0, ["ONLINE"])
        self.assertEqual(f["O-ACTIVE-DAYS"]["value"], 1.0)

    def test_assessment_participation_is_unknown_when_nothing_is_due(self):
        s = loaded("T1", [("enrollment", enrolment("T1")), ("assessment", assessment("T1", "A1", 50.0)), ("assessment_submission", submit("T1", "A1", 4.0))])
        _, f = cf.compute(s.view("T1"), "L1", "C1", 10.0, ["UNIVERSITY"])
        self.assertEqual(f["C-ASSESSMENT-PARTICIPATION"]["state"], "UNKNOWN")

    def test_ontime_rate_and_mean_score(self):
        recs = [("enrollment", enrolment("T1")), ("assessment", assessment("T1", "A1", 5.0, max_score=10.0)), ("assessment", assessment("T1", "A2", 6.0, max_score=20.0)),
                ("assessment_submission", submit("T1", "A1", 4.0, score=8.0)), ("assessment_submission", submit("T1", "A2", 7.0, score=10.0))]
        _, f = cf.compute(loaded("T1", recs).view("T1"), "L1", "C1", 10.0, ["UNIVERSITY"])
        self.assertAlmostEqual(f["U-ACADEMIC-ONTIME-RATE"]["value"], 0.5)
        self.assertAlmostEqual(f["U-ACADEMIC-MEAN-SCORE-PERCENT"]["value"], 65.0)

    def test_skill_gain_unavailable_when_instruments_differ(self):
        def skill(occasion, instrument, score, when):
            return rec("T1", learner_id="L1", skill_id="K1", instrument_id=instrument, instrument_version="1", occasion=occasion, score=score, scale_min=0.0, scale_max=10.0,
                       assessor_basis="single", event_time=when, availability_time=when)
        same = loaded("T1", [("skill_assessment", skill("PRE", "I1", 3.0, 1.0)), ("skill_assessment", skill("POST", "I1", 7.0, 9.0))])
        _, f = cf.compute(same.view("T1"), "L1", "C1", 10.0, ["VOCATIONAL"])
        self.assertEqual(f["V-SKILL-GAIN-LATEST"]["value"], 4.0)
        diff = loaded("T1", [("skill_assessment", skill("PRE", "I1", 3.0, 1.0)), ("skill_assessment", skill("POST", "I2", 7.0, 9.0))])
        _, f = cf.compute(diff.view("T1"), "L1", "C1", 10.0, ["VOCATIONAL"])
        self.assertEqual(f["V-SKILL-GAIN-LATEST"]["state"], "UNAVAILABLE")

    def test_snapshot_is_a_valid_entity_and_deterministic(self):
        s = loaded("T1", [("enrollment", enrolment("T1")), ("engagement_event", engage("T1", 1.0))])
        a, _ = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["ONLINE"])
        b, _ = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["ONLINE"])
        self.assertEqual(cs.validate("feature_snapshot", a), [])
        self.assertEqual(a["content_sha256"], b["content_sha256"])

    def test_coverage_share_counts_observed_features(self):
        s = loaded("T1", [("enrollment", enrolment("T1", coverage="UNOBSERVED"))])
        _, f = cf.compute(s.view("T1"), "L1", "C1", 5.0, ["ONLINE"])
        others = [v for k, v in f.items() if k != "C-COVERAGE-SHARE"]
        observed = sum(1 for v in others if v["state"] in ("OBSERVED", "OBSERVED_ZERO"))
        self.assertAlmostEqual(f["C-COVERAGE-SHARE"]["value"], observed / len(others))
        self.assertLess(f["C-COVERAGE-SHARE"]["value"], 1.0)


CARD = {"model_id": "m-research", "version": "1", "target_id": "T01_WITHDRAWAL_AFTER_DAY28", "semantics_status": "RESOLVED", "evaluation": "DEVELOPMENT_ONLY", "calibration_evidence": True,
        "rights_cleared": True, "feature_ids": ["O-ACTIVE-DAYS"], "registry_state": "RESEARCH_ONLY"}
AVAIL = {"O-ACTIVE-DAYS": {"status": "AVAILABLE"}}


class Readiness(unittest.TestCase):
    def test_target_definitions_are_not_interchangeable(self):
        self.assertEqual(rd.target_compatibility("T01_WITHDRAWAL_AFTER_DAY28", "T01_WITHDRAWAL_AFTER_DAY28")["status"], "COMPATIBLE")
        self.assertEqual(rd.target_compatibility("UCI697_ACADEMIC_PROGRESSION", "T01_WITHDRAWAL_AFTER_DAY28")["status"], "INCOMPATIBLE")
        self.assertEqual(rd.target_compatibility("UPV_INSTITUTIONAL_DROPOUT", "T01_WITHDRAWAL_AFTER_DAY28")["status"], "UNRESOLVED_SEMANTICS")
        self.assertEqual(rd.target_compatibility("NOPE", "T01_WITHDRAWAL_AFTER_DAY28")["status"], "UNKNOWN_TARGET")

    def test_development_only_model_is_not_eligible(self):
        e = rd.model_eligibility(CARD, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)
        self.assertFalse(e["eligible"])
        self.assertEqual(e["state"], "RESEARCH_ONLY")
        self.assertTrue(any(r.startswith("evaluation_not_independent") for r in e["reasons"]))

    def test_unresolved_semantics_blocks_eligibility_whatever_else_is_true(self):
        card = dict(CARD, target_id="UPV_INSTITUTIONAL_DROPOUT", semantics_status="UNRESOLVED", evaluation="EXTERNAL_VALIDATION")
        e = rd.model_eligibility(card, "UPV_INSTITUTIONAL_DROPOUT", AVAIL)
        self.assertFalse(e["eligible"])
        self.assertEqual(e["state"], "UNRESOLVED_SEMANTICS")

    def test_eligible_only_when_every_condition_holds(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        self.assertTrue(rd.model_eligibility(card, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)["eligible"])
        for change in ({"calibration_evidence": False}, {"rights_cleared": False}, {"registry_state": "MODEL_UNAVAILABLE"}):
            self.assertFalse(rd.model_eligibility(dict(card, **change), "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)["eligible"], change)
        self.assertFalse(rd.model_eligibility(card, "T01_WITHDRAWAL_AFTER_DAY28", {"O-ACTIVE-DAYS": {"status": "UNAVAILABLE"}})["eligible"])

    def test_cold_start_when_nothing_is_available(self):
        a = rd.strategy_availability([CARD], {"matured": 0, "positives": 0, "negatives": 0}, None, AVAIL, "T01_WITHDRAWAL_AFTER_DAY28")
        self.assertTrue(a["cold_start"])
        self.assertFalse(a["cross_tenant_learning"])
        self.assertFalse(a["automatic_activation"])
        self.assertIn("owner_support_limits_not_supplied", a["B_INSTITUTION_ONLY"]["reasons"])

    def test_strategies_follow_their_preconditions(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        policy = {"min_labelled": 100, "min_positives": 10, "min_negatives": 10}
        a = rd.strategy_availability([card], {"matured": 200, "positives": 30, "negatives": 170}, policy, AVAIL, "T01_WITHDRAWAL_AFTER_DAY28")
        self.assertTrue(a["B_INSTITUTION_ONLY"]["available"] and a["A_PUBLIC_BASELINE_TRANSFER"]["available"] and a["D_RECALIBRATED_PUBLIC_BASELINE"]["available"])
        self.assertFalse(a["C_PUBLIC_PLUS_INSTITUTION"]["available"])  # pooling needs a documented equivalence argument
        self.assertIn("pooling_equivalence_not_documented", a["C_PUBLIC_PLUS_INSTITUTION"]["reasons"])
        self.assertFalse(a["cold_start"])

    def test_strategy_names_match_the_adaptive_module(self):
        sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
        sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
        try:
            import strategy as qs  # noqa: E402
        except ImportError:
            self.skipTest("adaptive strategy module needs its research environment")
        self.assertEqual(tuple(qs.STRATEGIES), rd.STRATEGIES)

    def test_psi_is_zero_for_identical_samples_and_positive_for_shifted(self):
        a = [float(i % 50) for i in range(500)]
        self.assertAlmostEqual(rd.psi(a, list(a)), 0.0)
        self.assertGreater(rd.psi(a, [v + 20 for v in a]), 0.1)
        self.assertIsNone(rd.psi([1.0] * 50, [1.0] * 50))
        self.assertIsNone(rd.psi([1.0, 2.0], [1.0, 2.0]))

    def test_shift_indicators_carry_the_caveat(self):
        out = rd.shift_indicators({"x": [1.0, None] * 30}, {"x": [2.0, 3.0] * 30}, 0.2, 0.3)
        self.assertIn("performance change needs outcome evidence", out["note"])
        self.assertAlmostEqual(out["prevalence_change"], 0.1)
        self.assertAlmostEqual(out["features"]["x"]["missing_share_reference"], 0.5)


class Response(unittest.TestCase):
    def test_ineligible_model_gives_no_score_and_no_explanation(self):
        e = rd.model_eligibility(CARD, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)
        r = pr.prediction_response(CARD, e, {"O-ACTIVE-DAYS": {"value": 3.0, "state": "OBSERVED"}}, "d1", score=0.7, factors=[{"feature": "O-ACTIVE-DAYS", "contribution": 1.0}])
        self.assertIsNone(r["score"])
        self.assertFalse(r["explanation"]["available"])
        self.assertEqual(r["explanation"]["top_factors"], [])
        self.assertEqual(r["abstention_reason"], "model_not_eligible")

    def test_missing_required_feature_means_abstention(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        e = rd.model_eligibility(card, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)
        r = pr.prediction_response(card, e, {"O-ACTIVE-DAYS": {"value": None, "state": "UNKNOWN"}}, "d1", score=0.7)
        self.assertIsNone(r["score"])
        self.assertTrue(r["abstention_reason"].startswith("required_features_missing"))
        self.assertFalse(r["explanation"]["available"])

    def test_eligible_complete_case_has_score_and_marked_explanation(self):
        card = dict(CARD, evaluation="INSTITUTION_HOLDOUT", registry_state="CANDIDATE")
        e = rd.model_eligibility(card, "T01_WITHDRAWAL_AFTER_DAY28", AVAIL)
        r = pr.prediction_response(card, e, {"O-ACTIVE-DAYS": {"value": 3.0, "state": "OBSERVED"}}, "d1", score=0.7, factors=[{"feature": "O-ACTIVE-DAYS", "contribution": 1.0}])
        self.assertEqual(r["score"], 0.7)
        self.assertTrue(r["explanation"]["available"])
        self.assertEqual(r["model_version"], "m-research@1")


if __name__ == "__main__":
    unittest.main()
