"""F05-01: Modular monolith structure tests."""

import unittest
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
MODULES_ROOT = REPOSITORY_ROOT / "backend" / "qisha" / "modules"

EXPECTED_MODULES = {
    f"m{number:02d}"
    for number in range(16)
}


class ModuleStructureTests(unittest.TestCase):

    def test_all_sixteen_modules_exist(self):
        actual = (
            {path.name for path in MODULES_ROOT.iterdir()
             if path.is_dir() and path.name != "__pycache__"}
            if MODULES_ROOT.is_dir()
            else set()
        )

        self.assertEqual(
            actual,
            EXPECTED_MODULES,
            "F05-01 requires exactly M00 through M15.",
        )

    def test_modules_are_python_packages(self):
        for module in sorted(EXPECTED_MODULES):
            with self.subTest(module=module):
                package_file = MODULES_ROOT / module / "__init__.py"
                self.assertTrue(
                    package_file.is_file(),
                    f"{module} must be a Python package.",
                )


if __name__ == "__main__":
    unittest.main()