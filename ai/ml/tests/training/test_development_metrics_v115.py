"""v1.15: every candidate reports the same development metrics, and the streamed activity table gives the same sensitivity counts as the materialized one."""
import sys
import tempfile
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for d in (ROOT / "pipeline" / "l2" / "training", ROOT / "pipeline" / "l2" / "oulad", ROOT / "tests" / "oulad"):
    sys.path.insert(0, str(d))
import adapter as ad  # noqa: E402
import evaluate as ev  # noqa: E402
import models  # noqa: E402
import make_synthetic as ms  # noqa: E402
from common import FULL  # noqa: E402


class DevelopmentMetrics(unittest.TestCase):
    def test_metrics_are_complete_and_match_the_primitive_functions(self):
        y = [1, 0, 1, 0, 0, 1, 0, 0] * 5
        s = [0.9, 0.1, 0.7, 0.4, 0.2, 0.3, 0.6, 0.05] * 5
        learners = ["L%d" % i for i in range(len(y))]
        m = models._development_metrics(y, s, learners, {"dev_resamples": 20, "seed": 3, "dev_tail": 0.05}, "max_f1_on_development_oof")
        for k in ("roc_auc", "roc_auc_interval", "brier", "precision", "recall", "f1", "confusion", "threshold"):
            self.assertIn(k, m)
        self.assertEqual(m["roc_auc"], ev.roc_auc(y, s))
        self.assertEqual(sum(m["confusion"].values()), len(y))

    def test_a_missing_score_is_not_estimable(self):
        self.assertEqual(models._development_metrics([1, 0], [None, 0.2], ["a", "b"], {"dev_resamples": 5, "seed": 1, "dev_tail": 0.05}, "max_f1_on_development_oof"), ev.NOT_ESTIMABLE)


class StreamedSensitivity(unittest.TestCase):
    def test_streamed_and_materialized_activity_give_the_same_counts(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        ms.write(d / "data", ms.build(per=30, pool=200))
        base = {k: v for k, v in FULL.items()}
        a = ad.availability_sensitivity(ad.load_tables(d / "data", stream_vle=False)[0], base)
        b = ad.availability_sensitivity(ad.load_tables(d / "data", stream_vle=True)[0], base)
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
