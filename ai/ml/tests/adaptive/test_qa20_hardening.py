"""v1.11 regressions for the independent QA findings QA-20-01..04 (QA-20-05 is covered by tests/training/test_evidence_discovery.py). Each finding was first reproduced on
the unchanged v1.10 code (verification/l2/qa20/repro_v1_10_defects.py -> repro_v1_10_defects.output.json). Synthetic data only; every approval is SIMULATED."""
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "adaptive"))
sys.path.insert(0, str(ROOT / "tests" / "adaptive"))
import numeric_compare as nc  # noqa: E402
import qale  # noqa: E402
import sim  # noqa: E402
from test_qale_hardening import Scenario, P1, P2, tearDownModule as _teardown  # noqa: E402,F401

SHIFTED = {"dev_cutoff": 190, "eval_from": 200, "eval_to": 320}


def tearDownModule():
    _teardown()


class Fresh(unittest.TestCase):
    """A tenant A with two ingested batches and NO model yet (so the first training request consumes the first evaluation window)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qa20")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "p")
        self.p, self.c = sim.platform(self.root, sim.POLICY, ("A", "B"))
        for t in ("A", "B"):
            self.p.register_source_mapping(self.c[t], t, sim.SCHEMAS[t])
            sim.source_batch(self.p, self.c, t, "b1", sim.gen(t, 300, 1, 5, sim.INSTITUTIONS[t]))
            sim.source_batch(self.p, self.c, t, "b2", sim.gen(t, 300, 2, 5, sim.INSTITUTIONS[t]))

    def td(self, t, *a):
        return Path(self.root, "tenants", t, *a)

    def reg(self, t="A"):
        f = self.td(t, "registry.json")
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"versions": [], "active": None, "evaluation_windows": []}

    def reservations(self, t="A"):
        return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(self.td(t, "evaluations").glob("*.reservation.json"))]

    def crash_after_claim(self):
        orig = self.p._metrics
        self.p._metrics = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated crash"))
        try:
            with self.assertRaises(RuntimeError):
                self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "t", P1)
        finally:
            self.p._metrics = orig


# =============================================================================================================================================
class QA2001EvaluationReservation(Fresh):
    def test_an_interrupted_evaluation_keeps_its_records_consumed_even_when_the_window_boundaries_change(self):
        self.crash_after_claim()
        self.assertEqual([r["status"] for r in self.reservations()], ["RESERVED"])
        for part in (SHIFTED, {"dev_cutoff": 190, "eval_from": 200, "eval_to": 289}, {"dev_cutoff": 190, "eval_from": 195, "eval_to": 320}, P1):
            r = self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "retry", part)
            self.assertIn(r["status"], ("REFUSED_EVALUATION_REUSE", "DEFERRED_INSUFFICIENT_EVALUATION_DATA", "REFUSED_NOT_ELIGIBLE"), part)
            self.assertNotIn(r["status"], ("PENDING_REVIEW", "REJECTED"))
        shifted = self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "retry", SHIFTED)
        self.assertEqual(shifted["status"], "REFUSED_EVALUATION_REUSE")
        self.assertEqual(self.reg()["versions"], [])  # nothing was promoted, nothing was evaluated twice

    def test_the_interrupted_run_is_reconciled_not_released_and_leaves_an_audit_event(self):
        self.crash_after_claim()
        self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "retry", SHIFTED)  # reconciliation happens before the new request is decided
        self.assertEqual([r["status"] for r in self.reservations()], ["CONSUMED_INTERRUPTED"])
        types = [e["type"] for e in self.p.lifecycle_events(self.c["A"], "A")["events"]]
        self.assertIn("EVALUATION_INTERRUPTED_CONSUMED", types)
        self.assertTrue(self.p.verify_events(self.c["A"], "A"))

    def test_a_restarted_platform_object_still_remembers_the_consumed_window(self):
        self.crash_after_claim()
        p2 = qale.Platform(self.root, sim.POLICY, nonce=sim.NONCE)
        c2 = sim.contexts(p2)
        r = p2.request_training(c2["A"], "A", ["b1", "b2"], "initial", "after restart", SHIFTED)
        self.assertEqual(r["status"], "REFUSED_EVALUATION_REUSE")

    def test_explicit_recovery_needs_a_reviewer_and_reports_the_reconciled_cohorts(self):
        self.crash_after_claim()
        req = self.p.authenticate(self.p.register_tenant("A"))  # requester-only credential
        with self.assertRaises(qale.Denied):
            self.p.recover_evaluations(req, "A")
        out = self.p.recover_evaluations(self.c["platform:A"], "A")
        self.assertEqual(len(out["reconciled"]), 1)
        self.assertEqual(self.p.recover_evaluations(self.c["platform:A"], "A"), {"reconciled": []})

    def test_a_crash_before_the_model_artifact_is_written_still_consumes_the_window(self):
        orig = qale.models.serialize
        qale.models.serialize = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated crash"))
        try:
            with self.assertRaises(RuntimeError):
                self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "t", P1)
        finally:
            qale.models.serialize = orig
        self.assertEqual(len(self.reservations()), 1)
        self.assertFalse(list(self.td("A").glob("models/*.json")))
        self.assertEqual(self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "retry", SHIFTED)["status"], "REFUSED_EVALUATION_REUSE")

    def test_a_crash_after_the_decision_but_before_the_registry_write_never_yields_an_active_or_pending_model(self):
        orig = self.p._finish_reservation
        self.p._finish_reservation = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated crash"))
        try:
            with self.assertRaises(RuntimeError):
                self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "t", P1)
        finally:
            self.p._finish_reservation = orig
        self.assertEqual(self.reg()["versions"], [])
        self.assertEqual(self.p.model_availability(self.c["A"], "A")["state"], "MODEL_UNAVAILABLE")
        self.assertEqual(self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "retry", SHIFTED)["status"], "REFUSED_EVALUATION_REUSE")

    def test_concurrent_requests_for_the_same_window_train_exactly_once(self):
        out = []

        def go():
            try:
                out.append(self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "race", P1)["status"])
            except Exception as err:  # noqa: BLE001
                out.append("error:" + type(err).__name__ + ":" + str(err))
        ts = [threading.Thread(target=go) for _ in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        trained = [o for o in out if o in ("PENDING_REVIEW", "REJECTED")]
        self.assertEqual(len(trained), 1, out)
        self.assertTrue(all(o in ("REFUSED_EVALUATION_REUSE", "REFUSED_NOT_ELIGIBLE") for o in out if o not in trained), out)  # a candidate already awaits review, or the window is consumed
        self.assertEqual(len(self.reg()["versions"]), 1)
        self.assertEqual(len(self.reservations()), 1)

    def test_the_reservation_itself_is_atomic_under_concurrency(self):
        d = self.p._scope(self.c["A"], "A")
        rows, _dsv = self.p._usable_rows(d, "A", ["b1", "b2"])
        _dev, evl, _ex = self.p._plan(rows, P1)
        out = []

        def go(i):
            try:
                with self.p._lock(d):
                    self.p._reserve_evaluation(d, "A", self.p._registry(d, "A"), "%064x" % (i + 1), P1, evl, "v%d" % i)
                out.append("ok")
            except qale.EvaluationReuse:
                out.append("refused")
        ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(out), ["ok"] + ["refused"] * 7)
        self.assertEqual(len(self.reservations()), 1)

    def test_a_tampered_reservation_is_detected(self):
        self.crash_after_claim()
        f = next(self.td("A", "evaluations").glob("*.reservation.json"))
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["member_ids"] = []
        f.write_text(qale.canon(doc) + "\n", encoding="utf-8")
        with self.assertRaises(qale.Refused) as cm:
            self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "t", SHIFTED)
        self.assertEqual(str(cm.exception), "reservation_store_altered")

    def test_tenants_have_independent_reservations(self):
        self.crash_after_claim()
        r = self.p.request_training(self.c["B"], "B", ["b1", "b2"], "initial", "t", P1)
        self.assertIn(r["status"], ("PENDING_REVIEW", "REJECTED"))  # A's consumed window never blocks B
        self.assertEqual(len(self.reservations("B")), 1)

    def test_a_stale_lock_of_a_dead_holder_is_removed_and_a_live_lock_blocks(self):
        lock = self.td("A", "tenant.lock")
        lock.write_bytes(b"123")
        old = lock.stat().st_mtime - qale.LOCK_STALE_SECONDS - 5
        os.utime(lock, (old, old))
        self.assertEqual(self.p.request_training(self.c["A"], "A", ["b1", "b2"], "initial", "t", P1)["status"] in ("PENDING_REVIEW", "REJECTED"), True)
        self.assertFalse(lock.exists())
        saved = qale.LOCK_WAIT_SECONDS
        qale.LOCK_WAIT_SECONDS = 0.2
        try:
            lock.write_bytes(b"123")
            with self.assertRaises(qale.Refused) as cm:
                self.p.recover_evaluations(self.c["platform:A"], "A")
            self.assertEqual(str(cm.exception), "tenant_busy")
        finally:
            qale.LOCK_WAIT_SECONDS = saved
            os.unlink(lock)


# =============================================================================================================================================
class QA2002TenantContextIntegrity(Scenario):
    def test_the_context_is_immutable_and_replacement_is_denied_and_audited(self):
        ctx = self.c["A"]
        for name, val in (("tenant", "B"), ("_tenant", "B"), ("roles", ("platform_reviewer",)), ("_sig", "x")):
            with self.assertRaises(qale.Denied):
                setattr(ctx, name, val)
        with self.assertRaises(qale.Denied):
            del ctx._tenant
        self.assertEqual(ctx.tenant, "A")

    def test_bypassing_the_setter_is_detected_by_the_signature_on_every_call(self):
        for field, val in (("_tenant", "B"), ("_roles", ("platform_reviewer", "institution_reviewer", "institution_requester")), ("_principal", "B:staff")):
            ctx = sim.contexts(self.p)["A"]
            object.__setattr__(ctx, field, val)
            with self.assertRaises(qale.Denied):
                self.p.model_availability(ctx, "B" if field == "_tenant" else "A")
        self.assertIn("CONTEXT_TAMPERED_DENIED", self.audit())

    def test_a_context_signed_by_another_platform_instance_is_worthless(self):
        other = qale.Platform(os.path.join(self.tmp, "other"), sim.POLICY, nonce=sim.NONCE)
        other.register_tenant("A")
        forged = sim.contexts(other)["A"]
        with self.assertRaises(qale.Denied):
            self.p.model_availability(forged, "A")

    def test_a_requester_credential_can_never_review_revoke_purge_or_recover(self):
        req = self.p.authenticate(self.p.register_tenant("A"))
        self.assertEqual(req.roles, ("institution_requester",))
        for fn in (lambda: self.p.review(req, "A", "v2", "ROLLBACK", "x"), lambda: self.p.revoke_dataset(req, "A", "b3", "RIGHTS_WITHDRAWN"),
                   lambda: self.p.apply_retention(req, "A", sim.RETENTION, 700), lambda: self.p.recover_evaluations(req, "A")):
            with self.assertRaises(qale.Denied) as cm:
                fn()
            self.assertEqual(str(cm.exception), "role_not_permitted")
        self.assertEqual(self.reg("A")["active"], "v2")
        self.assertIn("ROLE_NOT_PERMITTED_DENIED", self.audit())

    def test_a_reviewer_only_credential_cannot_ingest_or_request_training(self):
        rev = self.c["platform:A"]
        for fn in (lambda: self.p.ingest(rev, "A", "bz", []), lambda: self.p.ingest_source(rev, "A", "bz", "inst-a-sis", 1, []),
                   lambda: self.p.request_training(rev, "A", ["b1"], "retraining", "x", P2), lambda: self.p.register_source_mapping(rev, "A", sim.SCHEMAS["A"])):
            with self.assertRaises(qale.Denied):
                fn()

    def test_the_review_role_cannot_be_supplied_by_the_caller(self):
        with self.assertRaises(TypeError):
            self.p.review(self.c["A"], "A", "v2", "ROLLBACK", "platform_reviewer", "claimed role")
        with self.assertRaises(TypeError):
            self.p.revoke_dataset(self.c["A"], "A", "b3", "RIGHTS_WITHDRAWN", "platform_reviewer")

    def test_the_recorded_actor_is_the_authenticated_role(self):
        self.p.review(self.c["platform:A"], "A", "v2", "ROLLBACK", "simulated")
        ev = self.p.lifecycle_events(self.c["A"], "A")["events"]
        self.assertEqual([e["actor_role"] for e in ev if e["type"] == "ROLLED_BACK"], ["platform_reviewer"])

    def test_principals_are_immutable_and_bound_to_one_tenant(self):
        with self.assertRaises(qale.Refused):
            self.p.issue_credential("A", "A:staff", ("platform_reviewer",))
        with self.assertRaises(qale.Refused):
            self.p.issue_credential("B", "A:staff", ("institution_requester", "institution_reviewer"))
        for bad in ((), ("root",), ("institution_requester", "institution_requester"), "institution_requester", None):
            with self.assertRaises(qale.Refused):
                self.p.issue_credential("A", "A:other", bad)
        with self.assertRaises(qale.Refused):
            self.p.issue_credential("Z", "Z:staff", ("institution_requester",))

    def test_editing_the_principal_registry_does_not_upgrade_an_existing_context(self):
        ctx = self.p.authenticate(self.p.register_tenant("A"))
        f = Path(self.root, "principals.json")
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["A:requester"]["roles"] = ["institution_requester", "platform_reviewer"]
        f.write_text(qale.canon(doc) + "\n", encoding="utf-8")
        with self.assertRaises(qale.Denied) as cm:
            self.p.review(ctx, "A", "v2", "ROLLBACK", "x")
        self.assertEqual(str(cm.exception), "principal_not_current")
        with self.assertRaises(qale.Denied):
            self.p.authenticate(self.p._credential("A", "A:requester", ("institution_requester",)))  # the old credential no longer matches the edited entry

    def test_cross_tenant_requests_and_foreign_contexts_are_still_denied(self):
        with self.assertRaises(qale.Denied):
            self.p.model_availability(self.c["A"], "B")
        with self.assertRaises(qale.Denied):
            self.p.review(self.c["platform:B"], "A", "v1", "APPROVE", "x")


# =============================================================================================================================================
class QA2003SourceProvenance(Scenario):
    def setUp(self):
        super().setUp()
        self.a = self.c["A"]

    def forged(self, n=10, **src):
        rows = sim.gen("A", n, 7, 9, sim.INSTITUTIONS["A"])
        base = {"schema_id": "inst-a-sis", "schema_version": 1, "mapping_sha256": qale.adp.validate_mapping(sim.SCHEMAS["A"])["mapping_sha256"]}
        for r in rows:
            r["source"] = dict(base, **src)
            r["record_id"] = "f-" + r["record_id"]
        return rows

    def test_direct_ingestion_of_an_unregistered_schema_is_rejected(self):
        out = self.p.ingest(self.a, "A", "forged1", self.forged(schema_id="forged-schema", schema_version=99, mapping_sha256="0" * 64))
        self.assertEqual((out["accepted"], out["rejected"]), (0, {"source_mapping_unregistered": 10}))

    def test_a_registered_schema_with_a_wrong_mapping_hash_is_rejected(self):
        out = self.p.ingest(self.a, "A", "forged2", self.forged(mapping_sha256="1" * 64))
        self.assertEqual((out["accepted"], out["rejected"]), (0, {"source_mapping_hash_mismatch": 10}))

    def test_a_registered_version_that_does_not_exist_is_rejected(self):
        out = self.p.ingest(self.a, "A", "forged3", self.forged(schema_version=2))
        self.assertEqual(out["rejected"], {"source_mapping_unregistered": 10})

    def test_valid_canonical_records_with_the_registered_source_are_accepted(self):
        recs = sim.stamp(self.p, self.c, "A", sim.gen("A", 10, 7, 9, sim.INSTITUTIONS["A"]))
        out = self.p.ingest(self.a, "A", "okbatch", recs)
        self.assertEqual((out["accepted"], out["rejected"]), (10, {}))

    def test_a_mapping_of_another_tenant_does_not_validate_this_tenants_records(self):
        recs = sim.stamp(self.p, self.c, "B", sim.gen("A", 10, 7, 9, sim.INSTITUTIONS["A"]))  # B's registered source on A's records
        out = self.p.ingest(self.a, "A", "wrongtenantsource", recs)
        self.assertEqual((out["accepted"], out["rejected"]), (0, {"source_mapping_unregistered": 10}))

    def edit_mapping(self):
        f = self.td("A", "mappings.json")
        doc = json.loads(f.read_text(encoding="utf-8"))
        m = doc["mappings"]["inst-a-sis@1"]["mapping"]
        field = next(iter(m["fields"]))
        m["fields"][field]["unit"] = "hours"  # a manipulated mapping that keeps its registered hash
        f.write_text(qale.canon(doc) + "\n", encoding="utf-8")

    def test_a_manipulated_registered_mapping_is_detected_everywhere(self):
        records_before = self.td("A", "records.jsonl").read_bytes()
        self.edit_mapping()
        out = self.p.ingest(self.a, "A", "afteredit", sim.stamp(self.p, self.c, "A", sim.gen("A", 5, 8, 9, sim.INSTITUTIONS["A"])))
        self.assertEqual(out["rejected"], {"source_mapping_altered": 5})
        with self.assertRaises(qale.Refused) as cm:
            self.p.ingest_source(self.a, "A", "afteredit2", "inst-a-sis", 1, [])
        self.assertEqual(str(cm.exception), "mapping_altered")
        with self.assertRaises(qale.Refused):
            self.p.register_source_mapping(self.a, "A", sim.SCHEMAS["A"])  # an altered entry is never silently overwritten
        with self.assertRaises(qale.Refused) as cm:
            self.p.request_training(self.a, "A", ["b3", "b4"], "retraining", "t", P2)
        self.assertEqual(str(cm.exception), "source_provenance_unverifiable")
        self.assertEqual(self.td("A", "records.jsonl").read_bytes(), records_before)  # historical evidence is untouched

    def test_historical_models_and_records_stay_verifiable_after_a_mapping_edit(self):
        self.edit_mapping()
        self.assertTrue(self.p.verify_provenance(self.a, "A", "v1")["verified"])
        self.assertTrue(self.p.verify_provenance(self.a, "A", "v2")["verified"])
        self.assertEqual(self.p.model_availability(self.a, "A")["state"], "ACTIVE")

    def test_the_source_mapping_hash_is_bound_into_the_training_manifest(self):
        v1 = next(v for v in self.reg("A")["versions"] if v["version"] == "v1")
        man = json.loads(self.td("A", "manifests", v1["train_manifest_sha256"] + ".json").read_text(encoding="utf-8"))
        want = qale.adp.validate_mapping(sim.SCHEMAS["A"])["mapping_sha256"]
        self.assertEqual({s[2] for s in man["source_schemas"]}, {want})

    def reg(self, t):
        return json.loads(self.td(t, "registry.json").read_text(encoding="utf-8"))


# =============================================================================================================================================
def nudge(o, up=True):
    if isinstance(o, float):
        return math.nextafter(o, math.inf if up else -math.inf)
    if isinstance(o, dict):
        return {k: nudge(v, up) for k, v in o.items()}
    if isinstance(o, list):
        return [nudge(v, up) for v in o]
    return o


class QA2004CrossPlatformReproducibility(unittest.TestCase):
    COMMITTED = json.loads((ROOT / "verification" / "l2" / "qale-demo" / "experiment" / "experiment.json").read_text(encoding="utf-8"))

    def test_one_unit_in_the_last_place_on_every_float_is_tolerated(self):
        self.assertEqual(nc.differences(nudge(self.COMMITTED), self.COMMITTED), [])
        self.assertEqual(nc.differences(nudge(self.COMMITTED, False), self.COMMITTED), [])

    def test_a_real_difference_is_not_tolerated(self):
        for rel in (1e-6, 1e-4, 1e-2):
            changed = json.loads(json.dumps(self.COMMITTED))
            t = changed["tenants"]["A"]["strategies"]["B_institution_only"]
            t["average_precision"] = t["average_precision"] * (1 + rel)
            self.assertTrue(nc.differences(changed, self.COMMITTED), rel)

    def test_hashes_counts_identifiers_and_categorical_states_stay_exact(self):
        base = {"digest": "a" * 64, "n": 5, "tenant": "A", "state": "ACTIVE", "ok": True, "none": None, "x": 0.5, "list": [1, 2]}
        self.assertEqual(nc.differences(base, dict(base)), [])
        for k, v in (("digest", "a" * 63 + "b"), ("n", 6), ("tenant", "B"), ("state", "RETIRED"), ("ok", False), ("none", 0), ("list", [1, 2, 3]), ("list", [2, 1])):
            self.assertTrue(nc.differences(dict(base, **{k: v}), base), k)
        self.assertTrue(nc.differences(dict(base, n=5.0), base))  # an int is never accepted for a float or the reverse
        self.assertTrue(nc.differences(dict(base, x=1), base))
        self.assertTrue(nc.differences({k: v for k, v in base.items() if k != "x"}, base))

    def test_stored_and_hashed_floats_are_rounded_so_a_last_bit_difference_does_not_change_a_digest(self):
        for x in (0.1234567891234, 1 / 3, 2 / 3, 17.123456789012, 1e-7 / 3):
            self.assertEqual(qale.sha({"x": x}), qale.sha({"x": math.nextafter(x, math.inf)}), x)
        self.assertNotEqual(qale.sha({"x": 0.5}), qale.sha({"x": 0.5000001}))
        self.assertEqual(qale.stable(qale.stable(1 / 3)), qale.stable(1 / 3))
        self.assertEqual(qale.canon({"i": 7, "b": True, "n": None}), '{"b":true,"i":7,"n":null}')

    def test_the_committed_evidence_is_regenerated_by_the_current_code(self):
        d = tempfile.mkdtemp(prefix="q204")
        self.addCleanup(shutil.rmtree, d, True)
        e = sim.experiment(d)
        nc.assert_evidence_equal(self, json.loads(json.dumps(e, default=str)), self.COMMITTED)


if __name__ == "__main__":
    unittest.main()
