"""F05-01: Positive and negative dependency boundary tests."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHECKER = REPO / "infra" / "check_module_boundaries.py"


class DependencyBoundaryTests(unittest.TestCase):

    def run_checker(self, sources):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "modules"

            for module, source in sources.items():
                directory = root / module
                directory.mkdir(parents=True, exist_ok=True)

                (directory / "example.py").write_text(
                    source,
                    encoding="utf-8",
                )

            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(CHECKER),
                    "--modules-root",
                    str(root),
                ],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_forward_dependency_is_allowed(self):
        result = self.run_checker({
            "m08": "import qisha.modules.m06\n",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_reverse_dependency_is_rejected(self):
        result = self.run_checker({
            "m06": "import qisha.modules.m08\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORBIDDEN_IMPORT", result.stdout + result.stderr)

    def test_circular_dependency_is_rejected(self):
        result = self.run_checker({
            "m08": "import qisha.modules.m06\n",
            "m06": "import qisha.modules.m08\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CYCLE", result.stdout + result.stderr)

    def test_unknown_module_is_rejected(self):
        result = self.run_checker({
            "m06": "import qisha.modules.m16\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UNKNOWN_MODULE", result.stdout + result.stderr)

    def test_unknown_module_from_namespace_is_rejected(self):
        result = self.run_checker({
            "m06": "from qisha.modules import m16\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UNKNOWN_MODULE", result.stdout + result.stderr)

    def test_relative_forward_dependency_is_allowed(self):
        result = self.run_checker({
            "m08": "from ..m06 import contracts\n",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_relative_reverse_dependency_is_rejected(self):
        result = self.run_checker({
            "m06": "from ..m08 import contracts\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORBIDDEN_IMPORT", result.stdout + result.stderr)

    def test_relative_unknown_module_is_rejected(self):
        result = self.run_checker({
            "m06": "from .. import m16\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UNKNOWN_MODULE", result.stdout + result.stderr)



    def test_m03_uses_m02_policy_port(self):
        result = self.run_checker({
            "m03": "import qisha.modules.m02\n",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_m02_does_not_import_m03_implementation(self):
        result = self.run_checker({
            "m02": "import qisha.modules.m03\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORBIDDEN_IMPORT", result.stdout + result.stderr)

    def test_m05_uses_m14_retention_contract(self):
        result = self.run_checker({
            "m05": "import qisha.modules.m14\n",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_m14_does_not_import_m05_hook_implementation(self):
        result = self.run_checker({
            "m14": "import qisha.modules.m05\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORBIDDEN_IMPORT", result.stdout + result.stderr)

    def test_m04_cannot_import_m00(self):
        result = self.run_checker({
            "m04": "import qisha.modules.m00\n",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORBIDDEN_IMPORT", result.stdout + result.stderr)

    def test_m06_can_import_m00(self):
        result = self.run_checker({
            "m06": "import qisha.modules.m00\n",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_reverse_aliases_and_dynamic_import_are_rejected(self):
        for source in (
            "import qisha.modules.m08 as rules",
            "from .. import m08 as rules",
            "from backend.qisha.modules import m08",
            "from qisha import modules as ns\nns.m08",
            "import qisha.modules.m06\nqisha.modules.m08",
            "from importlib import import_module as load\nload('qisha.modules.m08')",
            "__import__('qisha.modules.m08')",
        ):
            with self.subTest(source=source):
                result = self.run_checker({"m06": source})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_declared_public_interface_is_allowed(self):
        result = self.run_checker({
            "m08": "from qisha.modules.m06.contracts import Measurement",
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_private_interface_is_rejected_even_for_allowed_edge(self):
        for source in (
            "import qisha.modules.m06._internal",
            "from qisha.modules.m06 import _internal",
            "from qisha.modules import m06 as measure\nmeasure._internal",
        ):
            with self.subTest(source=source):
                result = self.run_checker({"m08": source})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

if __name__ == "__main__":
    unittest.main()
