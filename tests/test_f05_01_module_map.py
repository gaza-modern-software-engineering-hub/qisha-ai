"""F05-01: Module map must stay consistent with the dependency checker."""

import importlib.util
import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MAP_FILE = REPO / "backend" / "qisha" / "architecture" / "module_map.json"
CHECKER_FILE = REPO / "infra" / "check_module_boundaries.py"

# W04-01 section 7.2 lists these functional dependencies, but they are
# integrated through injected ports instead of direct Python imports.
PORT_ONLY = {"m02": {"m03"}}


def load_checker():
    spec = importlib.util.spec_from_file_location(
        "check_module_boundaries", CHECKER_FILE
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ModuleMapTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.map = json.loads(MAP_FILE.read_text(encoding="utf-8"))
        cls.checker = load_checker()

    def test_checker_matches_map_except_documented_ports(self):
        expected = {
            module: set(info["functional_dependencies"])
            - PORT_ONLY.get(module, set())
            for module, info in self.map["modules"].items()
        }
        self.assertEqual(self.checker.ALLOWED_IMPORTS, expected)

    def test_port_only_exceptions_are_documented_contracts(self):
        pairs = {
            (item["consumer"], item["provider"])
            for item in self.map["cross_module_contracts"]
        }
        for consumer, providers in PORT_ONLY.items():
            for provider in providers:
                self.assertIn((consumer, provider), pairs)

    def test_every_module_states_responsibility_and_capabilities(self):
        self.assertEqual(len(self.map["modules"]), 16)
        for module, info in self.map["modules"].items():
            with self.subTest(module=module):
                self.assertTrue(info.get("responsibility", "").strip())
                self.assertTrue(info.get("published_capabilities"))


if __name__ == "__main__":
    unittest.main()
