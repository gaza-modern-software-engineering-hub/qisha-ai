"""v1.9 research environment tooling: lock structure, closure completeness, authorization gate, no-install guarantee, reference-vs-library comparison logic."""
import os
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import models as md  # noqa: E402
import research_env as re_  # noqa: E402
from test_gate import Base  # noqa: E402
import test_models as tm  # noqa: E402

LOCK = (ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt").read_text(encoding="utf-8")


class Lock(unittest.TestCase):
    def test_the_proposed_v18_lock_is_structurally_complete(self):
        lock = re_.check_lock(LOCK)
        self.assertEqual(len(lock), 10)
        self.assertTrue(all(len(e["hashes"]) >= 1 for e in lock.values()))
        self.assertEqual(lock["scikit-learn"]["version"], "1.9.1")

    def test_closure_gaps_unhashed_and_duplicate_entries_are_refused(self):
        def drop(name):
            out, skip = [], False
            for line in LOCK.splitlines():
                if line.startswith(name + "=="):
                    skip = True
                    continue
                if skip and line.startswith("    --hash"):
                    continue
                skip = False
                out.append(line)
            return "\n".join(out)
        for dep in ("narwhals", "cloudpickle", "tzdata", "scipy"):
            with self.assertRaises(re_.Refused) as cm:
                re_.check_lock(drop(dep))
            self.assertIn(dep, str(cm.exception))
        with self.assertRaises(re_.Refused):
            re_.check_lock(LOCK + "\njoblib==1.6.0 \\\n    --hash=sha256:" + "a" * 64 + "\n")
        with self.assertRaises(re_.Refused):
            re_.check_lock("scikit-learn==1.9.1\n")
        with self.assertRaises(re_.Refused):
            re_.check_lock("scikit-learn>=1.0 \\\n")  # unpinned

    def test_the_v17_incomplete_lock_would_have_been_refused(self):
        old = (ROOT / "env" / "research-v1.7.PROPOSED.requirements.txt").read_text(encoding="utf-8")
        with self.assertRaises(re_.Refused):
            re_.check_lock(old)


class Authorization(Base):
    def test_no_approval_means_no_environment_and_nothing_is_executed(self):
        calls = []
        orig = re_.subprocess.run
        re_.subprocess.run = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("must not run"))
        try:
            with self.assertRaises(re_.Refused) as cm:
                re_.create(os.path.join(self.d, "env"), ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt", sys.executable, {}, self.ctx)
        finally:
            re_.subprocess.run = orig
        self.assertIn("DEPENDENCY_AMENDMENT_APPROVED", str(cm.exception))
        self.assertEqual(calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.d, "env")))

    def test_verified_records_authorize_but_an_unsupported_interpreter_still_refuses(self):
        ev = {n: self.put(n) for n in ("DEPENDENCY_AMENDMENT_APPROVED", "RESEARCH_ENV_AUTHORIZED")}
        self.assertTrue(re_.authorization(ev, self.ctx)["authorized"])
        self.assertEqual(re_.authorization(ev, self.ctx)["authentication"], "NOT_PERFORMED")
        py = sys.executable
        if sys.version_info[:2] != re_.TARGET_PYTHON:
            with self.assertRaises(re_.Refused) as cm:
                re_.create(os.path.join(self.d, "env"), ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt", py, ev, self.ctx)
            self.assertEqual(str(cm.exception), "interpreter_not_cpython_3_13")

    def test_the_commands_use_hash_checking_and_no_dependency_resolution(self):
        cmds = re_.create_commands("E", "L.txt", "py")
        flat = " ".join(cmds[1])
        for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:"):
            self.assertIn(flag, flat)


class Compat(unittest.TestCase):
    def test_report_is_observation_only_and_marks_missing_libraries_not_run(self):
        rep = re_.compat_report(re_.check_lock(LOCK), importer=lambda m: (_ for _ in ()).throw(ImportError(m)))
        self.assertEqual({v["status"] for v in rep.values()}, {"NOT_RUN"})
        class Fake:
            __version__ = "1.9.1"
        rep = re_.compat_report(re_.check_lock(LOCK), importer=lambda m: Fake)
        self.assertEqual(rep["scikit-learn"]["status"], "PASS")
        self.assertEqual(rep["numpy"]["status"], "FAIL")  # version differs from the pin


class Comparison(unittest.TestCase):
    def setUp(self):
        rows, y, L, F = tm.make(n_learners=60, per=2, missing=0.0)
        self.X = [[r["f1"], r["f2"]] for r in rows]
        self.y = y
        m = md.fit_model("M2-logistic", self.X, y, {"C": 1.0, "class_weight": None}, 1)
        self.ref = md.predict_proba(m, self.X)

    def test_identical_scores_pass_and_a_degraded_library_fails(self):
        out = re_.compare(self.ref, list(self.ref), self.y, 1e-9, 0.999999)
        self.assertEqual(out["status"], "PASS")
        rng = random.Random(1)
        noisy = [p + rng.gauss(0, 0.5) for p in self.ref]
        self.assertEqual(re_.compare(self.ref, noisy, self.y, 0.001, 0.99)["status"], "FAIL")

    def test_missing_library_is_not_run_and_tolerances_are_mandatory(self):
        self.assertEqual(re_.compare(self.ref, None, self.y, 0.1, 0.9)["status"], "NOT_RUN")
        with self.assertRaises(TypeError):
            re_.compare(self.ref, self.ref, self.y)
        self.assertIsNone(re_.sklearn_logistic_scores(self.X, self.y, self.X, 1.0, None)) if "sklearn" not in sys.modules and not _has("sklearn") else None


def _has(m):
    try:
        __import__(m)
        return True
    except ImportError:
        return False


if __name__ == "__main__":
    unittest.main()
