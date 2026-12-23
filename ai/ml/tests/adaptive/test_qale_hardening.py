"""v1.10 hardening regressions for the independent QA findings QA-19-01..05 plus the new QALE components (institutional adapter / compatibility registry,
authorization revocation, retention). Each QA-19 finding was first reproduced on the unchanged v1.9 code (verification/l2/repro_v19_defects.py).
All data is synthetic, every approval is SIMULATED. Link tests use symbolic links or Windows junctions and are skipped only if neither can be created."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
import institution_adapter as adp  # noqa: E402
import qale  # noqa: E402
import sim  # noqa: E402

ACT, SUB = sim.ACT, sim.SUB
P1 = {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290}
P2 = {"dev_cutoff": 390, "eval_from": 400, "eval_to": 490}
_BASE = {}


def build_scenario(root, tenants=("A", "B")):
    """A: v1 (b1 dev, b2 evaluation) approved, then v2 (b3 dev, b4 evaluation, shifted outcome relation) approved. B: v1 approved."""
    p, c = sim.platform(root, sim.POLICY, tenants)
    for t in tenants:
        p.register_source_mapping(c[t], t, sim.SCHEMAS[t])
        sim.source_batch(p, c, t, "b1", sim.gen(t, 300, 1, 5, sim.INSTITUTIONS[t]))
        sim.source_batch(p, c, t, "b2", sim.gen(t, 300, 2, 5, sim.INSTITUTIONS[t]))
        r = p.request_training(c[t], t, ["b1", "b2"], "initial", "t", P1)
        assert r["status"] == "PENDING_REVIEW", r
        p.review(c[t], t, "v1", "APPROVE", "simulated")
    sim.source_batch(p, c, "A", "b3", sim.gen("A", 600, 3, 5, sim.A_SHIFTED))
    sim.source_batch(p, c, "A", "b4", sim.gen("A", 600, 4, 5, sim.A_SHIFTED))
    r = p.request_training(c["A"], "A", ["b3", "b4"], "retraining", "t", P2)
    assert r["status"] == "PENDING_REVIEW", r
    p.review(c["A"], "A", "v2", "APPROVE", "simulated")
    return p, c


def base():
    if "dir" not in _BASE:
        _BASE["dir"] = tempfile.mkdtemp(prefix="qhbase")
        build_scenario(os.path.join(_BASE["dir"], "p"))
    return os.path.join(_BASE["dir"], "p")


def tearDownModule():
    shutil.rmtree(_BASE.pop("dir", ""), ignore_errors=True)  # forget the path too: another module may still ask for the base


def link(path, target):
    try:
        os.symlink(target, path, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            raise unittest.SkipTest("cannot create a symbolic link here")
        r = subprocess.run(["cmd", "/c", "mklink", "/J", path, target], capture_output=True)
        if r.returncode != 0:
            raise unittest.SkipTest("cannot create a junction here")


def unlink(path):
    """Removes a symbolic link or junction without touching its target (os.unlink handles both on Windows and POSIX)."""
    try:
        os.unlink(path)
    except OSError:
        pass


class Scenario(unittest.TestCase):
    """A private copy of the prepared scenario for every test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qhcopy")
        self.root = os.path.join(self.tmp, "p")
        shutil.copytree(base(), self.root)
        self.p = qale.Platform(self.root, sim.POLICY, nonce=sim.NONCE)
        self.c = sim.contexts(self.p)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def td(self, t, *a):
        return Path(self.root, "tenants", t, *a)

    def audit(self):
        f = Path(self.root, "platform-audit.jsonl")
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def reg(self, t):
        return json.loads(self.td(t, "registry.json").read_text(encoding="utf-8"))

    def late(self, n=400):
        sim.source_batch(self.p, self.c, "A", "b5", sim.gen("A", n, 3, 6, sim.A_SHIFTED, start=1000))


# =============================================================================================================================================
class QA1901TenantIsolation(Scenario):
    def test_a_tenant_directory_that_is_a_link_to_another_tenant_is_denied(self):
        shutil.rmtree(self.td("A"))
        link(str(self.td("A")), str(self.td("B")))
        self.addCleanup(unlink, str(self.td("A")))
        for op in (lambda: self.p.dataset_readiness(self.c["A"], "A", "b1"), lambda: self.p.model_availability(self.c["A"], "A"), lambda: self.p.predict(self.c["A"], "A", []),
                   lambda: self.p.lifecycle_events(self.c["A"], "A")):
            with self.assertRaises(qale.Denied) as cm:
                op()
            self.assertEqual(str(cm.exception), "tenant_dir_is_a_link_or_escapes")
        self.assertIn("TENANT_DIR_LINK_OR_ESCAPE_DENIED", self.audit())
        self.assertEqual(self.p.model_availability(self.c["B"], "B")["state"], "ACTIVE")  # the victim is untouched

    def test_a_copy_of_another_tenants_directory_is_denied_by_its_identity_file(self):
        shutil.rmtree(self.td("A"))
        shutil.copytree(self.td("B"), self.td("A"))
        with self.assertRaises(qale.Denied) as cm:
            self.p.dataset_readiness(self.c["A"], "A", "b1")
        self.assertEqual(str(cm.exception), "tenant_identity_mismatch")

    def test_a_tenant_directory_without_identity_is_denied(self):
        os.remove(self.td("A", "tenant.json"))
        with self.assertRaises(qale.Denied) as cm:
            self.p.model_availability(self.c["A"], "A")
        self.assertEqual(str(cm.exception), "tenant_identity_missing")

    def test_a_link_inside_a_tenant_directory_is_denied(self):
        shutil.rmtree(self.td("A", "models"))
        link(str(self.td("A", "models")), str(self.td("B", "models")))
        self.addCleanup(unlink, str(self.td("A", "models")))
        with self.assertRaises(qale.Denied) as cm:
            self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])
        self.assertEqual(str(cm.exception), "link_inside_tenant_dir")
        self.assertIn("LINK_INSIDE_TENANT_DIR_DENIED", self.audit())

    def test_the_tenants_directory_itself_cannot_be_a_link(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        shutil.move(os.path.join(self.root, "tenants"), elsewhere)
        link(os.path.join(self.root, "tenants"), elsewhere)
        self.addCleanup(unlink, os.path.join(self.root, "tenants"))
        with self.assertRaises(qale.Denied):
            self.p.model_availability(self.c["A"], "A")

    def test_every_operation_denies_a_tenant_mismatch_and_audits_it(self):
        a, b, pa = self.c["A"], "B", self.c["platform:A"]
        ops = [lambda: self.p.ingest(a, b, "bx", []), lambda: self.p.ingest_source(a, b, "bx", "inst-b-lms", 1, []), lambda: self.p.register_source_mapping(a, b, sim.SCHEMAS["B"]),
               lambda: self.p.dataset_readiness(a, b, "b1"), lambda: self.p.tenant_readiness(a, b), lambda: self.p.model_availability(a, b),
               lambda: self.p.request_training(a, b, ["b1"], "initial", "t", P1), lambda: self.p.training_status(a, b, "tr-001"), lambda: self.p.model_version(a, b, "v1"),
               lambda: self.p.verify_provenance(a, b, "v1"), lambda: self.p.review(a, b, "v1", "APPROVE", ""), lambda: self.p.predict(a, b, []),
               lambda: self.p.lifecycle_events(a, b), lambda: self.p.monitor_drift(a, b), lambda: self.p.eligibility(a, b, "initial"), lambda: self.p.verify_events(a, b),
               lambda: self.p.revoke_dataset(pa, b, "b1", "RIGHTS_WITHDRAWN"), lambda: self.p.apply_retention(pa, b, sim.RETENTION, 700)]
        before = self.audit().count("TENANT_MISMATCH_DENIED")
        for op in ops:
            with self.assertRaises(qale.Denied):
                op()
        self.assertEqual(self.audit().count("TENANT_MISMATCH_DENIED") - before, len(ops))
        self.assertEqual(self.p.model_availability(self.c["B"], "B")["model_version"], "v1")

    def test_the_authenticated_context_cannot_be_forged_or_replaced_by_request_input(self):
        forged = qale.TenantContext("B", "B:staff", ("institution_reviewer",), "x", object())
        for bad in ("B", "A", {"tenant": "B"}, None, forged):
            with self.assertRaises(qale.Denied):
                self.p.model_availability(bad, "B")
        with self.assertRaises(qale.Denied):
            self.p.authenticate("not-a-token")
        with self.assertRaises(qale.Denied):
            self.p.authenticate(self.p.issue_credential("B", "B:staff", ("institution_requester", "institution_reviewer"))[:-1] + "0")
        other = qale.Platform(os.path.join(self.tmp, "other"), sim.POLICY, nonce="another-root")
        other.register_tenant("B")
        with self.assertRaises(qale.Denied):  # a context issued by another platform instance is worthless here
            self.p.model_availability(sim.contexts(other)["B"], "B")
        with self.assertRaises(qale.Denied):  # unknown tenants are not registered
            self.p.model_availability(qale.TenantContext("Z", "Z:staff", ("institution_reviewer",), "x", self.p._key), "Z")

    def test_malformed_or_traversing_tenant_ids_are_denied_without_touching_the_file_system(self):
        n = len(os.listdir(self.td("A").parent))
        for bad in ("../A", "A/../B", "A\\B", "", "a" * 65, None, "A ", "..", "C:"):
            with self.assertRaises(qale.Denied):
                self.p.model_availability(qale.TenantContext("A", "A:staff", ("institution_reviewer",), "x", self.p._key), bad)
        self.assertEqual(len(os.listdir(self.td("A").parent)), n)

    def test_a_models_tenant_provenance_is_verified_when_it_is_loaded(self):
        reg_a, reg_b = self.reg("A"), self.reg("B")
        raw = self.td("B", "models", "v1.json").read_bytes()
        self.td("A", "models", "v2.json").write_bytes(raw)  # B's model dropped into A's directory ...
        import hashlib
        v2 = next(v for v in reg_a["versions"] if v["version"] == "v2")
        v2["artifact_sha256"] = hashlib.sha256(raw).hexdigest()  # ... and A's registry rewritten to match it
        v2["provenance_sha256"] = next(v for v in reg_b["versions"])["provenance_sha256"]
        v2["train_manifest_sha256"] = reg_b["versions"][0]["train_manifest_sha256"]
        v2["eval_manifest_sha256"] = reg_b["versions"][0]["eval_manifest_sha256"]
        self.td("A", "registry.json").write_text(qale.canon(reg_a) + "\n", encoding="utf-8")
        with self.assertRaises(qale.Denied) as cm:
            self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])
        self.assertEqual(str(cm.exception), "model_tenant_provenance")
        self.assertIn("MODEL_TENANT_PROVENANCE_VIOLATION_DENIED", self.audit())

    def test_stored_documents_and_records_of_another_tenant_are_rejected_on_load(self):
        for name in ("batches.json", "registry.json", "mappings.json"):
            shutil.copy(self.td("B", name), self.td("A", name))
            with self.assertRaises(qale.Denied) as cm:
                self.p.model_availability(self.c["A"], "A") if name == "registry.json" else self.p.dataset_readiness(self.c["A"], "A", "b1") if name == "batches.json" else self.p.ingest_source(self.c["A"], "A", "bz", "inst-a-sis", 1, [])
            self.assertTrue(str(cm.exception).startswith("tenant_binding_"), name)
        with open(self.td("A", "records.jsonl"), "a", encoding="utf-8") as f:
            f.write(self.td("B", "records.jsonl").read_text(encoding="utf-8").splitlines()[0] + "\n")
        shutil.copy(self.td("B", "events.jsonl"), self.td("A", "events.jsonl"))
        with self.assertRaises(qale.Denied):
            self.p.lifecycle_events(self.c["A"], "A")

    def test_a_batch_containing_another_tenants_record_is_denied_wholesale(self):
        recs = sim.gen("A", 5, 9, 1, sim.INSTITUTIONS["A"]) + sim.gen("B", 1, 9, 1, sim.INSTITUTIONS["A"])
        before = len(self.p._records(self.p._scope(self.c["A"], "A"), "A"))
        with self.assertRaises(qale.Denied):
            self.p.ingest(self.c["A"], "A", "mixed", recs)
        self.assertEqual(len(self.p._records(self.p._scope(self.c["A"], "A"), "A")), before)
        self.assertIn("BATCH_FOREIGN_TENANT_RECORD_DENIED", self.audit())

    def test_a_batch_or_dataset_id_belonging_to_another_tenant_is_unknown_not_shared(self):
        sim.source_batch(self.p, self.c, "B", "only-b", sim.gen("B", 10, 5, 1, sim.INSTITUTIONS["B"]))
        with self.assertRaises(qale.Refused):
            self.p.dataset_readiness(self.c["A"], "A", "only-b")
        with self.assertRaises(qale.Refused):
            self.p.request_training(self.c["A"], "A", ["only-b"], "retraining", "t", P2)

    def test_no_shared_state_between_tenants_on_disk(self):
        for t, other in (("A", "B"), ("B", "A")):
            for f in self.td(t).rglob("*"):
                if f.is_file() and f.suffix in (".json", ".jsonl") and f.name != "tenant.json":
                    self.assertNotIn('"tenant_id":"%s"' % other, f.read_text(encoding="utf-8"), f.name)

    def test_cross_tenant_learning_is_disabled_and_has_no_code_path(self):
        self.assertIs(qale.CROSS_TENANT_LEARNING, False)
        import inspect
        for name, fn in inspect.getmembers(qale.Platform, inspect.isfunction):
            if not name.startswith("_"):
                params = set(inspect.signature(fn).parameters)
                self.assertFalse(params & {"tenants", "tenant_ids", "other_tenant", "pool"}, name)  # every call names exactly one tenant


# =============================================================================================================================================
class QA1902TemporalPartitioning(Scenario):
    @staticmethod
    def rows(period, n=20, seed=1, **kw):
        return sim.gen("A", n, period, seed, sim.INSTITUTIONS["A"], **kw)

    def test_development_labels_are_observed_before_the_cutoff_and_evaluation_predictions_are_later(self):
        rows = self.rows(1) + self.rows(2) + self.rows(3)
        dev, evl, ex = qale.Platform._plan(rows, {"dev_cutoff": 190, "eval_from": 200, "eval_to": 290})
        self.assertTrue(dev and evl)
        self.assertTrue(all(r["label_observed_tick"] <= 190 for r in dev))
        self.assertTrue(all(200 <= r["features_as_of"] and r["label_observed_tick"] <= 290 for r in evl))
        self.assertEqual({r["period"] for r in dev}, {1})
        self.assertEqual({r["period"] for r in evl}, {2})
        self.assertGreater(min(r["features_as_of"] for r in evl), max(r["label_observed_tick"] for r in dev))  # no future information in development
        self.assertEqual(ex.get("outside_both_windows", 0) + ex.get("evaluation_label_not_observed_by_eval_to", 0), len(self.rows(3)))

    def test_a_record_whose_label_arrives_after_the_cutoff_is_excluded_from_development(self):
        dev, evl, ex = qale.Platform._plan(self.rows(1), {"dev_cutoff": 150, "eval_from": 200, "eval_to": 290})
        self.assertEqual((dev, evl), ([], []))
        self.assertEqual(ex["outside_both_windows"], 20)
        _, evl2, ex2 = qale.Platform._plan(self.rows(2), {"dev_cutoff": 190, "eval_from": 200, "eval_to": 250})
        self.assertEqual(evl2, [])
        self.assertEqual(ex2["evaluation_label_not_observed_by_eval_to"], 20)

    def test_a_learner_in_development_is_excluded_from_evaluation(self):
        early, later = self.rows(1), self.rows(2)
        for r in later[:5]:
            r["learner_key"] = early[0]["learner_key"] if r is later[0] else early[1]["learner_key"]
        _, evl, ex = qale.Platform._plan(early + later, P1)
        self.assertEqual(len(evl), 15)
        self.assertEqual(ex["evaluation_learner_also_in_development"], 5)
        self.assertFalse({r["learner_key"] for r in evl} & {r["learner_key"] for r in early})

    def test_unlabelled_records_never_enter_any_cohort(self):
        dev, evl, ex = qale.Platform._plan(self.rows(1, unlabelled=1.0) + self.rows(2, unlabelled=1.0), P1)
        self.assertEqual((dev, evl, ex), ([], [], {"unlabelled": 40}))

    def test_features_must_exist_at_prediction_time_and_the_label_must_come_later_and_be_observed(self):
        r = self.rows(1, 6)
        r[0]["label_observed_tick"] = r[0]["features_as_of"]  # the outcome is not after the prediction
        r[1]["label_observed_tick"] = r[1]["features_as_of"] - 5
        r[2]["features_as_of"] = -1
        r[3]["features_as_of"] = None
        r[4]["label_source"] = "model_prediction"
        r[5]["label_mature"] = False
        out = self.p.ingest(self.c["A"], "A", "bad-time", r)
        self.assertEqual(out["accepted"], 0)
        self.assertEqual(out["rejected"], {"label_not_after_prediction": 2, "features_as_of_invalid": 2, "label_not_observed_outcome": 1, "label_not_mature": 1})

    def test_invalid_partitions_are_rejected(self):
        for bad in ({"dev_cutoff": 200, "eval_from": 200, "eval_to": 290}, {"dev_cutoff": 300, "eval_from": 200, "eval_to": 290}, {"dev_cutoff": 190, "eval_from": 300, "eval_to": 290},
                    {"dev_cutoff": -1, "eval_from": 0, "eval_to": 1}, {"dev_cutoff": 1, "eval_from": 2}, {"dev_cutoff": 1.5, "eval_from": 2, "eval_to": 3}, None,
                    {"dev_cutoff": True, "eval_from": 2, "eval_to": 3}):
            with self.assertRaises(qale.Refused):
                self.p.request_training(self.c["B"], "B", ["b1", "b2"], "retraining", "t", bad)

    def test_insufficient_development_or_evaluation_data_is_refused_or_deferred_not_trained(self):
        n_versions = len(self.reg("B")["versions"])
        r = self.p.request_training(self.c["B"], "B", ["b1", "b2"], "retraining", "t", {"dev_cutoff": 150, "eval_from": 200, "eval_to": 290})
        self.assertEqual(r["status"], "REFUSED_NOT_ELIGIBLE")
        self.assertIn("insufficient_mature_labels", r["eligibility"]["reasons"])
        d = self.p.request_training(self.c["B"], "B", ["b1", "b2"], "retraining", "t", {"dev_cutoff": 290, "eval_from": 300, "eval_to": 390})
        self.assertIn(d["status"], ("REFUSED_NOT_ELIGIBLE", "DEFERRED_INSUFFICIENT_EVALUATION_DATA"))
        self.assertEqual(len(self.reg("B")["versions"]), n_versions)

    def test_the_candidate_is_trained_on_development_rows_only_and_evaluation_data_cannot_change_it(self):
        seen = []
        real = qale.models.develop

        def spy(X, y, L, F, *a, **k):
            seen.append(set(L))
            return real(X, y, L, F, *a, **k)
        qale.models.develop = spy
        self.addCleanup(setattr, qale.models, "develop", real)
        hashes = []
        for seed in (21, 22):  # the evaluation cohort differs; everything before the cutoff is identical
            tmp = tempfile.mkdtemp(prefix="qinv")
            self.addCleanup(shutil.rmtree, tmp, True)
            p, c = sim.platform(os.path.join(tmp, "p"), sim.POLICY, ("A",))
            p.register_source_mapping(c["A"], "A", sim.SCHEMAS["A"])
            sim.source_batch(p, c, "A", "b1", sim.gen("A", 300, 1, 5, sim.INSTITUTIONS["A"]))
            sim.source_batch(p, c, "A", "b2", sim.gen("A", 300, 2, seed, sim.INSTITUTIONS["A"]))
            sim.source_batch(p, c, "A", "b9", sim.gen("A", 200, 9, seed, sim.A_SHIFTED))  # later data that is not part of this request
            r = p.request_training(c["A"], "A", ["b1", "b2"], "initial", "t", P1)
            v = p._registry(p._scope(c["A"], "A"), "A")["versions"][0]
            hashes.append((r["status"], qale.sha(p._load(p._scope(c["A"], "A"), "A", "v1")), json.loads(Path(tmp, "p", "tenants", "A", "manifests", v["train_manifest_sha256"] + ".json").read_text(encoding="utf-8"))["members"], v["eval_manifest_sha256"]))  # sha of the fitted pipeline itself
            ev_learners = {x["learner_key"] for x in p._usable_rows(p._scope(c["A"], "A"), "A", ["b2"])[0]}
            self.assertFalse(seen[-1] & ev_learners)  # no evaluation learner reached the fit
        self.assertEqual(hashes[0][1], hashes[1][1])  # identical model: preprocessing and fitting used development rows only
        self.assertEqual(hashes[0][2], hashes[1][2])  # the same development members (the manifest hash itself also binds the dataset version, which includes the evaluation batch)
        self.assertNotEqual(hashes[0][3], hashes[1][3])  # the evaluation manifest does differ

    def test_manifest_members_respect_the_cutoffs(self):
        v = next(x for x in self.reg("A")["versions"] if x["version"] == "v2")
        recs = {r["record_id"]: r for r in self.p._records(self.p._scope(self.c["A"], "A"), "A")}
        tm = json.loads(self.td("A", "manifests", v["train_manifest_sha256"] + ".json").read_text(encoding="utf-8"))
        em = json.loads(self.td("A", "manifests", v["eval_manifest_sha256"] + ".json").read_text(encoding="utf-8"))
        self.assertTrue(all(recs[m[0]]["label_observed_tick"] <= 390 for m in tm["members"]))
        self.assertTrue(all(recs[m[0]]["features_as_of"] >= 400 and recs[m[0]]["label_observed_tick"] <= 490 for m in em["members"]))
        self.assertFalse({m[0] for m in tm["members"]} & {m[0] for m in em["members"]})


# =============================================================================================================================================
class QA1903IndependentEvaluation(Scenario):
    def test_candidate_and_current_model_are_evaluated_once_on_the_same_fresh_cohort(self):
        v2 = next(v for v in self.reg("A")["versions"] if v["version"] == "v2")
        dec = json.loads(self.td("A", "evaluations", v2["cohort_sha256"] + ".json").read_text(encoding="utf-8"))
        self.assertEqual((dec["candidate"], dec["current"]), ("v2", "v1"))
        self.assertEqual(dec["candidate_metrics"]["n"], dec["current_metrics"]["n"])
        self.assertEqual(dec["candidate_metrics"]["positives"], dec["current_metrics"]["positives"])
        self.assertIn("interval", dec["ap_difference_vs_current"])
        self.assertTrue(dec["single_use"])
        self.assertEqual(dec["verdict"], "PENDING_REVIEW")
        self.assertEqual(v2["evaluation_decision_sha256"], dec["decision_sha256"])
        # the evaluation cohort of v2 lies after everything used to train v2 and after the previous (consumed) evaluation window
        w1, w2 = self.reg("A")["evaluation_windows"]
        self.assertGreater(w2["eval_from"], w1["eval_to"])
        self.assertFalse(set(w1["member_ids"]) & set(w2["member_ids"]))

    def test_the_same_evaluation_window_cannot_be_used_again_for_tuning_or_selection(self):
        self.late()
        before = (len(self.reg("A")["versions"]), len(self.reg("A")["evaluation_windows"]))
        r = self.p.request_training(self.c["A"], "A", ["b3", "b4", "b5"], "retraining", "tuning", P2)
        self.assertEqual((r["status"], r["candidate_version"]), ("REFUSED_EVALUATION_REUSE", None))
        shifted = self.p.request_training(self.c["A"], "A", ["b3", "b4", "b5"], "retraining", "shifted window", {"dev_cutoff": 390, "eval_from": 405, "eval_to": 490})
        self.assertEqual(shifted["status"], "REFUSED_EVALUATION_REUSE")
        self.assertEqual((len(self.reg("A")["versions"]), len(self.reg("A")["evaluation_windows"])), before)
        self.assertIn("EVALUATION_REUSE_REFUSED", [e["type"] for e in self.p.lifecycle_events(self.c["A"], "A")["events"]])

    def test_deleting_a_reservation_or_a_registry_entry_alone_does_not_reopen_a_consumed_window(self):
        self.late()
        reservations = sorted(self.td("A", "evaluations").glob("*.reservation.json"))
        self.assertEqual(len(reservations), 2)
        saved = {f: f.read_bytes() for f in reservations}
        for f in reservations:
            f.unlink()
        r = self.p.request_training(self.c["A"], "A", ["b3", "b4", "b5"], "retraining", "t", P2)
        self.assertEqual(r["status"], "REFUSED_EVALUATION_REUSE")  # the registry still remembers the window
        for f, raw in saved.items():
            f.write_bytes(raw)
        reg = self.reg("A")
        reg["evaluation_windows"] = []
        self.td("A", "registry.json").write_text(qale.canon(reg) + "\n", encoding="utf-8")
        r = self.p.request_training(self.c["A"], "A", ["b3", "b4", "b5"], "retraining", "t", P2)
        self.assertEqual(r["status"], "REFUSED_EVALUATION_REUSE")  # the reservations still remember it

    def test_too_little_fresh_evaluation_data_defers_promotion_and_keeps_the_current_model(self):
        self.late()
        before = (len(self.reg("A")["versions"]), len(self.reg("A")["evaluation_windows"]), self.reg("A")["active"])
        r = self.p.request_training(self.c["A"], "A", ["b3", "b4", "b5"], "retraining", "t", {"dev_cutoff": 490, "eval_from": 500, "eval_to": 590})
        self.assertEqual((r["status"], r["candidate_version"]), ("DEFERRED_INSUFFICIENT_EVALUATION_DATA", None))
        self.assertIn("insufficient_evaluation_labels", r["eligibility"]["reasons"])
        self.assertEqual((len(self.reg("A")["versions"]), len(self.reg("A")["evaluation_windows"]), self.reg("A")["active"]), before)  # nothing trained, nothing consumed
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["model_version"], "v2")
        self.assertEqual(len(list(self.td("A", "evaluations").glob("*.reservation.json"))), 2)
        sim.source_batch(self.p, self.c, "A", "b6", sim.gen("A", 300, 5, 6, sim.A_SHIFTED))  # fresh data arrives: the same window is still unused and now sufficient
        ok = self.p.request_training(self.c["A"], "A", ["b3", "b4", "b5", "b6"], "retraining", "t", {"dev_cutoff": 490, "eval_from": 500, "eval_to": 590})
        self.assertIn(ok["status"], ("PENDING_REVIEW", "REJECTED"))
        self.assertIsNotNone(ok["candidate_version"])

    def test_the_candidate_is_frozen_before_the_evaluation_cohort_is_claimed(self):
        ev = [e["type"] for e in self.p.lifecycle_events(self.c["A"], "A")["events"]]
        self.assertLess(ev.index("CANDIDATE_FROZEN"), ev.index("EVALUATION_RECORDED"))
        events = [json.loads(x) for x in self.td("A", "events.jsonl").read_text(encoding="utf-8").splitlines()]
        frozen = [e for e in events if e["type"] == "CANDIDATE_FROZEN" and e["model_version"] == "v2"][0]
        v2 = next(v for v in self.reg("A")["versions"] if v["version"] == "v2")
        self.assertEqual((frozen["train_manifest"], frozen["config"]), (v2["train_manifest_sha256"], v2["training_config_sha256"]))

    def test_a_candidate_that_is_not_better_than_the_current_model_is_rejected_on_the_fresh_cohort(self):
        v = next(x for x in self.reg("B")["versions"] if x["version"] == "v1")
        self.assertEqual(v["state"], "ACTIVE")
        sim.source_batch(self.p, self.c, "B", "b3", sim.gen("B", 600, 3, 5, sim.INSTITUTIONS["B"], flip=0.25))
        sim.source_batch(self.p, self.c, "B", "b4", sim.gen("B", 600, 4, 5, sim.INSTITUTIONS["B"]))
        r = self.p.request_training(self.c["B"], "B", ["b3", "b4"], "retraining", "t", P2)
        self.assertEqual(r["status"], "REJECTED")
        self.assertEqual(self.reg("B")["active"], "v1")


# =============================================================================================================================================
class QA1904DatasetProvenance(Scenario):
    def manifest(self, t, sha):
        return json.loads(self.td(t, "manifests", sha + ".json").read_text(encoding="utf-8"))

    def test_manifests_bind_tenant_content_schema_partition_rights_and_configuration(self):
        v = next(x for x in self.reg("A")["versions"] if x["version"] == "v2")
        tm, em = self.manifest("A", v["train_manifest_sha256"]), self.manifest("A", v["eval_manifest_sha256"])
        for m, role in ((tm, "development"), (em, "evaluation")):
            self.assertEqual((m["tenant_id"], m["role"], m["partition"]), ("A", role, P2))
            self.assertEqual(m["rights_context"], qale.RIGHTS_CONTEXT)
            self.assertEqual(m["record_schema"], qale.RECORD_SCHEMA)
            self.assertEqual(m["source_schemas"][0][:2], ["inst-a-sis", 1])
            self.assertEqual(len(m["source_schemas"][0][2]), 64)
            self.assertEqual(m["member_count"], len(m["members"]))
            self.assertEqual({b["batch_id"] for b in m["dataset_version"]}, {"b3", "b4"})
            self.assertTrue(all(len(x[1]) == 64 for x in m["members"]))
        self.assertEqual(tm["training_config_sha256"], v["training_config_sha256"])
        self.assertEqual(em["train_manifest_sha256"], v["train_manifest_sha256"])
        prov = json.loads(self.td("A", "models", "v2.json").read_text(encoding="utf-8"))["provenance"]
        self.assertEqual((prov["train_manifest_sha256"], prov["eval_manifest_sha256"], prov["training_config_sha256"]), (v["train_manifest_sha256"], v["eval_manifest_sha256"], v["training_config_sha256"]))
        self.assertTrue(self.p.verify_provenance(self.c["A"], "A", "v2")["verified"])

    def test_the_content_hash_covers_feature_and_label_values_not_only_identifiers(self):
        recs = self.p._records(self.p._scope(self.c["A"], "A"), "A")
        r = dict(next(x for x in recs if x["label"] is not None and x["features"][ACT] is not None))
        body = {k: v for k, v in r.items() if k not in qale.STORED_EXTRA}
        base_hash = qale.sha(body)
        for change in (("label", 1 - r["label"]), ("features", dict(r["features"], **{ACT: r["features"][ACT] + 1})), ("features_as_of", r["features_as_of"] + 1),
                       ("source", dict(r["source"], mapping_sha256="9" * 64))):
            self.assertNotEqual(qale.sha(dict(body, **{change[0]: change[1]})), base_hash, change[0])

    def test_modified_content_with_unchanged_ids_is_detected(self):
        path = self.td("A", "records.jsonl")
        lines = path.read_text(encoding="utf-8").splitlines()
        idx = next(i for i, x in enumerate(lines) if json.loads(x)["batch_id"] == "b3")
        r = json.loads(lines[idx])
        r["label"] = 1 - r["label"]  # same record id, same stored hash string
        lines[idx] = qale.canon(r)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for op in (lambda: self.p.dataset_readiness(self.c["A"], "A", "b3"), lambda: self.p.tenant_readiness(self.c["A"], "A")):
            with self.assertRaises(qale.Refused) as cm:
                op()
            self.assertEqual(str(cm.exception), "record_store_altered")
        out = self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])  # A-09: unverifiable lineage -> no prediction
        self.assertEqual((out["state"], out["predictions"], out["reason"]), ("MODEL_UNAVAILABLE", [], "integrity_unverifiable:record_store_altered"))

    def test_a_consistently_rewritten_record_is_still_detected_by_the_manifests(self):
        path = self.td("A", "records.jsonl")
        lines = path.read_text(encoding="utf-8").splitlines()
        idx = next(i for i, x in enumerate(lines) if json.loads(x)["batch_id"] == "b3" and json.loads(x)["label"] is not None)
        r = json.loads(lines[idx])
        rid = r["record_id"]
        r["label"] = 1 - r["label"]
        r["content_sha256"] = qale.sha({k: v for k, v in r.items() if k not in qale.STORED_EXTRA})  # the attacker also fixes the stored hash
        lines[idx] = qale.canon(r)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out = self.p.verify_provenance(self.c["A"], "A", "v2")
        self.assertFalse(out["verified"])
        self.assertIn("member_content_changed:" + rid, out["findings"])
        out = self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])  # A-09: the active model no longer serves from altered provenance
        self.assertEqual((out["available"], out["state"], out["predictions"]), (False, "MODEL_UNAVAILABLE", []))
        self.assertTrue(out["reason"].startswith("integrity_unverifiable:provenance_verification_failed"))

    def test_a_candidate_cannot_be_approved_when_its_manifests_do_not_verify(self):
        self.late()
        r = self.p.request_training(self.c["B"], "B", ["b1", "b2"], "initial", "t", P1)  # B already has an active model -> not eligible; use A with new data instead
        self.assertEqual(r["status"], "REFUSED_NOT_ELIGIBLE")
        sim.source_batch(self.p, self.c, "A", "b6", sim.gen("A", 300, 5, 6, sim.A_SHIFTED))
        sim.source_batch(self.p, self.c, "A", "b7", sim.gen("A", 300, 6, 6, sim.A_SHIFTED))
        r = self.p.request_training(self.c["A"], "A", ["b4", "b5", "b6", "b7"], "retraining", "t", {"dev_cutoff": 590, "eval_from": 600, "eval_to": 690})
        if r["status"] != "PENDING_REVIEW":
            self.skipTest("the synthetic candidate was rejected on its merits (%s); nothing to approve" % r["status"])
        v = self.reg("A")["versions"][-1]
        m = self.td("A", "manifests", v["eval_manifest_sha256"] + ".json")
        doc = json.loads(m.read_text(encoding="utf-8"))
        doc["members"][0][1] = "0" * 64
        m.write_text(qale.canon(doc) + "\n", encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            self.p.review(self.c["A"], "A", v["version"], "APPROVE", "")
        self.assertTrue(str(cm.exception).startswith("provenance_verification_failed:manifest_altered") or "member_content_changed" in str(cm.exception) or "manifest_altered" in str(cm.exception))

    def test_a_replaced_model_artifact_or_registry_hash_is_detected(self):
        raw = self.td("A", "models", "v2.json").read_bytes()
        self.td("A", "models", "v2.json").write_bytes(raw + b" ")
        out = self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])
        self.assertEqual((out["state"], out["predictions"], out["reason"]), ("MODEL_UNAVAILABLE", [], "integrity_unverifiable:artifact_altered"))
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "MODEL_UNAVAILABLE")

    def test_different_training_configuration_gives_a_different_configuration_hash(self):
        v = next(x for x in self.reg("A")["versions"] if x["version"] == "v1")
        other = dict(sim.POLICY, seed=8)
        self.assertNotEqual(qale.sha(self.p._config("A", P1)), qale.sha(qale.Platform(os.path.join(self.tmp, "o"), other)._config("A", P1)))
        self.assertEqual(qale.sha(self.p._config("A", P1)), v["training_config_sha256"])

    def test_the_model_version_response_exposes_the_manifest_binding(self):
        mv = self.p.model_version(self.c["A"], "A", "v2")
        v = next(x for x in self.reg("A")["versions"] if x["version"] == "v2")
        self.assertEqual((mv["train_manifest_sha256"], mv["eval_manifest_sha256"], mv["lineage_batches"]), (v["train_manifest_sha256"], v["eval_manifest_sha256"], ["b3", "b4"]))


# =============================================================================================================================================
class QA1905BatchReadiness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qbr")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.p, self.c = sim.platform(os.path.join(self.tmp, "p"), sim.POLICY, ("A",))
        self.a = self.c["A"]
        self.p.register_source_mapping(self.a, "A", sim.SCHEMAS["A"])

    def test_a_small_batch_is_not_ready_because_other_batches_are(self):
        sim.source_batch(self.p, self.c, "A", "tiny", sim.gen("A", 5, 1, 1, sim.INSTITUTIONS["A"]))
        sim.source_batch(self.p, self.c, "A", "big", sim.gen("A", 400, 2, 1, sim.INSTITUTIONS["A"]))
        tiny, big, ten = self.p.dataset_readiness(self.a, "A", "tiny"), self.p.dataset_readiness(self.a, "A", "big"), self.p.tenant_readiness(self.a, "A")
        self.assertFalse(tiny["ready"])
        self.assertEqual((tiny["scope"], tiny["records"]), ("BATCH", 5))
        self.assertIn("insufficient_mature_labels", tiny["blocking_reasons"])
        self.assertTrue(big["ready"])
        self.assertEqual((big["scope"], big["records"]), ("BATCH", 400))
        self.assertEqual((ten["scope"], ten["dataset_id"], ten["records"]), ("TENANT", "TENANT", 405))
        self.assertTrue(ten["ready"])
        self.assertNotEqual(tiny["dataset_manifest_sha256"], big["dataset_manifest_sha256"])

    def test_unknown_dataset_is_refused_and_a_batch_cannot_be_replayed(self):
        sim.source_batch(self.p, self.c, "A", "b1", sim.gen("A", 10, 1, 1, sim.INSTITUTIONS["A"]))
        with self.assertRaises(qale.Refused):
            self.p.dataset_readiness(self.a, "A", "nope")
        with self.assertRaises(qale.Refused):
            sim_rows = sim.stamp(self.p, self.c, "A", sim.gen("A", 3, 2, 1, sim.INSTITUTIONS["A"]))
            self.p.ingest(self.a, "A", "b1", sim_rows)

    def test_duplicates_and_conflicts_are_handled_and_counters_add_up(self):
        recs = sim.stamp(self.p, self.c, "A", sim.gen("A", 20, 1, 1, sim.INSTITUTIONS["A"]))
        first = self.p.ingest(self.a, "A", "b1", recs)
        self.assertEqual((first["received"], first["accepted"], first["duplicate_identical"], first["rejected"]), (20, 20, 0, {}))
        conflicting = dict(recs[0], label=1 - recs[0]["label"] if recs[0]["label"] is not None else 1)
        bad = dict(recs[1], label_source="model_prediction")
        second = self.p.ingest(self.a, "A", "b2", [dict(recs[2]), conflicting, bad, dict(recs[3]), dict(recs[3])])
        self.assertEqual(second["received"], 5)
        self.assertEqual(second["accepted"], 0)
        self.assertEqual(second["duplicate_identical"], 3)  # recs[2], and the two copies of recs[3]? the first copy is a re-delivery as well
        self.assertEqual(second["rejected"], {"conflicting_record": 1, "label_not_observed_outcome": 1})
        self.assertEqual(second["received"], second["accepted"] + second["duplicate_identical"] + sum(second["rejected"].values()))
        stored = {r["record_id"]: r for r in self.p._records(self.p._scope(self.a, "A"), "A")}
        self.assertEqual(len(stored), 20)
        self.assertEqual(stored[recs[0]["record_id"]]["label"], recs[0]["label"])  # the conflicting re-delivery never overwrote anything

    def test_within_batch_duplicates_count_once(self):
        r = sim.stamp(self.p, self.c, "A", sim.gen("A", 4, 1, 1, sim.INSTITUTIONS["A"]))
        out = self.p.ingest(self.a, "A", "b1", r + [dict(r[0])])
        self.assertEqual((out["received"], out["accepted"], out["duplicate_identical"]), (5, 4, 1))

    def test_batch_manifest_is_reproducible_and_content_addressed(self):
        recs = sim.stamp(self.p, self.c, "A", sim.gen("A", 30, 1, 1, sim.INSTITUTIONS["A"]))
        m1 = self.p.ingest(self.a, "A", "x1", recs)["dataset_manifest_sha256"]
        tmp2 = tempfile.mkdtemp(prefix="qbr2")
        self.addCleanup(shutil.rmtree, tmp2, True)
        p2, c2 = sim.platform(os.path.join(tmp2, "p"), sim.POLICY, ("A",))
        p2.register_source_mapping(c2["A"], "A", sim.SCHEMAS["A"])
        m2 = p2.ingest(c2["A"], "A", "x1", recs)["dataset_manifest_sha256"]
        changed = [dict(r) for r in recs]
        changed[0] = dict(changed[0], features={ACT: 99, SUB: 0})
        m3 = p2.ingest(c2["A"], "A", "x2", changed)["dataset_manifest_sha256"]
        self.assertEqual(m1, m2)
        self.assertNotEqual(m1, m3)

    def test_a_revoked_batch_is_not_ready_and_leaves_tenant_readiness(self):
        sim.source_batch(self.p, self.c, "A", "big", sim.gen("A", 400, 2, 1, sim.INSTITUTIONS["A"]))
        self.p.revoke_dataset(self.a, "A", "big", "RIGHTS_WITHDRAWN")
        r = self.p.dataset_readiness(self.a, "A", "big")
        self.assertFalse(r["ready"])
        self.assertIn("dataset_revoked", r["blocking_reasons"])
        self.assertEqual(self.p.tenant_readiness(self.a, "A")["records"], 0)


# =============================================================================================================================================
class QALE003004Adapter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qad")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.p, self.c = sim.platform(os.path.join(self.tmp, "p"), sim.POLICY, ("A", "B", "C"))

    def test_institutions_with_different_field_names_map_to_the_same_canonical_schema(self):
        stored = {}
        recs = sim.gen("A", 30, 1, 2, sim.INSTITUTIONS["A"])  # identical underlying values for every institution
        for t in "ABC":
            self.p.register_source_mapping(self.c[t], t, sim.SCHEMAS[t])
            out = sim.source_batch(self.p, self.c, t, "b1", recs)
            self.assertEqual((out["accepted"], out["rejected"]), (30, {}))
            stored[t] = [(r["features"], r["label"], r["features_as_of"], r["label_observed_tick"]) for r in self.p._records(self.p._scope(self.c[t], t), t)]
        self.assertEqual(stored["A"], stored["B"])
        self.assertEqual(stored["A"], stored["C"])
        row = sim.to_source("A", sim.gen("A", 1, 1, 2, sim.INSTITUTIONS["A"]))[0]
        self.assertNotIn(ACT, row)  # the source never used the canonical names
        self.assertEqual({k for k in sim.to_source("B", sim.gen("B", 1, 1, 2, sim.INSTITUTIONS["A"]))[0]} - {k for k in row}, {"learner_ref", "cohort", "asof_tick", "days_active_vle", "assessments_handed_in", "dropout_flag", "dropout_known_tick", "dropout_confirmed", "engagement_index"})

    def test_an_incompatible_definition_is_never_treated_as_equivalent(self):
        res = self.p.register_source_mapping(self.c["B"], "B", sim.SCHEMAS["B"])
        self.assertEqual(res["unmapped"], [{"source_field": "engagement_index", "canonical": ACT, "reason": "incompatible_definition"}])
        out = sim.source_batch(self.p, self.c, "B", "b1", sim.gen("B", 20, 1, 2, sim.INSTITUTIONS["B"]))
        self.assertEqual(out["unmapped_features"], res["unmapped"])
        for r in self.p._records(self.p._scope(self.c["B"], "B"), "B"):
            self.assertNotIn("engagement_index", json.dumps(r))  # unmapped source fields are never stored
        orig = {r["record_id"].split("-")[-1]: r["features"][ACT] for r in sim.gen("B", 20, 1, 2, sim.INSTITUTIONS["B"])}
        stored = {r["record_id"].split("-")[-2]: r["features"][ACT] for r in self.p._records(self.p._scope(self.c["B"], "B"), "B")}
        self.assertEqual(len(stored), 20)
        self.assertTrue(all(v is None or v < 25 for v in stored.values()))  # never the vendor score (3 * days + 1)
        self.assertEqual(sorted(x for x in orig.values() if x is not None), sorted(x for x in stored.values() if x is not None))

    def test_an_incompatible_unit_leaves_the_feature_unknown_not_zero_and_blocks_readiness(self):
        m = json.loads(json.dumps(sim.SCHEMAS["A"]))
        m["schema_id"] = "inst-hours"
        m["fields"]["active_days"]["unit"] = "hours"
        res = self.p.register_source_mapping(self.c["A"], "A", m)
        self.assertEqual(res["unmapped"][0]["reason"], "incompatible_unit")
        self.assertEqual(res["mapped"], [SUB])
        recs = sim.gen("A", 200, 1, 2, sim.INSTITUTIONS["A"])
        rows = sim.to_source("A", recs)
        self.p.ingest_source(self.c["A"], "A", "b1", "inst-hours", 1, rows)
        stored = self.p._records(self.p._scope(self.c["A"], "A"), "A")
        self.assertTrue(all(r["features"][ACT] is None for r in stored))
        rep = self.p.dataset_readiness(self.c["A"], "A", "b1")
        self.assertFalse(rep["ready"])
        self.assertIn("too_many_unknown_values", rep["blocking_reasons"])

    def test_exact_registered_unit_conversion_is_applied(self):
        m = json.loads(json.dumps(sim.SCHEMAS["A"]))
        m["schema_id"] = "inst-weeks"
        m["fields"]["active_days"]["unit"] = "weeks"
        self.p.register_source_mapping(self.c["A"], "A", m)
        rows = sim.to_source("A", sim.gen("A", 3, 1, 2, sim.INSTITUTIONS["A"]))
        rows = [dict(r, active_days=2) for r in rows]
        self.p.ingest_source(self.c["A"], "A", "b1", "inst-weeks", 1, rows)
        self.assertEqual({r["features"][ACT] for r in self.p._records(self.p._scope(self.c["A"], "A"), "A")}, {14})

    def test_a_field_that_is_not_available_at_prediction_time_refuses_the_mapping(self):
        m = json.loads(json.dumps(sim.SCHEMAS["A"]))
        m["fields"]["active_days"]["available_at_prediction"] = False
        with self.assertRaises(qale.Refused) as cm:
            self.p.register_source_mapping(self.c["A"], "A", m)
        self.assertIn("field_not_available_at_prediction", str(cm.exception))

    def test_malformed_mappings_are_refused(self):
        good = sim.SCHEMAS["A"]
        cases = []
        for k in ("schema_id", "id_field"):
            cases.append(dict(good, **{k: "bad id!"}))
        cases.append(dict(good, label_source="model_prediction"))
        cases.append({k: v for k, v in good.items() if k != "fields"})
        cases.append(dict(good, fields={}))
        dup = json.loads(json.dumps(good))
        dup["fields"]["other"] = dict(dup["fields"]["active_days"])
        cases.append(dup)
        unk = json.loads(json.dumps(good))
        unk["fields"]["active_days"]["canonical"] = "F-NOT-REGISTERED"
        cases.append(unk)
        cases.append(dict(good, schema_version=0))
        for m in cases:
            with self.assertRaises(qale.Refused):
                self.p.register_source_mapping(self.c["A"], "A", m)

    def test_a_mapping_version_is_immutable_and_unregistered_mappings_cannot_ingest(self):
        self.p.register_source_mapping(self.c["A"], "A", sim.SCHEMAS["A"])
        self.p.register_source_mapping(self.c["A"], "A", sim.SCHEMAS["A"])  # idempotent
        changed = json.loads(json.dumps(sim.SCHEMAS["A"]))
        changed["id_field"] = "other_id"
        with self.assertRaises(qale.Refused) as cm:
            self.p.register_source_mapping(self.c["A"], "A", changed)
        self.assertEqual(str(cm.exception), "mapping_version_immutable")
        self.p.register_source_mapping(self.c["A"], "A", dict(changed, schema_version=2))
        with self.assertRaises(qale.Refused):
            self.p.ingest_source(self.c["A"], "A", "b1", "inst-a-sis", 9, [])
        with self.assertRaises(qale.Refused):
            self.p.ingest_source(self.c["B"], "B", "b1", "inst-a-sis", 1, [])  # another tenant's mapping is not visible

    def test_source_rows_with_missing_ids_are_counted_and_rejected(self):
        self.p.register_source_mapping(self.c["A"], "A", sim.SCHEMAS["A"])
        rows = sim.to_source("A", sim.gen("A", 5, 1, 2, sim.INSTITUTIONS["A"]))
        rows[0].pop("student_id")
        rows[1]["term"] = "one"
        rows.append("not a row")
        out = self.p.ingest_source(self.c["A"], "A", "b1", "inst-a-sis", 1, rows)
        self.assertEqual((out["accepted"], out["rejected"]), (3, {"source_row_invalid": 3}))
        self.assertEqual(out["received"], 6)

    def test_the_canonical_registry_is_versioned_and_exact(self):
        self.assertEqual(adp.REGISTRY_VERSION, 1)
        self.assertEqual(set(adp.CANONICAL), {ACT, SUB})
        self.assertNotIn(("hours", "days"), adp.UNIT_FACTORS)
        self.assertEqual(adp.validate_mapping(sim.SCHEMAS["A"])["registry_version"], 1)


# =============================================================================================================================================
class QALE012RevocationAndRetention(Scenario):
    def test_revoking_a_dataset_identifies_models_by_lineage_and_withdraws_the_active_one(self):
        out = self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN")
        self.assertEqual((out["affected_models"], out["simulated"]), ([{"model_version": "v2", "state": "REVOKED_DATA"}], True))
        self.assertEqual(self.p.model_availability(self.c["A"], "A"), {"state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "model_revoked"})
        self.assertEqual(self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}]), {"available": False, "state": "MODEL_UNAVAILABLE", "model_version": None, "reason": "no_approved_model", "predictions": []})
        self.assertEqual(self.p.model_version(self.c["A"], "A", "v1")["state"], "RETIRED")  # v1's lineage (b1, b2) is unaffected
        with self.assertRaises(qale.Refused):
            self.p.request_training(self.c["A"], "A", ["b3", "b4"], "retraining", "t", P2)

    def test_after_a_revocation_a_rollback_restores_only_an_eligible_earlier_version(self):
        self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN")
        res = self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertEqual(res["state"], "REVOKED_DATA")  # the revoked model never returns to service
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["model_version"], "v1")
        self.assertTrue(self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])["available"])

    def test_a_rollback_can_never_reactivate_a_model_whose_data_was_revoked(self):
        self.p.revoke_dataset(self.c["A"], "A", "b1", "CONSENT_WITHDRAWN")  # v1 AND v2 (v2 is not affected by b1) -> only v1 revoked
        reg = self.reg("A")
        self.assertEqual({v["version"]: v["state"] for v in reg["versions"]}, {"v1": "REVOKED_DATA", "v2": "ACTIVE"})
        with self.assertRaises(qale.Refused) as cm:
            self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        self.assertEqual(str(cm.exception), "previous_version_not_recoverable")
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["model_version"], "v2")

    def test_revoked_models_cannot_be_approved_or_served_even_if_the_registry_is_edited(self):
        self.p.revoke_dataset(self.c["platform:A"], "A", "b3", "DATA_QUALITY_RECALL")
        reg = self.reg("A")
        reg["active"] = "v2"
        for v in reg["versions"]:
            v["state"] = "ACTIVE" if v["version"] == "v2" else "RETIRED"
            v["revoked_lineage"] = False
        self.td("A", "registry.json").write_text(qale.canon(reg) + "\n", encoding="utf-8")
        out = self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])
        self.assertEqual((out["state"], out["reason"]), ("MODEL_UNAVAILABLE", "integrity_unverifiable:model_lineage_revoked"))  # the batch registry still says revoked
        with self.assertRaises(qale.Refused):
            self.p.review(self.c["platform:A"], "A", "v2", "APPROVE", "simulated")  # state conflict: it is not a pending candidate
        self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")  # the only way out is back to the eligible v1
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["model_version"], "v1")

    def test_pending_candidates_are_also_withdrawn_and_other_tenants_are_untouched(self):
        self.late()
        sim.source_batch(self.p, self.c, "A", "b6", sim.gen("A", 300, 5, 6, sim.A_SHIFTED))
        sim.source_batch(self.p, self.c, "A", "b7", sim.gen("A", 300, 6, 6, sim.A_SHIFTED))
        r = self.p.request_training(self.c["A"], "A", ["b4", "b5", "b6", "b7"], "retraining", "t", {"dev_cutoff": 590, "eval_from": 600, "eval_to": 690})
        out = self.p.revoke_dataset(self.c["A"], "A", "b5", "RIGHTS_WITHDRAWN")
        names = [m["model_version"] for m in out["affected_models"]]
        if r["candidate_version"]:
            self.assertIn(r["candidate_version"], names)
        self.assertEqual(self.p.model_availability(self.c["B"], "B")["model_version"], "v1")

    def test_revocation_and_retention_requests_are_validated(self):
        for args in (("b3", "NOT_A_REASON"), ("b3", None), ("b3", 5)):
            with self.assertRaises(qale.Refused):
                self.p.revoke_dataset(self.c["A"], "A", *args)
        with self.assertRaises(qale.Refused):
            self.p.revoke_dataset(self.c["A"], "A", "missing", "RIGHTS_WITHDRAWN")
        self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN")
        with self.assertRaises(qale.Refused):
            self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN")
        for bad in ({}, {"max_age_ticks": -1, "purge_revoked": True}, {"max_age_ticks": 5, "purge_revoked": "yes"}, {"max_age_ticks": 5, "purge_revoked": True, "x": 1}, None):
            with self.assertRaises(qale.Refused):
                self.p.apply_retention(self.c["platform:A"], "A", bad, 700)
        with self.assertRaises(qale.Refused):
            self.p.apply_retention(self.c["platform:A"], "A", sim.RETENTION, -3)

    def test_retention_dry_run_changes_nothing_and_purge_leaves_verifiable_tombstones(self):
        self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN")
        before = self.td("A", "records.jsonl").read_bytes()
        dry = self.p.apply_retention(self.c["platform:A"], "A", {"max_age_ticks": 10000, "purge_revoked": True}, 700)
        self.assertEqual((dry["dry_run"], dry["would_purge"]), (True, {"revoked_batch": 600, "expired": 0}))
        self.assertEqual(self.td("A", "records.jsonl").read_bytes(), before)
        done = self.p.apply_retention(self.c["platform:A"], "A", {"max_age_ticks": 10000, "purge_revoked": True}, 700, dry_run=False)
        self.assertEqual(done["purged"], {"revoked_batch": 600, "expired": 0})
        recs = self.p._records(self.p._scope(self.c["A"], "A"), "A")
        self.assertFalse([r for r in recs if r["batch_id"] == "b3"])
        tomb = [json.loads(x) for x in self.td("A", "tombstones.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(tomb), 600)
        self.assertEqual(set(tomb[0]), {"tenant_id", "record_id", "content_sha256", "batch_id", "reason"})  # no feature or label values survive
        self.assertTrue(self.p.verify_provenance(self.c["A"], "A", "v2")["verified"])  # manifests still verify through the tombstone hashes
        self.assertEqual(self.p._batches(self.p._scope(self.c["A"], "A"), "A")["batches"]["b3"]["purged"], 600)
        self.assertEqual(self.p.apply_retention(self.c["platform:A"], "A", {"max_age_ticks": 10000, "purge_revoked": True}, 700)["would_purge"], {"revoked_batch": 0, "expired": 0})

    def test_age_based_retention_never_purges_the_active_models_lineage(self):
        out = self.p.apply_retention(self.c["platform:A"], "A", {"max_age_ticks": 0, "purge_revoked": False}, 100000, dry_run=False)
        remaining = {r["batch_id"] for r in self.p._records(self.p._scope(self.c["A"], "A"), "A")}
        self.assertEqual(remaining, {"b3", "b4"})  # active v2 lineage is protected; v1's older batches expired
        self.assertEqual(out["purged"]["expired"], 600)
        self.assertTrue(self.p.verify_provenance(self.c["A"], "A", "v1")["verified"])  # the retired version stays verifiable
        self.assertTrue(self.p.predict(self.c["A"], "A", [{ACT: 3, SUB: 1}])["available"])

    def test_retention_and_revocation_are_audited_without_learner_identifiers(self):
        self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN")
        self.p.apply_retention(self.c["platform:A"], "A", {"max_age_ticks": 10000, "purge_revoked": True}, 700, dry_run=False)
        text = self.td("A", "events.jsonl").read_text(encoding="utf-8")
        for typ in ("DATASET_REVOKED", "MODEL_REVOKED", "RETENTION_PURGE"):
            self.assertIn(typ, text)
        self.assertNotIn("A-L", text)
        self.assertNotIn("A-p", text)
        self.assertTrue(self.p.verify_events(self.c["A"], "A"))
        ev = [json.loads(x) for x in text.splitlines() if "RETENTION_PURGE" in x][0]
        self.assertEqual((ev["purged_revoked_batch"], ev["simulated"]), (600, True))


if __name__ == "__main__":
    unittest.main()
