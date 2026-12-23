"""v1.14: a momentarily unresolvable lock path is re-checked; a path that stays outside the tenant directory is still denied."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "pipeline" / "l2" / "adaptive"))
import qale  # noqa: E402
import sim  # noqa: E402


class PathCheckRace(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.p = qale.Platform(os.path.join(self.root, "platform"), sim.POLICY, nonce=sim.NONCE)
        self.d = os.path.join(self.root, "tenant")
        os.makedirs(self.d)
        self.real = os.path.realpath

    def patched(self, wrong_times):
        left = [wrong_times]

        def fake(path):
            if str(path).endswith("tenant.lock") and left[0] > 0:
                left[0] -= 1
                return os.path.join(self.root, "elsewhere", "tenant.lock")
            return self.real(path)
        return mock.patch.object(qale.os.path, "realpath", fake)

    def test_a_transient_mismatch_is_rechecked(self):
        with self.patched(3):
            self.assertEqual(self.p._p(self.d, "tenant.lock"), os.path.join(self.d, "tenant.lock"))

    def test_a_persistent_mismatch_is_still_denied(self):
        with self.patched(10 ** 6), self.assertRaises(qale.Denied) as c:
            self.p._p(self.d, "tenant.lock")
        self.assertEqual(str(c.exception), "path_escape")


if __name__ == "__main__":
    unittest.main()
