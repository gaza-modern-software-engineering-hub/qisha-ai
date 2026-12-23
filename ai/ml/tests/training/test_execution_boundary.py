"""v1.8 regression: the v1.7 bypass (caller-supplied may_start) and every way to forge, stale, revoke or mismatch authorization at the execution boundary."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402
import gate  # noqa: E402
from test_gate import DSID, DSVER, MAN, PROT, SEL, Base  # noqa: E402

S7, S8 = "S7_DEVELOPMENT_TRAINING", "S8_HOLDOUT_EVALUATION"


def req(**kw):
    r = {"mode": "RESEARCH", "dataset_manifest_sha256": MAN, "protocol_sha256": PROT, "selection_sha256": SEL, "dataset_version": DSVER}
    r.update(kw)
    return r


class V17Bypass(unittest.TestCase):
    def test_the_old_forged_stage_result_no_longer_works(self):
        forged = {"stage": S7, "may_start": True}
        for bad in (forged, None, {}, {"evidence": {}, "ctx": {}, "request": {}}, {"evidence": {}, "ctx": {"dataset_id": "OULAD"}, "request": {"mode": "RESEARCH"}}):
            with self.assertRaises(ev.Refused):
                ev.fit_prevalence([1, 0], bad)
            with self.assertRaises(ev.Refused):
                ev.fit_rule({"feature": "f", "op": "<=", "value": 1}, bad)


class Boundary(Base):
    def run_of(self, names=None, **rq):
        return {"evidence": self.evidence(names), "ctx": self.ctx, "request": req(**rq)}

    def test_complete_evidence_authorizes_and_is_labelled_structural_only(self):
        m = ev.fit_prevalence([1, 0, 0, 0], self.run_of())
        self.assertEqual(m["p"], 0.25)
        a = m["authorization"]
        self.assertEqual((a["scope"], a["authentication"], a["acceptance"]), ("RESEARCH_AUTHORIZED_STRUCTURAL", "NOT_PERFORMED", "HUMAN_REVIEW_REQUIRED"))

    def test_fabricated_evidence_dicts_are_rejected(self):
        run = self.run_of()
        run["evidence"] = {n: {"status": "APPROVED", "authority": "Test Owner", "basis": "signed", "decision_record_sha256": "a" * 64} for n in gate.ITEMS}
        with self.assertRaises(ev.Refused) as cm:
            ev.fit_prevalence([1, 0], run)
        self.assertIn("evidence_unmet", str(cm.exception))
        run["evidence"] = {n: {"record_path": n.lower() + ".json", "decision_record_sha256": "a" * 64} for n in gate.ITEMS}
        with self.assertRaises(ev.Refused):
            ev.fit_prevalence([1, 0], run)

    def test_authorization_is_revalidated_on_every_call_so_later_revocation_and_tampering_stop_training(self):
        run = self.run_of()
        ev.fit_prevalence([1, 0], run)
        self.ctx["revoked"] = {run["evidence"]["G_ML_03_AUTHORIZED"]["decision_record_sha256"]}
        with self.assertRaises(ev.Refused):
            ev.fit_prevalence([1, 0], run)
        self.ctx["revoked"] = set()
        ev.fit_prevalence([1, 0], run)
        with open(os.path.join(self.d, run["evidence"]["RIGHTS_RECEIPT"]["record_path"]), "ab") as f:
            f.write(b" ")
        with self.assertRaises(ev.Refused):
            ev.fit_prevalence([1, 0], run)

    def test_stale_evidence_is_rejected_when_the_date_passes(self):
        run = self.run_of()
        ev.fit_prevalence([1, 0], run)
        self.ctx["now"] = "2028-06-01"
        with self.assertRaises(ev.Refused):
            ev.fit_prevalence([1, 0], run)

    def test_mismatched_execution_contexts_are_rejected(self):
        run = self.run_of()
        for bad in (dict(protocol_sha256="9" * 64), dict(dataset_manifest_sha256="9" * 64), dict(dataset_version="OTHER"), dict(protocol_sha256=None),
                    dict(mode="research"), dict(mode=None)):
            with self.subTest(bad):
                with self.assertRaises(ev.Refused):
                    ev.fit_prevalence([1, 0], dict(run, request=req(**bad)))
        self.ctx["dataset_id"] = "ACCESS-IT"  # evidence is for another dataset
        with self.assertRaises(ev.Refused):
            ev.fit_prevalence([1, 0], run)

    def test_a_stage_completion_record_is_tied_to_the_real_output_artifact(self):
        run = self.run_of()
        with open(os.path.join(self.d, self.ctx["artifacts"]["PROTOCOL_LOCKED"]), "ab") as f:
            f.write(b" ")  # the lock artifact changed after its record was written
        with self.assertRaises(ev.Refused):
            ev.fit_prevalence([1, 0], run)

    def test_each_missing_item_blocks_training(self):
        for n in gate.stage_items(S7):
            run = self.run_of([x for x in gate.ITEMS if x != n])
            with self.subTest(n):
                with self.assertRaises(ev.Refused):
                    ev.fit_prevalence([1, 0], run)

    def test_holdout_stage_needs_the_frozen_selection_bound_to_the_request(self):
        run = self.run_of()
        gate.authorize_execution(S8, run["evidence"], self.ctx, req())
        with self.assertRaises(gate.NotAuthorized):
            gate.authorize_execution(S8, run["evidence"], self.ctx, req(selection_sha256="8" * 64))
        with self.assertRaises(gate.NotAuthorized):
            gate.authorize_execution(S8, {k: v for k, v in run["evidence"].items() if k != "MODEL_SELECTION_FROZEN"}, self.ctx, req())

    def test_structural_verification_is_never_authentication(self):
        a = gate.authorize_execution(S7, self.evidence(), self.ctx, req())
        self.assertEqual(a["authentication"], "NOT_PERFORMED")


class SyntheticMode(Base):
    def test_synthetic_mode_runs_without_evidence_but_only_on_synthetic_datasets_and_is_labelled(self):
        ctx = {"dataset_id": "SYNTHETIC-OULAD", "dataset_version": "s1"}
        run = {"evidence": {}, "ctx": ctx, "request": {"mode": "SYNTHETIC_TEST"}}
        m = ev.fit_prevalence([1, 0, 0, 1], run)
        self.assertEqual((m["p"], m["authorization"]["scope"], m["authorization"]["research_result"]), (0.5, "SYNTHETIC_TEST_EVIDENCE", False))
        for did in ("OULAD", "SYNTHETICOULAD", None, "synthetic-x"):
            with self.assertRaises(ev.Refused):
                ev.fit_prevalence([1, 0], {"evidence": {}, "ctx": {"dataset_id": did}, "request": {"mode": "SYNTHETIC_TEST"}})

    def test_synthetic_datasets_can_never_pass_as_research(self):
        ctx = dict(self.ctx, dataset_id="SYNTHETIC-OULAD")
        with self.assertRaises(gate.NotAuthorized) as cm:
            gate.authorize_execution(S7, self.evidence(), ctx, req())
        self.assertEqual(cm.exception.code, "synthetic_dataset_is_never_research")


if __name__ == "__main__":
    unittest.main()
