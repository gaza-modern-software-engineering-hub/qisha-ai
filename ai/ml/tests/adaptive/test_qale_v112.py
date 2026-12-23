"""v1.12 QALE regression tests A-01..A-09 and the controlled strategy-selection interface (Phase 4). SYNTHETIC tenants only; every approval is SIMULATED.
Scenario base = test_qale_hardening.Scenario (tenant A: v1 retired, v2 active; tenant B: v1 active)."""
import copy
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
import institution_adapter as adp  # noqa: E402
import qale  # noqa: E402
import sim  # noqa: E402
import strategy as strat  # noqa: E402
import test_qale_hardening as th  # noqa: E402

ACT, SUB = sim.ACT, sim.SUB
P1 = th.P1
NL = chr(10)
_PEND = {}


def pending_base():
    """Fresh platform: A and B each have v1 PENDING_REVIEW (not approved); S has a mapping only (strategy tests)."""
    if "dir" not in _PEND:
        d = tempfile.mkdtemp(prefix="qv112base")
        _PEND["dir"] = d
        root = os.path.join(d, "p")
        p, c = sim.platform(root, sim.POLICY, ("A", "B", "S"))
        for t in ("A", "B", "S"):
            p.register_source_mapping(c[t], t, sim.SCHEMAS["A" if t == "S" else t])
        for t in ("A", "B"):
            sim.source_batch(p, c, t, "b1", sim.gen(t, 300, 1, 5, sim.INSTITUTIONS[t]))
            sim.source_batch(p, c, t, "b2", sim.gen(t, 300, 2, 5, sim.INSTITUTIONS[t]))
            r = p.request_training(c[t], t, ["b1", "b2"], "initial", "t", P1)
            assert r["status"] == "PENDING_REVIEW", r
    return os.path.join(_PEND["dir"], "p")


def tearDownModule():
    shutil.rmtree(_PEND.pop("dir", ""), ignore_errors=True)
    th.tearDownModule()


class Pending(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qv112")
        self.root = os.path.join(self.tmp, "p")
        shutil.copytree(pending_base(), self.root)
        self.p = qale.Platform(self.root, sim.POLICY, nonce=sim.NONCE)
        self.c = sim.contexts(self.p)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def td(self, t, *a):
        return Path(self.root, "tenants", t, *a)

    def reg(self, t):
        return json.loads(self.td(t, "registry.json").read_text(encoding="utf-8"))

    def save_reg(self, t, reg):
        self.td(t, "registry.json").write_text(qale.canon(reg) + NL, encoding="utf-8")


# =============================================================================================================================================
class A01MappingLeakage(Pending):
    def mapping(self, **fields):
        m = copy.deepcopy(sim.SCHEMAS["A"])
        m["schema_id"] = "leak-test"
        for k in [k for k, v in m["fields"].items() if v["canonical"] == ACT]:
            del m["fields"][k]
        m["fields"].update(fields)
        return m

    def field(self, canonical=ACT):
        return {"canonical": canonical, "definition": "ACTIVE_DAYS_BEFORE_PREDICTION", "unit": "days", "available_at_prediction": True}

    def test_label_final_result_outcome_maturity_and_future_named_fields_are_refused(self):
        for name in ("final_result", "outcome_flag", "withdrawn_by_day_100", "dropout_status", "label_known", "grade_final", "post_term_activity", "pass_fail"):
            with self.assertRaises(qale.Refused) as cm:
                self.p.register_source_mapping(self.c["A"], "A", self.mapping(**{name: self.field()}))
            self.assertIn("mapping_refused:feature_field_suggests_outcome_or_future_information", str(cm.exception), name)

    def test_the_label_timestamp_and_maturity_columns_cannot_be_features(self):
        m = sim.SCHEMAS["A"]
        for col in (m["label_field"], m["label_observed_field"], m["label_mature_field"], m["features_as_of_field"], m["id_field"], m["period_field"]):
            with self.assertRaises(qale.Refused):
                self.p.register_source_mapping(self.c["A"], "A", self.mapping(**{col: self.field()}))

    def test_structural_columns_must_be_distinct(self):
        m = self.mapping()
        m["label_observed_field"] = m["features_as_of_field"]
        with self.assertRaises(qale.Refused) as cm:
            self.p.register_source_mapping(self.c["A"], "A", m)
        self.assertIn("structural_fields_must_be_distinct", str(cm.exception))

    def test_the_legitimate_fictional_schemas_still_register(self):
        for t in ("A", "B", "C"):
            adp.validate_mapping(sim.SCHEMAS[t])
        self.assertIsNone(adp.leak_reason("days_active_vle"))
        self.assertEqual(adp.leak_reason("exam_Result"), "result")


class A02ApprovalNeedsAVerifiedDecision(Pending):
    def decision_path(self):
        v = self.reg("A")["versions"][0]
        return self.td("A", "evaluations", v["cohort_sha256"] + ".json"), v

    def approve(self):
        return self.p.review(self.c["A"], "A", "v1", "APPROVE", "simulated")

    def test_an_intact_decision_allows_approval_and_status_follows_the_registry(self):
        self.assertEqual(self.p.training_status(self.c["A"], "A", "tr-001")["status"], "PENDING_REVIEW")
        self.approve()
        view = self.p.training_status(self.c["A"], "A", "tr-001")
        self.assertEqual((view["status"], view["candidate_state"]), ("COMPLETED", "ACTIVE"))

    def test_missing_altered_or_corrupt_decisions_block_approval_and_nothing_is_activated(self):
        path, v = self.decision_path()
        raw = path.read_bytes()
        for label, mutate in (("missing", lambda: path.unlink()),
                              ("altered", lambda: path.write_text(qale.canon(dict(json.loads(raw), candidate="v9")) + NL, encoding="utf-8")),
                              ("corrupt", lambda: path.write_bytes(b"{not json"))):
            mutate()
            with self.assertRaises(qale.Refused) as cm:
                self.approve()
            self.assertTrue(str(cm.exception).startswith("evaluation_decision_unverified:"), (label, str(cm.exception)))
            self.assertIsNone(self.reg("A")["active"])
            path.write_bytes(raw)

    def test_a_consistently_rewritten_decision_with_other_metrics_is_still_refused(self):
        path, v = self.decision_path()
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["candidate_metrics"]["average_precision"] = 0.99  # attacker also recomputes the decision hash and the registry reference
        doc["decision_sha256"] = qale.sha({k: x for k, x in doc.items() if k != "decision_sha256"})
        path.write_text(qale.canon(doc) + NL, encoding="utf-8")
        reg = self.reg("A")
        reg["versions"][0]["evaluation_decision_sha256"] = doc["decision_sha256"]
        self.save_reg("A", reg)
        with self.assertRaises(qale.Refused) as cm:
            self.approve()
        self.assertTrue(str(cm.exception).startswith("evaluation_decision_unverified:"), str(cm.exception))
        self.assertIsNone(self.reg("A")["active"])

    def test_a_reservation_that_is_not_completed_for_this_decision_blocks_approval(self):
        path, v = self.decision_path()
        res = self.td("A", "evaluations", v["cohort_sha256"] + ".reservation.json")
        doc = json.loads(res.read_text(encoding="utf-8"))
        doc["status"] = "RESERVED"
        doc["reservation_sha256"] = qale.sha({k: x for k, x in doc.items() if k != "reservation_sha256"})
        res.write_text(qale.canon(doc) + NL, encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            self.approve()
        self.assertIn("evaluation_reservation_not_completed", str(cm.exception))


class A03RightsFailClosed(th.Scenario):
    def edit_batches(self, fn):
        p = self.td("B", "batches.json")
        doc = json.loads(p.read_text(encoding="utf-8"))
        fn(doc)
        p.write_text(qale.canon(doc) + NL, encoding="utf-8")

    def test_expired_rights_make_the_model_unavailable_and_block_new_training(self):
        self.edit_batches(lambda d: d["batches"]["b1"]["rights"].update(expires_tick=100))
        with self.assertRaises(qale.Refused) as cm:
            self.p.request_training(self.c["B"], "B", ["b1", "b2"], "retraining", "t", th.P2)
        self.assertEqual(str(cm.exception), "dataset_rights_clock_missing")  # an expiring right without a platform clock fails closed
        self.p.set_tick(50)
        self.assertEqual(self.p.model_availability(self.c["B"], "B")["state"], "ACTIVE")  # not expired yet
        self.p.set_tick(100)
        out = self.p.predict(self.c["B"], "B", [{ACT: 3, SUB: 1}])
        self.assertEqual((out["state"], out["predictions"]), ("MODEL_UNAVAILABLE", []))
        self.assertIn("model_rights_unverifiable:rights_expired", out["reason"])
        with self.assertRaises(qale.Refused) as cm:
            self.p.request_training(self.c["B"], "B", ["b1", "b2"], "retraining", "t", th.P2)
        self.assertEqual(str(cm.exception), "dataset_rights_expired")

    def test_the_clock_never_runs_backwards(self):
        self.p.set_tick(10)
        with self.assertRaises(qale.Refused):
            self.p.set_tick(9)

    def test_missing_or_corrupt_rights_evidence_fails_closed(self):
        self.edit_batches(lambda d: d["batches"]["b1"].pop("rights"))
        out = self.p.predict(self.c["B"], "B", [{ACT: 3, SUB: 1}])
        self.assertEqual(out["state"], "MODEL_UNAVAILABLE")
        self.assertIn("rights_missing_or_corrupt", out["reason"])
        self.assertEqual(self.p.dataset_readiness(self.c["B"], "B", "b1")["blocking_reasons"].count("dataset_rights_unverifiable"), 1)
        self.td("B", "batches.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            self.p.dataset_readiness(self.c["B"], "B", "b1")
        self.assertEqual(str(cm.exception), "store_corrupt:batches.json")
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "ACTIVE")  # the other tenant is unaffected

    def test_invalid_expiry_is_refused_at_ingestion(self):
        for bad in (-1, "x", True, 1.5):
            with self.assertRaises(qale.Refused):
                self.p.ingest(self.c["B"], "B", "bx", [], rights_expires_tick=bad)


class A04SafeWrites(Pending):
    def test_writes_use_unique_temporary_names_and_leave_no_temporary_files(self):
        self.p.set_tick(5)
        self.p.set_tick(6)
        names = [f for _r, _d, fs in os.walk(self.root) for f in fs]
        self.assertFalse([n for n in names if n.endswith(".tmp")])

    def test_a_link_at_the_destination_is_refused_not_followed(self):
        target = os.path.join(self.tmp, "victim.txt")
        Path(target).write_text("untouched", encoding="utf-8")
        dest = os.path.join(self.root, "clock.json")
        try:
            os.symlink(target, dest)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a symbolic link here")
        with self.assertRaises(qale.Denied) as cm:
            self.p.set_tick(7)
        self.assertEqual(str(cm.exception), "write_target_is_a_link")
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "untouched")

    def test_link_refusal_happens_before_any_read_of_the_redirected_store(self):
        """v1.13 (Linux finding): a clock.json that is a link to a non-JSON file used to fail on the READ with clock_corrupt before the link refusal was reached.
        Simulated here with a patched link predicate so that it also runs where symbolic links cannot be created. Contract: write -> Denied('write_target_is_a_link');
        read -> Denied('store_path_is_a_link'); the target bytes are never read or changed."""
        dest = os.path.join(self.root, "clock.json")
        Path(dest).write_text("untouched", encoding="utf-8")  # not valid clock JSON: a read-first implementation would raise clock_corrupt
        real = qale._is_link
        qale._is_link = lambda p: os.path.abspath(p) == os.path.abspath(dest) or real(p)
        try:
            with self.assertRaises(qale.Denied) as cm:
                self.p.set_tick(7)
            self.assertEqual(str(cm.exception), "write_target_is_a_link")
            with self.assertRaises(qale.Denied) as cm:
                self.p._tick()
            self.assertEqual(str(cm.exception), "store_path_is_a_link")
        finally:
            qale._is_link = real
        self.assertEqual(Path(dest).read_text(encoding="utf-8"), "untouched")

    def test_a_pre_planted_predictable_temp_name_is_irrelevant(self):
        target = os.path.join(self.tmp, "victim2.txt")
        Path(target).write_text("untouched", encoding="utf-8")
        try:
            os.symlink(target, os.path.join(self.root, "clock.json.tmp"))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a symbolic link here")
        self.p.set_tick(8)
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "untouched")

    def test_the_audit_log_cannot_be_a_link(self):
        target = os.path.join(self.tmp, "victim3.txt")
        Path(target).write_text("untouched", encoding="utf-8")
        log = os.path.join(self.root, "platform-audit.jsonl")
        if os.path.exists(log):
            os.remove(log)
        try:
            os.symlink(target, log)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a symbolic link here")
        with self.assertRaises(qale.Denied):
            self.p._audit({"event": "X"})
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "untouched")


class A05SingleActiveAndLifecycleSync(th.Scenario):
    def test_registry_with_two_active_models_is_refused(self):
        reg = self.reg("A")
        for v in reg["versions"]:
            v["state"] = "ACTIVE"
        self.td("A", "registry.json").write_text(qale.canon(reg) + NL, encoding="utf-8")
        with self.assertRaises(qale.Denied) as cm:
            self.p.review(self.c["platform:A"], "A", "v2", "REJECT", "")
        self.assertEqual(str(cm.exception), "registry_invariant_violated")

    def test_a_second_rollback_of_the_same_revoked_version_is_stale(self):
        self.p.revoke_dataset(self.c["platform:A"], "A", "b3", "DATA_QUALITY_RECALL")
        self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertEqual(self.reg("A")["active"], "v1")
        with self.assertRaises(qale.Refused) as cm:
            self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertEqual(str(cm.exception), "stale_rollback")
        self.assertEqual([v["state"] for v in self.reg("A")["versions"]].count("ACTIVE"), 1)

    def test_a_rollback_cannot_restore_a_revoked_version(self):
        self.p.revoke_dataset(self.c["platform:A"], "A", "b1", "RIGHTS_WITHDRAWN")
        with self.assertRaises(qale.Refused):
            self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertEqual(self.reg("A")["active"], "v2")  # v2 does not depend on the revoked batch; v1 stays unrestorable
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "ACTIVE")

    def test_request_status_follows_activation_retirement_and_revocation(self):
        s = {r: self.p.training_status(self.c["A"], "A", r) for r in ("tr-001", "tr-002")}
        self.assertEqual((s["tr-001"]["status"], s["tr-001"]["candidate_state"]), ("COMPLETED", "RETIRED"))
        self.assertEqual((s["tr-002"]["status"], s["tr-002"]["candidate_state"]), ("COMPLETED", "ACTIVE"))
        self.p.revoke_dataset(self.c["platform:A"], "A", "b3", "DATA_QUALITY_RECALL")
        s2 = self.p.training_status(self.c["A"], "A", "tr-002")
        self.assertEqual((s2["status"], s2["candidate_state"]), ("REVOKED_DATA", "REVOKED_DATA"))
        self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertEqual(self.p.training_status(self.c["A"], "A", "tr-001")["candidate_state"], "ACTIVE")


class A05StaleCandidate(Pending):
    def test_a_candidate_compared_with_a_model_that_is_no_longer_active_cannot_be_approved(self):
        reg = self.reg("A")
        reg["versions"][0]["previous_version"] = "v0"  # trained against a model that is not the active one (none is active)
        self.save_reg("A", reg)
        with self.assertRaises(qale.Refused) as cm:
            self.p.review(self.c["A"], "A", "v1", "APPROVE", "simulated")
        self.assertEqual(str(cm.exception), "candidate_is_stale")


class A06LateOutcomes(Pending):
    def setUp(self):
        super().setUp()
        recs = sim.stamp(self.p, self.c, "A", sim.gen("A", 160, 3, 9, sim.INSTITUTIONS["A"], unlabelled=1.0))
        self.p.ingest(self.c["A"], "A", "b3", recs)
        self.rids = [r["record_id"] for r in recs]
        self.stored = self.td("A", "records.jsonl").read_bytes()

    def outcome(self, i, version=1, label=1, **kw):
        o = {"tenant_id": "A", "record_id": self.rids[i], "version": version, "status": "VALID", "label": label, "label_source": "observed_outcome",
             "label_observed_tick": sim.tick(3, "label"), "label_mature": True}
        o.update(kw)
        return o

    def effective(self):
        d = self.p._scope(self.c["A"], "A")
        return {r["record_id"]: r for r in self.p._with_outcomes(d, "A", self.p._records(d, "A"))}

    def test_a_late_outcome_for_a_previously_unlabelled_record_is_accepted_and_the_snapshot_is_never_rewritten(self):
        self.assertEqual(sum(1 for r in self.effective().values() if r["batch_id"] == "b3" and r["label"] is not None), 0)
        out = self.p.ingest_outcomes(self.c["A"], "A", "o1", [self.outcome(i, label=i % 2) for i in range(80)])
        self.assertEqual((out["accepted"], out["rejected"]), (80, {}))
        self.assertEqual(sum(1 for r in self.effective().values() if r["batch_id"] == "b3" and r["label"] is not None), 80)
        self.assertEqual(self.td("A", "records.jsonl").read_bytes(), self.stored)  # immutable feature snapshots

    def test_idempotent_redelivery_conflicts_corrections_and_revocation(self):
        o = self.outcome(0)
        self.p.ingest_outcomes(self.c["A"], "A", "o1", [o])
        again = self.p.ingest_outcomes(self.c["A"], "A", "o1", [o])
        self.assertEqual((again["accepted"], again["duplicate_identical"]), (0, 1))
        conflict = self.p.ingest_outcomes(self.c["A"], "A", "o2", [dict(o, label=0)])
        self.assertEqual(conflict["rejected"], {"conflicting_outcome_version": 1})
        gap = self.p.ingest_outcomes(self.c["A"], "A", "o3", [self.outcome(0, version=3)])
        self.assertEqual(gap["rejected"], {"outcome_version_gap": 1})
        fixed = self.p.ingest_outcomes(self.c["A"], "A", "o4", [self.outcome(0, version=2, label=0)])
        self.assertEqual(fixed["accepted"], 1)
        eff = self.effective()
        self.assertEqual((eff[self.rids[0]]["label"], eff[self.rids[0]]["outcome_version"]), (0, 2))
        rev = {"tenant_id": "A", "record_id": self.rids[0], "version": 3, "status": "REVOKED", "label": None, "label_source": None, "label_observed_tick": None, "label_mature": None}
        self.assertEqual(self.p.ingest_outcomes(self.c["A"], "A", "o5", [rev])["accepted"], 1)
        self.assertIsNone(self.effective()[self.rids[0]]["label"])

    def test_temporal_join_labels_must_be_observed_mature_and_after_the_snapshot(self):
        bad = [self.outcome(1, label_observed_tick=sim.tick(3, "features")), self.outcome(2, label_source="model_prediction"), self.outcome(3, label_mature=False),
               self.outcome(4, label=2), self.outcome(5, record_id="A-unknown")]
        out = self.p.ingest_outcomes(self.c["A"], "A", "o1", bad)
        self.assertEqual(out["accepted"], 0)
        self.assertEqual(out["rejected"], {"label_not_after_prediction": 1, "label_not_observed_outcome": 1, "label_not_mature": 1, "label_invalid": 1, "snapshot_unknown_or_purged": 1})

    def test_only_the_requester_of_the_same_tenant_may_deliver_outcomes(self):
        with self.assertRaises(qale.Denied):
            self.p.ingest_outcomes(self.c["platform:A"], "A", "o1", [self.outcome(0)])  # reviewer role cannot deliver data
        with self.assertRaises(qale.Denied):
            self.p.ingest_outcomes(self.c["B"], "A", "o1", [self.outcome(0)])
        with self.assertRaises(qale.Denied):
            self.p.ingest_outcomes(self.c["A"], "A", "o1", [dict(self.outcome(0), tenant_id="B")])

    def test_a_tampered_outcome_ledger_is_detected(self):
        self.p.ingest_outcomes(self.c["A"], "A", "o1", [self.outcome(0)])
        path = self.td("A", "outcomes.jsonl")
        path.write_text(path.read_text(encoding="utf-8").replace('"label":1', '"label":0'), encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            self.p.dataset_readiness(self.c["A"], "A", "b3")
        self.assertEqual(str(cm.exception), "outcome_store_altered")

    def test_concurrent_identical_deliveries_store_exactly_one_copy(self):
        res = []

        def go():
            res.append(self.p.ingest_outcomes(self.c["A"], "A", "o1", [self.outcome(7)]))
        ts = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(r["accepted"] for r in res), 1)
        self.assertEqual(sum(r["duplicate_identical"] for r in res), 5)

    def test_a_revoked_snapshot_batch_accepts_no_outcomes(self):
        self.p.revoke_dataset(self.c["platform:A"], "A", "b3", "RIGHTS_WITHDRAWN")
        out = self.p.ingest_outcomes(self.c["A"], "A", "o1", [self.outcome(0)])
        self.assertEqual(out["rejected"], {"snapshot_batch_revoked": 1})

    def test_outcome_labels_feed_training_eligibility_through_the_temporal_join(self):
        self.p.ingest_outcomes(self.c["A"], "A", "o1", [self.outcome(i, label=i % 2) for i in range(160)])
        rows, _ = self.p._usable_rows(self.p._scope(self.c["A"], "A"), "A", ["b3"])
        self.assertEqual(sum(1 for r in rows if r["label"] is not None), 160)
        self.assertTrue(all("outcome_sha256" in r for r in rows))
        self.assertEqual(self.p.dataset_readiness(self.c["A"], "A", "b3")["records"], 160)


class A07FrozenPolicy(Pending):
    def test_a_different_policy_against_the_same_root_is_refused_and_the_same_one_reopens(self):
        self.assertTrue(Path(self.root, "policy-evidence.json").exists())
        qale.Platform(self.root, sim.POLICY, nonce=sim.NONCE)
        other = dict(sim.POLICY, min_labelled=sim.POLICY["min_labelled"] + 1)
        with self.assertRaises(qale.Refused) as cm:
            qale.Platform(self.root, other, nonce=sim.NONCE)
        self.assertEqual(str(cm.exception), "policy_differs_from_frozen_evidence")

    def test_the_policy_hash_is_part_of_every_candidate_and_decision(self):
        v = self.reg("A")["versions"][0]
        ev_doc = json.loads(Path(self.root, "policy-evidence.json").read_text(encoding="utf-8"))
        self.assertEqual(v["policy_sha256"], ev_doc["policy_sha256"])
        dec = json.loads(self.td("A", "evaluations", v["cohort_sha256"] + ".json").read_text(encoding="utf-8"))
        self.assertEqual(dec["policy_sha256"], ev_doc["policy_sha256"])
        self.assertIn("NOT_PRODUCTION_THRESHOLDS", ev_doc["values_origin"])
        self.assertEqual(set(ev_doc["policy"]), qale.POLICY_KEYS)

    def test_tampered_policy_evidence_is_detected(self):
        Path(self.root, "policy-evidence.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            qale.Platform(self.root, sim.POLICY, nonce=sim.NONCE)
        self.assertEqual(str(cm.exception), "policy_evidence_corrupt")


class A09ConsistentAvailability(th.Scenario):
    def test_every_integrity_failure_gives_one_consistent_model_unavailable_answer(self):
        path = self.td("B", "models", "v1.json")
        path.write_bytes(path.read_bytes() + b" ")
        av, pr = self.p.model_availability(self.c["B"], "B"), self.p.predict(self.c["B"], "B", [{ACT: 3, SUB: 1}])
        self.assertEqual((av["state"], pr["state"], pr["available"], pr["predictions"], pr["model_version"]), ("MODEL_UNAVAILABLE", "MODEL_UNAVAILABLE", False, [], None))
        self.assertEqual(av["reason"], pr["reason"])
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "ACTIVE")  # tenant isolation: A still serves
        self.assertIn("ACTIVE_MODEL_UNVERIFIABLE", Path(self.root, "platform-audit.jsonl").read_text(encoding="utf-8"))


# =============================================================================================================================================
class Strategies(unittest.TestCase):
    """Phase 4: controlled A/B/C/D strategy selection for a tenant (synthetic data only)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="qstrat")
        root = os.path.join(cls.tmp, "p")
        shutil.copytree(pending_base(), root)
        cls.p = qale.Platform(root, sim.POLICY, nonce=sim.NONCE)
        cls.c = sim.contexts(cls.p)
        cls.root = root
        cls.desc = {"baseline_id": "pub-synth", "origin": "SYNTHETIC_STAND_IN_FOR_PUBLIC_DATASET", "registry_version": adp.REGISTRY_VERSION,
                    "definitions": {f: adp.CANONICAL[f]["definition"] for f in adp.CANONICAL}, "units": {f: adp.CANONICAL[f]["unit"] for f in adp.CANONICAL},
                    "observed_outcome_labels": True, "target_definition": strat.TARGET_DEFINITION, "target_positive_class": 1}
        rows = [{"learner_key": "PUB-%d" % i, "features": r["features"], "label": r["label"]} for i, r in enumerate(sim.gen("PUBLIC", 700, 0, 5, sim.SURROGATE))]
        cls.rows = rows
        cls.p.register_public_baseline(cls.desc, rows)
        sim.SCHEMAS.setdefault("S", sim.SCHEMAS["A"])
        sim._SRC.setdefault("S", sim._SRC["A"])
        sim.source_batch(cls.p, cls.c, "S", "b1", sim.gen("S", 300, 1, 5, sim.INSTITUTIONS["A"]))
        sim.source_batch(cls.p, cls.c, "S", "b2", sim.gen("S", 300, 2, 5, sim.INSTITUTIONS["A"]))
        cls.seen = {}
        cls.real = strat.compare

        def spy(dev, *a, **k):
            cls.seen["dev"] = list(dev)
            return cls.real(dev, *a, **k)
        strat.compare = spy
        try:
            cls.r = cls.p.request_strategy_selection(cls.c["S"], "S", ["b1", "b2"], "initial", "t", P1, "pub-synth")
        finally:
            strat.compare = cls.real

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def reg(self):
        return json.loads(Path(self.root, "tenants", "S", "registry.json").read_text(encoding="utf-8"))

    def test_all_four_strategies_are_compared_on_development_data_and_one_candidate_waits_for_human_review(self):
        self.assertIn(self.r["status"], ("PENDING_REVIEW", "REJECTED"))
        v = self.reg()["versions"][0]
        self.assertEqual(set(v["strategy_comparison"]), set(strat.STRATEGIES))
        for name, e in v["strategy_comparison"].items():
            self.assertEqual(e["status"], "FITTED_DEVELOPMENT_ONLY", name)
        self.assertIn(v["pooling_assessment"]["claim"], ("HELPED", "HURT", "NOT_SHOWN"))
        self.assertIn(v["state"], ("PENDING_REVIEW", "REJECTED"))
        self.assertIsNone(self.reg()["active"])  # never activated automatically
        self.assertEqual(self.p.model_availability(self.c["S"], "S")["state"], "MODEL_UNAVAILABLE")

    def test_selection_uses_only_development_rows_of_this_tenant(self):
        dev = self.seen["dev"]
        self.assertTrue(dev)
        self.assertTrue(all(r["label_observed_tick"] <= P1["dev_cutoff"] and r["tenant_id"] == "S" for r in dev))
        self.assertFalse(any(r["learner_key"].startswith(("A-", "B-", "PUB-")) for r in dev))  # cross-tenant learning disabled

    def test_the_selected_candidate_carries_strategy_and_public_baseline_provenance_and_the_decision_records_them(self):
        v = self.reg()["versions"][0]
        prov = json.loads(Path(self.root, "tenants", "S", "models", v["version"] + ".json").read_text(encoding="utf-8"))["provenance"]
        self.assertEqual(prov["strategy"], v["strategy"])
        self.assertEqual(prov["public_baseline_id"], "pub-synth")
        dec = json.loads(Path(self.root, "tenants", "S", "evaluations", v["cohort_sha256"] + ".json").read_text(encoding="utf-8"))
        self.assertEqual(dec["strategy"], v["strategy"])
        self.assertTrue(dec["candidate_metrics"]["n"] > 0)  # evaluated once on the independent temporal cohort

    def test_incompatible_baselines_disable_a_c_and_d_but_never_b(self):
        bad = dict(self.desc, baseline_id="pub-bad", definitions=dict(self.desc["definitions"], **{ACT: "VENDOR_ENGAGEMENT_SCORE"}))
        self.p.register_public_baseline(bad, self.rows)
        out = strat.compare(self.seen["dev"], self.rows, bad, sim.POLICY, list(qale.FEATURES), lambda r: qale._h("fold", "S", r["learner_key"]) % sim.POLICY["k_folds"], sim.POLICY["seed"])
        for name in ("A_PUBLIC_BASELINE_TRANSFER", "C_PUBLIC_PLUS_INSTITUTION", "D_RECALIBRATED_PUBLIC_BASELINE"):
            self.assertTrue(out["strategies"][name]["status"].startswith("NOT_COMPATIBLE:definition_or_unit_mismatch"), name)
        self.assertEqual(out["strategies"]["B_INSTITUTION_ONLY"]["status"], "FITTED_DEVELOPMENT_ONLY")
        self.assertEqual(out["pooling"]["claim"], "NOT_SHOWN")  # pooling is never assumed to help

    def test_public_baseline_registration_rules(self):
        with self.assertRaises(qale.Refused):  # immutable
            self.p.register_public_baseline(self.desc, self.rows[:-1])
        tenant_marker = [dict(self.rows[0], learner_key="A-L1-1")]
        with self.assertRaises(strat.Refused) as cm:
            self.p.register_public_baseline(dict(self.desc, baseline_id="pub-x"), tenant_marker)
        self.assertIn("public_baseline_row_invalid", str(cm.exception))
        with self.assertRaises(strat.Refused):
            self.p.register_public_baseline(dict(self.desc, baseline_id="pub-y", origin="OULAD_REAL"), self.rows)  # a real public dataset needs its own rights decision
        with self.assertRaises(qale.Refused):
            self.p.request_strategy_selection(self.c["S"], "S", ["b1", "b2"], "initial", "t", P1, "no-such-baseline")

    def test_the_strategy_request_is_a_requester_action_for_the_authenticated_tenant_only(self):
        with self.assertRaises(qale.Denied):
            self.p.request_strategy_selection(self.c["platform:S"], "S", ["b1", "b2"], "initial", "t", P1, "pub-synth")
        with self.assertRaises(qale.Denied):
            self.p.request_strategy_selection(self.c["A"], "S", ["b1", "b2"], "initial", "t", P1, "pub-synth")

    def test_the_same_evaluation_window_cannot_be_reused_by_a_second_strategy_request(self):
        r = self.p.request_strategy_selection(self.c["S"], "S", ["b1", "b2"], "initial", "t2", P1, "pub-synth")
        self.assertIn(r["status"], ("REFUSED_EVALUATION_REUSE", "REFUSED_NOT_ELIGIBLE"))

    def test_approval_is_a_separate_human_step_and_followed_by_the_normal_lifecycle(self):
        v = self.reg()["versions"][0]
        if v["state"] != "PENDING_REVIEW":
            self.skipTest("candidate rejected on its merits")
        self.p.review(self.c["S"], "S", v["version"], "APPROVE", "simulated")
        self.assertEqual(self.p.model_availability(self.c["S"], "S")["state"], "ACTIVE")
        self.assertEqual(self.p.training_status(self.c["S"], "S", "tr-001")["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
