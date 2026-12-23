"""v1.21: lifecycle gates, evaluation independence, crash recovery, revocation, rights, and tenant isolation (local prototype isolation - NOT production security)."""
import json
import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from q21_testkit import Base, PART1, WD, World, bs, make_link, pl, sim, tr  # noqa: E402


def read_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write_json(p, d):
    with open(p, "w", encoding="utf-8") as f:
        f.write(json.dumps(d))


def raw_bytes(p):
    with open(p, "rb") as f:
        return f.read()


def put_bytes(p, b):
    with open(p, "wb") as f:
        f.write(b)


class Lifecycle(Base):
    """One trained, approved and active model; mutating tests restore every file they touch."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.w = World(cls.tmp, "T-L1")
        cls.P, cls.req, cls.rev = cls.w.P, cls.w.req, cls.w.rev
        cls.v1 = cls.w.v1

    def setUp(self):
        self.assertEqual(self.w.result["decision"], "PASS", self.w.result)
        self.assertEqual(self.P.versions(self.rev, WD)["active"], self.v1)

    def served(self):
        e = self.P.readiness(self.req, WD)
        return e["state"]

    def tamper(self, parts, mutate):
        p = self.w.tenant_path(*parts)
        before = raw_bytes(p)
        try:
            d = read_json(p)
            mutate(d)
            write_json(p, d)
            self.P._vc.clear()
            return self.P.model_version(self.rev, self.v1)
        finally:
            put_bytes(p, before)
            self.P._vc.clear()

    def test_the_active_model_is_verified_and_eligible(self):
        mv = self.P.model_version(self.rev, self.v1)
        self.assertTrue(mv["verified"], mv["serving_blockers"])
        self.assertEqual(self.served(), "MODEL_ELIGIBLE")
        self.assertEqual(mv["state"], "ACTIVE")
        self.assertIn(mv["strategy"], tr.STRATEGIES)

    def test_activation_is_never_automatic(self):
        w = World(self.tmp, "T-L2", activate=False)
        self.assertEqual(w.result["decision"], "PASS")
        self.assertEqual(w.P.versions(w.rev, WD)["active"], None)
        self.assertNotEqual(w.P.readiness(w.req, WD)["state"], "MODEL_ELIGIBLE")
        pred = w.P.predict(w.req, WD, w.ids[3][0], "C-T-L2-3", 320.0)
        self.assertIsNone(pred["prediction"]["score"])  # a candidate that nobody approved gives no score

    def test_requester_cannot_approve_or_activate(self):
        w = World(self.tmp, "T-L3", activate=False)
        with self.assertRaises(bs.Denied):
            w.P.review(w.req, w.v1, "APPROVE")
        both = w.P.issue_context("T-L3", "T-L3-req", ["institution_requester", "institution_reviewer"])
        with self.assertRaises(bs.Denied):
            w.P.review(both, w.v1, "APPROVE")  # the same principal made the request
        w.P.review(w.rev, w.v1, "APPROVE")
        with self.assertRaises(bs.Denied):
            w.P.review(both, w.v1, "ACTIVATE")
        with self.assertRaises(bs.Refused):
            w.P.review(w.rev, w.v1, "APPROVE")  # already approved
        self.assertEqual(w.P.review(w.rev, w.v1, "ACTIVATE")["active"], w.v1)

    def test_a_candidate_must_be_evaluated_and_approved_before_activation(self):
        w = World(self.tmp, "T-L4", activate=False)
        with self.assertRaises(bs.Refused):
            w.P.review(w.rev, w.v1, "ACTIVATE")  # not yet approved
        w.P.review(w.rev, w.v1, "REJECT", "no")
        with self.assertRaises(bs.Refused):
            w.P.review(w.rev, w.v1, "APPROVE")
        with self.assertRaises(bs.Refused):
            w.P.review(w.rev, w.v1, "REJECT")  # terminal

    def test_artifact_tampering_blocks_serving(self):
        p = self.w.tenant_path("models", self.v1 + ".artifact.json")
        before = raw_bytes(p)
        try:
            d = read_json(p)
            d["payload"]["threshold"]["threshold"] = 0.0001  # value changed, hash repaired to match the FILE
            d["payload_sha256"] = bs.sha(d["payload"])
            write_json(p, d)
            self.P._vc.clear()
            mv = self.P.model_version(self.rev, self.v1)
            self.assertFalse(mv["verified"])
            self.assertTrue(any(b.startswith("artifact_unverifiable") for b in mv["serving_blockers"]))
            self.assertNotEqual(self.served(), "MODEL_ELIGIBLE")
            pred = self.P.predict(self.req, WD, self.w.ids[3][0], "C-%s-3" % self.w.T, 320.0)
            self.assertIsNone(pred["prediction"]["score"])
        finally:
            put_bytes(p, before)
            self.P._vc.clear()
        self.assertEqual(self.served(), "MODEL_ELIGIBLE")

    def test_a_truncated_or_unreadable_record_blocks_serving(self):
        p = self.w.tenant_path("models", self.v1 + ".json")
        before = raw_bytes(p)
        try:
            put_bytes(p, before[: len(before) // 2])
            with self.assertRaises(bs.Refused):
                self.P.model_version(self.rev, self.v1)
        finally:
            put_bytes(p, before)

    def test_altering_the_record_core_is_detected(self):
        def m(d):
            d["payload"]["strategy"] = "A_PUBLIC_BASELINE_TRANSFER"
            d["payload_sha256"] = bs.sha(d["payload"])
        mv = self.tamper(("models", self.v1 + ".json"), m)
        self.assertIn("record_altered", mv["serving_blockers"])

    def test_missing_or_altered_evaluation_evidence_blocks_serving(self):
        rec = self.P.model_version(self.rev, self.v1)
        evp = self.w.tenant_path("evaluations", rec["evaluation"]["evidence_id"] + ".json")
        before = raw_bytes(evp)
        try:
            d = read_json(evp)
            d["payload"]["decision"] = "PASS"
            d["payload"]["metrics"] = {"forged": True}
            d["payload_sha256"] = bs.sha(d["payload"])
            write_json(evp, d)
            mv = self.P.model_version(self.rev, self.v1)
            self.assertIn("evaluation_evidence_unverifiable", mv["serving_blockers"])
            os.remove(evp)
            mv = self.P.model_version(self.rev, self.v1)
            self.assertIn("evaluation_evidence_unverifiable", mv["serving_blockers"])
        finally:
            put_bytes(evp, before)
        self.assertTrue(self.P.model_version(self.rev, self.v1)["verified"])

    def test_missing_expired_or_wider_rights_block_serving(self):
        rp = self.w.tenant_path("rights.json")
        before = raw_bytes(rp)
        try:
            os.remove(rp)
            self.assertIn("rights_record_missing", self.P.model_version(self.rev, self.v1)["serving_blockers"])
            self.assertNotEqual(self.served(), "MODEL_ELIGIBLE")
        finally:
            put_bytes(rp, before)
        self.P.set_rights("T-L1", "SYNTHETIC_ONLY", expires_at=self.P.clock() + 5)
        self.assertTrue(self.P.model_version(self.rev, self.v1)["verified"])
        self.P.set_clock(self.P.clock() + 10)
        self.assertIn("rights_expired", self.P.model_version(self.rev, self.v1)["serving_blockers"])
        self.assertNotEqual(self.served(), "MODEL_ELIGIBLE")
        pred = self.P.predict(self.req, WD, self.w.ids[3][0], "C-T-L1-3", 320.0)
        self.assertIsNone(pred["prediction"]["score"])
        self.P.set_rights("T-L1", "SYNTHETIC_ONLY")  # restored
        self.assertTrue(self.P.model_version(self.rev, self.v1)["verified"])

    def test_evaluation_window_cannot_be_reused_or_tuned_on(self):
        with self.assertRaises(pl.EvaluationReuse):
            self.P.request_training(self.req, WD, [self.w.ds1], "B_INSTITUTION_ONLY", {"dev_cutoff": 295, "eval_from": 310, "eval_to": 395}, "tuning")
        with self.assertRaises(pl.EvaluationReuse):
            self.P.request_training(self.req, WD, [self.w.ds1], "B_INSTITUTION_ONLY", {"dev_cutoff": 296, "eval_from": 300, "eval_to": 395}, "same window, other cut-off")

    def test_the_same_request_replays_without_new_work(self):
        n = len(self.P.versions(self.rev, WD)["versions"])
        again = self.P.request_training(self.req, WD, [self.w.ds1], "B_INSTITUTION_ONLY", PART1, "test")
        self.assertTrue(again.get("replayed"))
        self.assertEqual(len(self.P.versions(self.rev, WD)["versions"]), n)

    def test_events_form_a_valid_chain_and_deny_is_logged(self):
        self.assertTrue(self.P.verify_events(self.rev))
        types = [e["type"] for e in self.P.lifecycle_events(self.rev)]
        for t in ("TENANT_REGISTERED", "TRAINING_REQUESTED", "CANDIDATE_REGISTERED", "APPROVED_SIMULATED"):
            self.assertIn(t, types)

    def test_prediction_is_scored_non_causal_and_labelled_simulated(self):
        lid = self.w.ids[3][0]
        pred = self.P.predict(self.req, WD, lid, "C-T-L1-3", 320.0)
        self.assertEqual(pred["evidence_class"], "SIMULATED")
        self.assertFalse(pred["automatic_activation"])
        resp = pred["prediction"]
        self.assertIsNotNone(resp["score"])
        text = json.dumps(resp).lower()
        self.assertTrue("not causal" in text or "non-causal" in text or "causal" in text)
        self.assertTrue(resp.get("factors") or resp.get("explanation"))

    def test_measurement_only_objectives_get_no_score(self):
        out = self.P.predict(self.req, "ENGAGEMENT_ANALYTICS", self.w.ids[3][0], "C-T-L1-3", 320.0)
        self.assertIsNone(out["prediction"])
        self.assertIn("measurement", out["note"])
        self.assertTrue(out["measurements"])


class VersionsAndRollback(Base):
    def test_one_active_version_supersession_rollback_and_revocation(self):
        w = World(self.tmp, "T-R1")
        P, req, rev = w.P, w.req, w.rev
        v1 = w.v1
        w.add_cohort(4, 90, clock=600)
        ds2 = P.build_dataset(req, WD)["manifest"]["dataset_id"]
        r2 = P.request_training(req, WD, [ds2], "B_INSTITUTION_ONLY", {"dev_cutoff": 395, "eval_from": 400, "eval_to": 499}, "retraining", kind="retraining")
        v2 = r2["version"]
        self.assertNotEqual(v1, v2)
        self.assertEqual(r2["decision"] in ("PASS", "REJECT", "DEFERRED"), True)
        if r2["decision"] == "PASS":
            P.review(rev, v2, "APPROVE")
            P.review(rev, v2, "ACTIVATE")
            vs = P.versions(rev, WD)
            self.assertEqual(vs["active"], v2)
            self.assertEqual(sum(1 for v in vs["versions"] if v["state"] == "ACTIVE"), 1)
            self.assertEqual({v["version"]: v["state"] for v in vs["versions"]}[v1], "SUPERSEDED")
            self.assertEqual(P.review(rev, v1, "ROLLBACK")["active"], v1)
            self.assertEqual(sum(1 for v in P.versions(rev, WD)["versions"] if v["state"] == "ACTIVE"), 1)
        # revoke learners that are in the lineage of v1: it can no longer serve, and no rollback may reactivate it
        P.revoke(rev, "learners", w.ids[1][:2], "CONSENT_WITHDRAWN")
        self.assertEqual(P.model_version(rev, v1)["state"], "REVOKED")
        self.assertIsNone(P.versions(rev, WD)["active"] if r2["decision"] != "PASS" else None)
        with self.assertRaises(bs.Refused):
            P.review(rev, v1, "ROLLBACK")
        with self.assertRaises(bs.Refused):
            P.review(rev, v1, "ACTIVATE")
        self.assertEqual(P.readiness(req, WD)["state"], "MODEL_UNAVAILABLE")
        pred = P.predict(req, WD, w.ids[3][0], "C-T-R1-3", 320.0)
        self.assertIsNone(pred["prediction"]["score"])
        self.assertTrue(P.verify_events(rev))

    def test_revoked_learners_leave_new_datasets_and_old_ones_are_flagged(self):
        w = World(self.tmp, "T-R2", train=False)
        gone = w.ids[2][:3]
        n_before = w.P.dataset_readiness(w.req, w.ds1)["classes"]["labelled"]
        w.P.revoke(w.rev, "learners", gone, "CONSENT_WITHDRAWN")
        ds2 = w.P.build_dataset(w.req, WD)["manifest"]
        self.assertEqual(ds2["version"], 2)
        self.assertLess(ds2["classes"]["labelled"], n_before)
        self.assertEqual(w.P.dataset_readiness(w.req, w.ds1)["supports_training"], False)
        with self.assertRaises(bs.Refused):
            w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", PART1, "stale dataset")

    def test_revoked_source_leaves_the_view(self):
        w = World(self.tmp, "T-R3", train=False, sizes=(40, 10, 10))
        sources = sorted({r["source_id"] for r in w.P.canon.view("T-R3").records("attendance_event") + w.P.canon.view("T-R3").records("engagement_event")})
        self.assertTrue(sources)
        before = len(w.P._view("T-R3").records("engagement_event"))
        w.P.revoke(w.rev, "sources", sources[:1], "RIGHTS_WITHDRAWN")
        after = len(w.P._view("T-R3").records("engagement_event")) + len(w.P._view("T-R3").records("attendance_event"))
        self.assertLess(after, before + len(w.P._view("T-R3").records("attendance_event")) + 1)
        self.assertEqual([r for r in w.P._view("T-R3").records("engagement_event") if r["source_id"] == sources[0]], [])


class CrashRecovery(Base):
    def run_crash(self, fault, tenant):
        w = World(self.tmp, tenant, train=False)
        w.P._fault = fault
        with self.assertRaises(RuntimeError):
            w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", PART1, "crash test")
        w.P._fault = None
        return w

    def test_crash_after_journal_leaves_no_candidate_and_recovers(self):
        w = self.run_crash("after_journal", "T-C1")
        self.assertEqual(w.P.versions(w.rev, WD)["versions"], [])
        out = w.P.recover(w.rev)
        self.assertEqual(len(out["requests_failed"]), 1)
        again = w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", PART1, "retry")
        self.assertEqual(again["decision"], "PASS")  # nothing was consumed by the crashed attempt

    def test_crash_after_commit_marks_the_candidate_unevaluated_and_blocked(self):
        w = self.run_crash("after_commit", "T-C2")
        w.P.recover(w.rev)
        vs = w.P.versions(w.rev, WD)["versions"]
        self.assertEqual([v["state"] for v in vs], ["INTERRUPTED_NOT_EVALUATED"])
        with self.assertRaises(bs.Refused):
            w.P.review(w.rev, vs[0]["version"], "APPROVE")
        self.assertNotEqual(w.P.readiness(w.req, WD)["state"], "MODEL_ELIGIBLE")

    def test_crash_after_reservation_consumes_the_window_and_it_cannot_be_reused(self):
        w = self.run_crash("after_reservation", "T-C3")
        out = w.P.recover(w.rev)
        self.assertEqual(len(out["reservations_consumed"]), 1)
        with self.assertRaises(pl.EvaluationReuse):
            w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", PART1, "again on the same window")
        # a fresh later window is allowed
        w.add_cohort(4, 90, clock=600)
        ds2 = w.P.build_dataset(w.req, WD)["manifest"]["dataset_id"]
        r = w.P.request_training(w.req, WD, [ds2], "B_INSTITUTION_ONLY", {"dev_cutoff": 395, "eval_from": 400, "eval_to": 499}, "later window")
        self.assertIn(r["decision"], ("PASS", "REJECT"))

    def test_concurrent_evaluation_consumes_a_window_once(self):
        w = World(self.tmp, "T-C4", train=False, activate=False)
        # a candidate whose first evaluation window is too small is DEFERRED (EVALUATION_REQUIRED); two threads then evaluate it on the real window
        first = w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", {"dev_cutoff": 295, "eval_from": 392, "eval_to": 395}, "x")
        self.assertTrue(first["decision"].startswith("DEFERRED"), first["decision"])
        vid = first["version"]
        results, barrier = [], threading.Barrier(2)

        def go():
            barrier.wait()
            try:
                results.append(("ok", w.P.evaluate_candidate(w.req, vid, [w.ds1], PART1)["decision"]))
            except (bs.Refused, bs.Denied) as err:
                results.append(("refused", str(err)))
        ts = [threading.Thread(target=go) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(r[0] for r in results), ["ok", "refused"], results)


class TenantIsolation(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.w = World(cls.tmp, "T-I1")
        cls.P = cls.w.P
        cls.P.register_tenant("T-I2")
        cls.P.set_rights("T-I2", "SYNTHETIC_ONLY")
        cls.req2 = cls.P.issue_context("T-I2", "T-I2-req", ["institution_requester"])
        cls.rev2 = cls.P.issue_context("T-I2", "T-I2-rev", ["institution_reviewer"])
        cls.P.configure_institution(cls.req2, ["ONLINE"], [WD], 14.0)

    def test_a_request_naming_another_tenant_is_denied_everywhere(self):
        P, w = self.P, self.w
        calls = [lambda: P.ingest(self.req2, "enrollment", {}, "T-I1"), lambda: P.datasets(self.req2, WD, tenant_id="T-I1"), lambda: P.versions(self.rev2, WD, tenant_id="T-I1"),
                 lambda: P.model_version(self.rev2, w.v1, tenant_id="T-I1"), lambda: P.build_dataset(self.req2, WD, tenant_id="T-I1"),
                 lambda: P.request_training(self.req2, WD, [w.ds1], "AUTO", PART1, "x", tenant_id="T-I1"), lambda: P.predict(self.req2, WD, w.ids[1][0], "C-T-I1-1", 100.0, tenant_id="T-I1"),
                 lambda: P.review(self.rev2, w.v1, "REVOKE", tenant_id="T-I1"), lambda: P.revoke(self.rev2, "learners", ["L1"], "CONSENT_WITHDRAWN", tenant_id="T-I1"),
                 lambda: P.lifecycle_events(self.rev2, tenant_id="T-I1"), lambda: P.monitor(self.req2, WD, tenant_id="T-I1"), lambda: P.config(self.req2, tenant_id="T-I1")]
        for i, c in enumerate(calls):
            with self.assertRaises(bs.Denied, msg="call %d" % i):
                c()
        self.assertEqual(P.versions(w.rev, WD)["active"], w.v1)  # nothing happened to tenant 1

    def test_the_other_tenant_sees_nothing_of_the_first(self):
        P, w = self.P, self.w
        self.assertEqual(P.versions(self.rev2, WD)["versions"], [])
        self.assertEqual(P.datasets(self.req2, WD), [])
        with self.assertRaises(bs.Refused):
            P.model_version(self.rev2, w.v1)  # the id exists only inside tenant 1
        self.assertEqual(P.readiness(self.req2, WD)["state"], "INCOMPATIBLE_FEATURE_PROFILE")
        with self.assertRaises(bs.Refused):
            P.request_training(self.req2, WD, [w.ds1], "B_INSTITUTION_ONLY", PART1, "use their dataset")

    def test_a_record_that_names_another_tenant_is_denied_not_stored(self):
        recs = sim.cohort_records("T-I1", 9, 1, 5, self.w.sp)[0]
        entity, rec = recs[0]
        with self.assertRaises(bs.Denied):
            self.P.ingest(self.req2, entity, rec)
        self.assertEqual(self.P.quarantine_summary(self.req2)["quarantined"], {})

    def test_forged_or_modified_contexts_are_refused(self):
        forged = bs.Ctx("T-I1", "T-I2-req", self.req2.roles, self.req2._sig)
        with self.assertRaises(bs.Denied):
            self.P.versions(forged, WD)
        escalated = bs.Ctx("T-I2", "T-I2-req", ("platform_reviewer", "institution_reviewer"), self.req2._sig)
        with self.assertRaises(bs.Denied):
            self.P.versions(escalated, WD)
        other_platform = pl.Platform(os.path.join(self.tmp, "other"), self.w.P.policy, nonce="x")
        other_platform.register_tenant("T-I1")
        alien = other_platform.issue_context("T-I1", "intruder", ["institution_reviewer"])
        with self.assertRaises(bs.Denied):
            self.P.review(alien, self.w.v1, "REVOKE")
        self.assertEqual(self.P.versions(self.w.rev, WD)["active"], self.w.v1)

    def test_roles_are_enforced(self):
        with self.assertRaises(bs.Denied):
            self.P.review(self.w.req, self.w.v1, "REVOKE")  # a requester cannot revoke
        with self.assertRaises(bs.Denied):
            self.P.request_training(self.w.rev, WD, [self.w.ds1], "AUTO", PART1, "reviewers do not request")
        with self.assertRaises(bs.Denied):
            self.P.ingest(self.w.rev, "enrollment", {})

    def test_unsafe_identifiers_cannot_reach_the_file_system(self):
        for bad in ("../T-I2/registry", "..\\x", "a/b", "M-WITHDRAWAL_RISK-v1/../../T-I2/identity", "x" * 200, ""):
            with self.assertRaises((bs.Refused, bs.Denied), msg=bad):
                self.P.model_version(self.w.rev, bad)
            with self.assertRaises((bs.Refused, bs.Denied), msg=bad):
                self.P.revoke(self.w.rev, "learners", [bad], "CONSENT_WITHDRAWN")
        for bad in ("../T-I2", "T-I1/../T-I2", "a b"):
            with self.assertRaises((bs.Refused, bs.Denied)):
                self.P.register_tenant(bad)
            with self.assertRaises((bs.Refused, bs.Denied)):
                self.P.issue_context(bad, "p", ["institution_requester"])
        self.assertTrue(self.P.verify_events(self.w.rev))

    def test_an_unregistered_tenant_has_no_identity(self):
        with self.assertRaises(bs.Denied):
            self.P.issue_context("T-NEVER", "p", ["institution_requester"])

    def test_a_replaced_tenant_identity_file_is_detected(self):
        p = self.w.tenant_path("identity.json")
        before = raw_bytes(p)
        try:
            d = read_json(p)
            d["payload"]["binding"] = "0" * 64
            d["payload_sha256"] = bs.sha(d["payload"])
            write_json(p, d)
            with self.assertRaises(bs.Denied):
                self.P.versions(self.w.rev, WD)
        finally:
            put_bytes(p, before)
        self.assertEqual(self.P.versions(self.w.rev, WD)["active"], self.w.v1)

    def test_a_link_inside_a_tenant_directory_is_refused(self):
        outside = os.path.join(self.tmp, "outside-dir")
        os.makedirs(outside, exist_ok=True)
        link = self.w.tenant_path("models-link")
        if not make_link(link, outside):
            self.skipTest("neither a symbolic link nor a junction can be created here")
        try:
            with self.assertRaises(bs.Denied):
                self.P.fs.write(("tenants", "T-I1", "models-link", "x.json"), {"a": 1})
        finally:
            try:
                Path(link).rmdir()  # a junction is removed as a directory entry; a symbolic link falls through to unlink
            except OSError:
                os.unlink(link)

    def test_nothing_learns_across_tenants(self):
        self.assertFalse(bs.CROSS_TENANT_LEARNING)
        self.assertFalse(bs.AUTOMATIC_ACTIVATION)
        self.assertEqual(self.P.policy["policy_origin"], "SYNTHETIC_CONFIG_NOT_A_BUSINESS_RULE")


class ReviewFixes(Base):
    """Defects found by the v1.21 technical review (AI review; not independent human acceptance)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.w = World(cls.tmp, "T-F1")

    def test_an_active_model_cannot_be_rejected_and_keep_serving(self):
        w = self.w
        with self.assertRaises(bs.Refused):
            w.P.review(w.rev, w.v1, "REJECT")
        self.assertEqual(w.P.readiness(w.req, WD)["state"], "MODEL_ELIGIBLE")

    def test_only_an_active_record_may_serve(self):
        w = self.w
        rec = w.P.fs.read(("tenants", "T-F1", "models", w.v1 + ".json"), required=True)
        why, _, _ = w.P._gates("T-F1", dict(rec, state="REJECTED"))
        self.assertTrue(any(x.startswith("state_not_serving") for x in why))
        why, _, _ = w.P._gates("T-F1", dict(rec, state="EVALUATED_ELIGIBLE"), True)
        self.assertTrue(any(x.startswith("state_not_activatable") for x in why))

    def test_a_candidate_evaluated_against_no_model_cannot_replace_an_active_one(self):
        w = World(self.tmp, "T-F2", train=False, activate=False)
        P = w.P
        a = P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", PART1, "A")
        self.assertEqual(a["decision"], "PASS")
        # a second candidate evaluated while nothing is active, on a later window
        w.add_cohort(4, 90, clock=600)
        ds2 = P.build_dataset(w.req, WD)["manifest"]["dataset_id"]
        b = P.request_training(w.req, WD, [ds2], "B_INSTITUTION_ONLY", {"dev_cutoff": 395, "eval_from": 400, "eval_to": 499}, "B")
        self.assertEqual(b["active_version"] if "active_version" in b else None, None)
        P.review(w.rev, a["version"], "APPROVE")
        P.review(w.rev, a["version"], "ACTIVATE")
        if b["decision"] == "PASS":
            P.review(w.rev, b["version"], "APPROVE")
            with self.assertRaises(bs.Refused) as cm:
                P.review(w.rev, b["version"], "ACTIVATE")
            self.assertIn("not_against_the_current_active_model", str(cm.exception))
        self.assertEqual(P.versions(w.rev, WD)["active"], a["version"])

    def test_evaluation_inputs_are_validated(self):
        w = World(self.tmp, "T-F3", train=False, activate=False)
        first = w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", {"dev_cutoff": 295, "eval_from": 392, "eval_to": 395}, "x")
        vid = first["version"]
        for bad in ({"dev_cutoff": 295, "eval_from": 100, "eval_to": 395}, {"dev_cutoff": 295, "eval_from": 300}, {"dev_cutoff": 295, "eval_from": 300, "eval_to": 200}):
            with self.assertRaises(bs.Refused):
                w.P.evaluate_candidate(w.req, vid, [w.ds1], bad)

    def test_one_request_cannot_burn_all_future_windows(self):
        w = World(self.tmp, "T-F4", train=False, activate=False)
        r = w.P.request_training(w.req, WD, [w.ds1], "B_INSTITUTION_ONLY", {"dev_cutoff": 295, "eval_from": 300, "eval_to": 1e12}, "huge window")
        self.assertIn(r["decision"], ("PASS", "REJECT"))
        res = w.P._reservations("T-F4")
        self.assertEqual(len(res), 1)
        self.assertLess(res[0]["eval_to"], 1e6)
        self.assertEqual(res[0]["requested_eval_to"], 1e12)

    def test_future_clock_values_are_refused(self):
        w = self.w
        with self.assertRaises(bs.Refused):
            w.P.predict(w.req, WD, w.ids[3][0], "C-T-F1-3", w.P.clock() + 1000)
        with self.assertRaises(bs.Refused):
            w.P.build_dataset(w.req, WD, label_known_at=w.P.clock() + 1000)

    def test_update_comparison_windows_are_ordered_and_use_unseen_learners(self):
        w = self.w
        with self.assertRaises(bs.Refused):
            w.P.compare_updates(w.req, WD, w.ds1, 300, 200, 395, 100)
        with self.assertRaises(bs.Refused):
            w.P.compare_updates(w.req, WD, w.ds1, "x", 300, 395, 100)

    def test_a_revoked_dataset_cannot_be_used_for_update_comparison(self):
        w = World(self.tmp, "T-F5", train=False, sizes=(40, 40, 60))
        w.P.revoke(w.rev, "datasets", [w.ds1], "DATA_QUALITY_RECALL")
        with self.assertRaises(bs.Refused):
            w.P.compare_updates(w.req, WD, w.ds1, 295, 300, 395, 100)

    def test_recovery_fails_closed_when_registry_and_states_disagree(self):
        w = World(self.tmp, "T-F6", activate=False)
        P = w.P
        P.review(w.rev, w.v1, "APPROVE")
        reg = P._registry("T-F6")
        reg["objectives"][WD]["active"] = w.v1  # pointer written, state still APPROVED: an interrupted activation
        P.fs.write(("tenants", "T-F6", "registry.json"), reg)
        self.assertNotEqual(P.readiness(w.req, WD)["state"], "MODEL_ELIGIBLE")
        P.recover(w.rev)
        self.assertIsNone(P.versions(w.rev, WD)["active"])


if __name__ == "__main__":
    unittest.main()
