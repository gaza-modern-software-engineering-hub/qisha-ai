"""S4 Batch 3 G2 M06 measurement/dashboard/provenance evidence."""

import copy
import csv
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from fractions import Fraction
from wsgiref.simple_server import WSGIRequestHandler, make_server

from qisha.modules.m04.completion import (
    DefinitionCompletionError, weighted_skill_score)
from qisha.modules.m06.completion import (
    MeasurementError, aggregate_groups, attainment)
from qisha.modules.m06.dashboard import completeness_dashboard
from qisha.modules.m06.engine import compute, project
from qisha.modules.m06.metrics_http import create_metrics_app
from qisha.modules.m06.provenance import (
    CalculationRun, manifest_digest, mark_stale, reconcile, reproduce)
from qisha.modules.m06.roster_denominator import (
    calculate_roster_denominator)
from tests.test_s2_complete_bl_005 import PRINCIPAL, RUN, Service
from tests.test_s3_bl_020_export import GRANT_ID, ME, make_export


def obs(member, occasion, score, **extra):
    return {"member": member, "occasion": occasion, "score": score,
            "status": "accepted", **extra}


def base_result():
    return compute(
        eligible=["p1", "p2", "p3"],
        observations=[obs("p1", "pre", "70"), obs("p1", "post", "100"),
                      obs("p2", "pre", "70"), obs("p2", "post", "60")],
        target="80", bounds=("0", "100"), universal_applicability=True)


def snapshot(score="90", reverse=False):
    observations = [obs("p1", "pre", "70"), obs("p1", "post", score),
                    obs("p2", "post", "60")]
    if reverse:
        observations.reverse()
    return {"eligible": ["p1", "p2"], "observations": observations,
            "target": "80", "bounds": ("0", "100"),
            "universal_applicability": True,
            "versions": {"roster": "r1", "definitions": "d1",
                         "instrument": "i1", "target": "t1"}}


def make_run(snap):
    result = compute(eligible=snap["eligible"],
                     observations=snap["observations"],
                     target=snap["target"], bounds=snap["bounds"],
                     universal_applicability=True)
    return CalculationRun.create(snapshot=snap, result=result)


class Ac011SmallCellTests(unittest.TestCase):
    def test_aud01_exact_measurement_but_dashboard_withheld(self):
        result = base_result()
        self.assertEqual((result["E"], result["K"], result["V"],
                          result["A"]), (3, 2, 2, 1))
        self.assertEqual(result["exclusions"], {"EX-MISSING-POST": 1})
        self.assertEqual(result["pair_coverage_pct"], Fraction(200, 3))
        self.assertEqual(result["evidence_coverage_pct"], Fraction(200, 3))
        self.assertEqual(result["attainment_pct"], Fraction(50))
        # Disclosure floor/proof contract: exact small counts are not
        # displayed; withheld is a state, never numeric zero.
        projected = project(result)
        for cell in ("E", "K", "V", "A"):
            self.assertEqual(projected[cell], {"state": "withheld"})
        dashboard = completeness_dashboard(
            {"E": 3, "K": 2, "V": 2, "A": 1}, tenant_id="t1",
            cohort_id="c1", run_id="run1", proof_key=b"proof-key",
            disclosure_proof=lambda scope: True)
        self.assertEqual(dashboard, {"state": "withheld"})
        self.assertNotIn('"n": 0', json.dumps(dashboard))


class Ac117ProvenanceTests(unittest.TestCase):
    def test_correction_recompute_both_dependents_and_row_order(self):
        old = make_run(snapshot())
        dependents = [
            {"kind": "recommendation", "id": "rec-1", "run_id": old.id,
             "state": "approved"},
            {"kind": "passport", "id": "pass-1", "run_id": old.id,
             "state": "current"},
            {"kind": "report", "id": "rep-1", "run_id": "other",
             "state": "current"},
        ]
        mark_stale([old], dependents, reason="source_corrected")
        new = make_run(snapshot(score="95", reverse=True))
        outcome = reconcile(old, new, dependents)
        self.assertTrue(outcome["metrics_differ"])
        self.assertEqual(old.state, "superseded")
        for dependent in dependents[:2]:
            self.assertEqual(dependent["state"], "needs_re_review")
            self.assertEqual(dependent["run_id"], new.id)
            self.assertFalse(dependent["stale"])
        self.assertEqual(dependents[2]["state"], "current")
        self.assertEqual(manifest_digest(snapshot(reverse=True)),
                         manifest_digest(snapshot()))
        self.assertEqual(dict(make_run(snapshot(reverse=True)).result),
                         dict(make_run(snapshot()).result))


class Ac261ReproductionTests(unittest.TestCase):
    def test_twice_run_enumerates_counts_denominators_fractions(self):
        snap = snapshot()
        run = make_run(snap)
        outcomes = [reproduce(run, copy.deepcopy(snap)) for _ in range(2)]
        for outcome in outcomes:
            self.assertTrue(outcome["match"])
            result = outcome["result"]
            self.assertEqual((result["E"], result["K"], result["V"],
                              result["A"]), (2, 1, 2, 1))
            self.assertEqual(result["pair_coverage_pct"], Fraction(50))
            self.assertEqual(result["evidence_coverage_pct"], Fraction(100))
            self.assertEqual(result["attainment_pct"], Fraction(50))
            self.assertEqual(result["improvement_pp"], Fraction(20))
            self.assertEqual(result["mean_post_pct"], Fraction(75))
            self.assertEqual(result["mean_gap_pp"], Fraction(10))
            self.assertEqual(result["missing_or_insufficient"], 0)
            self.assertEqual(result["exclusions"], {"EX-MISSING-PRE": 1})
        self.assertEqual(outcomes[0]["result"], outcomes[1]["result"])


class Ac262TraceabilityTests(unittest.TestCase):
    def test_every_report_and_export_number_traces_to_run_versions(self):
        service, report, committed, _ = make_export()
        payload, record = service.export(
            ME, report["id"], {"format": "csv", "grant_id": GRANT_ID})
        self.assertEqual(report["context"]["calculation_run_id"], "run1")
        self.assertEqual(report["versions"]["roster"], "roster-v2")
        self.assertEqual(report["versions"]["definitions"], "defs-v3")
        self.assertEqual(report["versions"]["instrument"], "inst-v1")
        self.assertEqual(report["source_refs"], ["source-1"])
        denominators = {cell: report["denominators"][cell]["n"]
                        for cell in ("E", "K", "V", "A")}
        self.assertEqual(denominators,
                         {"E": 40, "K": 24, "V": 32, "A": 16})
        expected = {
            "pair_coverage_pct": Fraction(100 * 24, 40),
            "evidence_coverage_pct": Fraction(100 * 32, 40),
            "attainment_pct": Fraction(100 * 16, 32),
        }
        for field, exact in expected.items():
            self.assertEqual(Fraction(report["metrics"][field]["exact"]),
                             exact)
        self.assertEqual(
            report["metrics"]["missing_or_insufficient"]["n"], 40 - 32)
        rows = list(csv.reader(io.StringIO(payload.decode("utf-8"))))
        flat = {cell for row in rows for cell in row}
        for traced in ("run1", "roster-v2", "defs-v3", "inst-v1",
                       "source-1", report["id"]):
            self.assertIn(traced, flat)
        for field, exact in expected.items():
            self.assertIn(str(exact), flat, field)
        self.assertEqual(committed[0][1]["report_snapshot_id"],
                         report["id"])
        self.assertEqual(record["report_snapshot_id"], report["id"])


class Ac301DeniedBeforeCompatibilityTests(unittest.TestCase):
    def test_http_permit_denial_precedes_run_load_and_proof(self):
        calls = {"service": 0, "proof": 0}

        class TrackingService(Service):
            def get_run(self, principal, run_id):
                calls["service"] += 1
                run = copy.deepcopy(RUN)
                run["result_status"] = "INCOMPATIBLE_GROUPS"
                run["versions"] = {"roster": "other"}
                return run

        def permit(principal, resource, action, scope):
            # Binder denies this principal's program/cohort/group scope.
            return False

        def proof(scope):
            calls["proof"] += 1
            return True

        principal = dict(PRINCIPAL, program_id="program-unauthorized",
                         group_id="group-unauthorized")
        app = create_metrics_app(
            TrackingService(),
            resolve_principal=lambda environ: copy.deepcopy(principal),
            permit=permit, proof_key="proof-key", disclosure_proof=proof)
        server = make_server(
            "127.0.0.1", 0, app,
            handler_class=type("Q", (WSGIRequestHandler,),
                               {"log_message": lambda *a: None}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}"
                "/api/v1/calculation-runs/run1/metrics")
            try:
                with urllib.request.urlopen(request) as response:
                    status, body = response.status, json.loads(response.read())
            except urllib.error.HTTPError as error:
                status, body = error.code, json.loads(error.read())
                error.close()
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "forbidden")
        self.assertEqual(calls, {"service": 0, "proof": 0})


class Ac302CompatibilityTests(unittest.TestCase):
    def group(self, **overrides):
        group = {"value": 80, "weight": 5, "tenant_id": "t",
                 "cohort_id": "c", "program_id": "p", "group_id": "g1",
                 "skill_version": "s1", "target_version": "t1",
                 "skill_code": "sk", "unit": "pct", "value_kind": "raw",
                 "instrument_version": "v1", "instrument_id": "tool-1",
                 "skill_id": "skill-1", "scale_id": "scale-1",
                 "target_id": "target-1", "target_value": 80}
        group.update(overrides)
        return group

    def test_same_labels_different_full_identity_not_comparable(self):
        base = self.group()
        compatible = self.group(group_id="g2", value=60, weight=15)
        self.assertEqual(
            aggregate_groups([base, compatible],
                             disclosure_proof=lambda scope: True)["value"],
            Fraction(65))
        for field, value in (
                ("instrument_version", "v2"), ("instrument_id", "tool-2"),
                ("skill_code", "other"), ("skill_version", "s2"),
                ("skill_id", "skill-2"), ("unit", "raw"),
                ("scale_id", "scale-2"), ("target_version", "t2"),
                ("target_id", "target-2"), ("target_value", 90),
                ("value_kind", "normalized")):
            with self.subTest(field=field):
                other = self.group(group_id="g2", **{field: value})
                with self.assertRaises(MeasurementError) as caught:
                    aggregate_groups(
                        [base, other],
                        disclosure_proof=lambda scope: True)
                self.assertEqual(caught.exception.status, 409)
                self.assertEqual(caught.exception.code,
                                 "incompatible_versions")


class Ac303RosterInvarianceTests(unittest.TestCase):
    def test_repeats_foreign_and_conflicts_do_not_alter_counts(self):
        scope = {field: str(uuid.UUID(int=index + 301)) for index, field in
                 enumerate(("tenant_id", "program_id", "cohort_id",
                            "group_id", "roster_version_id"))}
        members = [str(uuid.UUID(int=310 + i)) for i in range(4)]
        memberships = [{"trainee_in_program_id": member, "eligible": True}
                       for member in members[:3]]
        memberships.append({"trainee_in_program_id": members[3],
                            "eligible": False})
        roster = {"scope": scope, "status": "frozen",
                  "memberships": memberships + [dict(memberships[0]),
                                                dict(memberships[1])]}
        self.assertEqual(
            calculate_roster_denominator(roster=roster, observations=[]),
            {"E": 3})
        conflicting = copy.deepcopy(roster)
        conflicting["memberships"].append(
            {"trainee_in_program_id": members[0], "eligible": False})
        self.assertEqual(
            calculate_roster_denominator(roster=conflicting,
                                         observations=[]),
            {"code": "calculation_rejected"})
        missing_group = copy.deepcopy(roster)
        del missing_group["scope"]["group_id"]
        self.assertEqual(
            calculate_roster_denominator(roster=missing_group,
                                         observations=[]),
            {"code": "calculation_rejected"})

        observations = [obs(members[0], "pre", "70"),
                        obs(members[0], "post", "100"),
                        obs(members[1], "pre", "70"),
                        obs(members[1], "post", "60"),
                        obs("foreign-tenant-member", "post", "100"),
                        obs(members[3], "post", "100")]
        result = compute(eligible=members[:3], observations=observations,
                         target="80", bounds=("0", "100"),
                         universal_applicability=True)
        self.assertEqual((result["E"], result["K"], result["V"],
                          result["A"]), (3, 2, 2, 1))
        self.assertEqual(result["pair_coverage_pct"], Fraction(200, 3))
        self.assertEqual(result["evidence_coverage_pct"], Fraction(200, 3))


class Ac304GrainTests(unittest.TestCase):
    def test_distinct_assessors_items_separate_no_invented_total(self):
        from tests.test_s2_bl_013_competency import EXPERT, PAYLOAD, Source
        from qisha.modules.m10.competency import CompetencyService

        scores = [
            {"assessor_id": "as-1", "indicator_ref": "ind-1",
             "score_ref": "sc-1"},
            {"assessor_id": "as-2", "indicator_ref": "ind-1",
             "score_ref": "sc-2"},
            {"assessor_id": "as-1", "indicator_ref": "ind-2",
             "score_ref": "sc-3"},
            {"assessor_id": "as-2", "indicator_ref": "ind-2",
             "score_ref": "sc-4"},
        ]

        class MultiSource(Source):
            def load_context(self, tenant, program, trainee, skill):
                return {"cohort_trainer_id": "tr-1",
                        "rubric_version_id": "rubric-1",
                        "assessor_scores": scores}

        service = CompetencyService(
            MultiSource(), permit=lambda p, s: True,
            record_event=lambda event: None)
        record = service.decide(
            EXPERT, dict(PAYLOAD, assessor_scores=scores), "grain-key")
        self.assertEqual(record["state"], "reviewed_met")
        for invented in ("total", "score", "average", "competency_score"):
            self.assertNotIn(invented, record)
        duplicate = scores + [dict(scores[0])]
        with self.assertRaises(Exception):
            service.decide(
                EXPERT, dict(PAYLOAD, assessor_scores=duplicate),
                "grain-duplicate")


class Ac312MissingThresholdTests(unittest.TestCase):
    def test_null_no_valid_threshold_zero_insufficient_not_zero(self):
        result = weighted_skill_score(
            [{"item_version_id": "i1", "weight": "1", "ratio": None}],
            coverage_threshold="0")
        self.assertEqual(result["state"], "insufficient_evidence")
        self.assertNotIn("score_pct", result)
        empty = weighted_skill_score([], coverage_threshold="0")
        self.assertEqual(empty["state"], "insufficient_evidence")
        self.assertNotIn("score_pct", empty)
        self.assertEqual(attainment(None, 0)["state"], "unavailable")
        engine = compute(
            eligible=["p1"], observations=[obs("p1", "post", None)],
            target="0", bounds=("0", "100"), universal_applicability=True)
        self.assertEqual((engine["E"], engine["K"], engine["V"],
                          engine["A"]), (1, 0, 0, 0))
        self.assertIsNone(engine["attainment_pct"])
        self.assertEqual(engine["missing_or_insufficient"], 1)


class Ac313RawNormalizedTests(unittest.TestCase):
    def test_raw_pre_normalized_post_no_pair_post_retained(self):
        result = compute(
            eligible=["p1"],
            observations=[obs("p1", "pre", "12", value_kind="raw"),
                          obs("p1", "post", "80",
                              value_kind="normalized")],
            target="80", bounds=("0", "100"),
            universal_applicability=True)
        self.assertEqual((result["E"], result["K"], result["V"],
                          result["A"]), (1, 0, 1, 1))
        self.assertIsNone(result["improvement_pp"])
        self.assertEqual(result["mean_post_pct"], Fraction(80))
        self.assertEqual(result["exclusions"].get("EX-PRE-INCOMPATIBLE"), 1)


class Ac314InvalidTargetWeightTests(unittest.TestCase):
    def test_target120_and_invalid_weight_coverage_rejected(self):
        with self.assertRaises(MeasurementError):
            attainment(Fraction(100), Fraction(120))
        with self.assertRaises(ValueError):
            compute(eligible=["p1"],
                    observations=[obs("p1", "post", "100")],
                    target="120", bounds=("0", "100"),
                    universal_applicability=True)
        for items, threshold in (
                ([{"item_version_id": "i1", "weight": "0",
                   "ratio": "1"}], "50"),
                ([{"item_version_id": "i1", "weight": "-1",
                   "ratio": "1"}], "50"),
                ([{"item_version_id": "i1", "weight": "1",
                   "ratio": "2"}], "50"),
                ([{"item_version_id": "i1", "weight": "1",
                   "ratio": "1"}], "120")):
            with self.subTest(items=items, threshold=threshold):
                with self.assertRaises(DefinitionCompletionError):
                    weighted_skill_score(items,
                                         coverage_threshold=threshold)


if __name__ == "__main__":
    unittest.main()
