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

    def test_exclusive_ownership_covers_the_logical_inventory(self):
        modules = self.map["modules"]
        expected_counts = (2, 8, 6, 7, 14, 6, 9, 3, 4, 6, 2, 3, 2, 2, 3, 2)
        records = []
        for index, count in enumerate(expected_counts):
            owned = modules[f"m{index:02d}"]["owned_logical_records"]
            self.assertEqual(len(owned), count)
            for identifier in owned:
                self.assertRegex(identifier, r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
            records.extend(owned)
        special = self.map["non_record_ownership"]
        self.assertEqual(
            {entry["kind"]: entry["owner"] for entry in special},
            {"derived_view": "m10", "external_store": "m14"},
        )
        all_ids = records + [entry["identifier"] for entry in special]
        self.assertEqual(len(records), 79)
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertIn("core.job", modules["m00"]["owned_logical_records"])
        self.assertIn("core.staff_assignment", modules["m03"]["owned_logical_records"])

    def test_passport_storage_and_cross_module_sql_are_declared(self):
        import re
        owners = {record: name for name, module in self.map["modules"].items()
                  for record in module["owned_logical_records"]}
        storage = {entry["identifier"]: entry for entry in self.map["physical_storage"]}
        owners |= {name: entry["owner"] for name, entry in storage.items()}
        self.assertEqual((storage["core.trainee_account"]["owner"],
                          storage["core.trainee_account"]["implements"]), ("m01", "core.user_account"))
        exception, = [entry for entry in self.map["cross_module_sql_exceptions"] if entry["consumer"] == "m10"]
        self.assertEqual(owners.get("passport.passport_dimension_v", "m10"), "m10")
        sql = (Path(__file__).resolve().parents[1] / exception["migration"]).read_text(encoding="utf-8")
        derived = sql[sql.index("CREATE VIEW passport.passport_dimension_v"):]
        # A name followed by a parenthesis is a function call, except in INSERT INTO table(...).
        used = set(re.findall(r'(?:(?:FROM|JOIN)\s+"?([a-z_0-9]+)"?\.([a-z_0-9]+)\b(?!\())', derived))
        used |= set(re.findall(r'INSERT INTO\s+"?([a-z_0-9]+)"?\.([a-z_0-9]+)', derived))
        foreign = {".".join(name) for name in used} - {"passport.passport_dimension_v"}
        self.assertEqual({entry["identifier"] for entry in exception["objects"]}, foreign)
        for entry in exception["objects"]:
            self.assertRegex(entry["owner"], r"^m[01][0-9]$")
            self.assertEqual(entry["owner"], owners.get(entry["identifier"], entry["owner"]))

    def test_public_interface_policy_matches_checker(self):
        policy = self.map["python_import_policy"]
        self.assertEqual(policy["composition_root"], self.checker.COMPOSITION_ROOT)
        self.assertIs(policy["cross_module_orm_sql"], False)
        for module, info in self.map["modules"].items():
            prefix = f"qisha.modules.{module}"
            self.assertEqual(
                set(info["public_import_paths"]),
                {prefix, *(f"{prefix}.{name}" for name in self.checker.PUBLIC_CHILDREN)},
            )


if __name__ == "__main__":
    unittest.main()
