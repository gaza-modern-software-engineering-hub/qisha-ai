"""F05-01: Module map must stay consistent with the dependency checker."""

import importlib.util
import json
import re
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

    def test_competency_sql_declares_its_storage_and_every_cross_module_object(self):
        name = "infra/local/053_m10_competency.sql"
        modules = self.map["modules"]
        records = {record: module for module, info in modules.items() for record in info["owned_logical_records"]}
        records.update({entry["identifier"]: entry["owner"] for entry in self.map["non_record_ownership"]})
        storage = {entry["identifier"]: entry for entry in self.map["physical_storage"]}
        for identifier, entry in storage.items():
            self.assertNotIn(identifier, records)
            self.assertEqual(entry["owner"], records[entry["implements"]], identifier)
        known = records | {identifier: entry["owner"] for identifier, entry in storage.items()}
        schemas = "app|audit|competency|core|defs|gov|int001_private|passport"
        root = Path(__file__).resolve().parents[1]
        for name, consumer in (("infra/local/053_m10_competency.sql", "m10"),
                               ("infra/local/053_m10_competency_decisions.sql", "m10"),
                               ("infra/local/059_m10_passport_competency.sql", "m10")):
            sql = (root / name).read_text(encoding="utf-8")
            sql = re.sub(r"'[^'\n]*'", "''", re.sub(r"--[^\n]*", "", sql))
            used = {".".join(found) for found in re.findall(
                r'(?<![\w.])"?(' + schemas + r')"?\.([a-z_][a-z_0-9]*)', sql)}
            own = {item for item in used
                   if item.startswith(("competency.", "passport.")) or known.get(item) == consumer}
            exception, = [entry for entry in self.map["cross_module_sql_exceptions"]
                          if (entry["consumer"], entry["migration"]) == (consumer, name)]
            self.assertEqual(exception["decision"], "QISHA-ENG-CROSS-MODULE-SQL-002")
            listed = {entry["identifier"]: entry for entry in exception["objects"]}
            self.assertEqual(set(listed), used - own, name)
            for identifier, entry in listed.items():
                self.assertEqual(entry["owner"], known.get(identifier), identifier)
                self.assertTrue(entry["access"])
        self.assertEqual(storage["competency"]["owner"], "m10")

    def test_every_physical_object_names_the_migration_that_makes_it(self):
        root = Path(__file__).resolve().parents[1]
        for entry in self.map["physical_storage"]:
            with self.subTest(entry["identifier"]):
                sql = (root / entry["migration"]).read_text(encoding="utf-8")
                name = r'"?\."?'.join(map(re.escape, entry["identifier"].split(".")))
                made = rf'CREATE\s+(OR\s+REPLACE\s+)?{entry["kind"]}\s+(IF\s+NOT\s+EXISTS\s+)?"?{name}\b'
                renamed = rf'ALTER\s+{entry["kind"]}\s[^;]*\sRENAME\s+TO\s+{entry["identifier"].split(".")[-1]}\s*;'
                self.assertRegex(sql, re.compile(f"{made}|{renamed}", re.IGNORECASE))

    def test_passport_migration_touches_only_declared_objects(self):
        import re
        name = "infra/local/050_m10_passport_derivation.sql"
        modules = self.map["modules"]
        owners = {record: module for module, entry in modules.items()
                  for record in entry["owned_logical_records"]}
        storage = {entry["identifier"]: entry for entry in self.map["physical_storage"]}
        self.assertEqual(storage["core.trainee_account"]["owner"], "m01")
        # Physical storage names a real owner: the module that owns the record it implements.
        records = owners | {entry["identifier"]: entry["owner"] for entry in self.map["non_record_ownership"]}
        self.assertEqual(len(storage), len(self.map["physical_storage"]))
        for identifier, entry in storage.items():
            with self.subTest(storage=identifier):
                self.assertIn(entry["owner"], modules)
                self.assertNotIn(identifier, owners)
                self.assertEqual(entry["owner"], records[entry["implements"]])
        known = owners | {identifier: entry["owner"] for identifier, entry in storage.items()}
        self.assertIn("not permitted", self.map["python_import_policy"]["unlisted_cross_module_sql"])

        sql = (Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8")
        sql = re.sub(r"'[^'\n]*'", "''", re.sub(r"--[^\n]*", "", sql))
        schemas = "|".join(("app", "audit", "auth", "core", "decision", "defs", "gov", "import",
                            "int001_private", "m11_private", "measure", "measurement", "passport"))
        boundary = sql.index("CREATE FUNCTION passport.manifest_field")
        for consumer, part in (("m01", sql[:boundary]), ("m10", sql[boundary:])):
            with self.subTest(consumer=consumer):
                # Every qualified name counts: reads, writes, DDL, references and calls.
                used = {".".join(found) for found in re.findall(
                    r'(?<![\w.])"?(' + schemas + r')"?\.([a-z_][a-z_0-9]*)', part)}
                own = {identifier for identifier in used if identifier.startswith("passport.") and consumer == "m10"
                       or known.get(identifier) == consumer}
                exception, = [entry for entry in self.map["cross_module_sql_exceptions"]
                              if (entry["consumer"], entry["migration"]) == (consumer, name)]
                self.assertEqual(exception["status"], "RECORDED_EXCEPTION_BY_ENGINEERING_DECISION")
                self.assertEqual(exception["decision"], "QISHA-ENG-CROSS-MODULE-SQL-001")
                listed = {entry["identifier"]: entry for entry in exception["objects"]}
                self.assertEqual(set(listed), used - own)
                for identifier, entry in listed.items():
                    self.assertEqual(entry["owner"], known.get(identifier))
                    self.assertTrue(entry["access"])

    def test_correction_lineage_sql_declares_every_cross_module_object(self):
        owners = {record: module for module, entry in self.map["modules"].items()
                  for record in entry["owned_logical_records"]}
        known = owners | {entry["identifier"]: entry["owner"] for entry in self.map["physical_storage"]}
        schemas = ("app|audit|competency|core|decision|defs|f05_03_private|gov|import|int001_private|m11_private|"
                   "measure|measurement|passport")
        root = Path(__file__).resolve().parents[1]
        for name, consumer, private in (
                ("062_m06_observation_lineage", "m06", ("measure.", "app.m06_")),
                ("063_m05_batch_commit_record", "m05", ("import.",)),
                ("064_m10_passport_lineage", "m10", ("passport.", "competency.", "app.m10_")),
                ("065_m05_source_correction", "m05", ("import.", "app.m05_")),
                ("066_m09_re_review", "m09", ("decision.", "app.m09_")),
                ("067_m06_run_request", "m06", ("measure.", "app.m06_")),
                ("068_m10_appeals", "m10", ("passport.", "competency.", "app.m10_")),
                ("069_m10_staff_identity", "m10", ("competency.",)),
                ("070_m14_retention_scope", "m14", ("gov.retention_schedule", "app.m14_")),
                ("071_m11_export_history", "m11", ("m11_private.", "app.m11_")),
                ("073_m09_review_independence", "m09", ("decision.",))):
            with self.subTest(name):
                name = f"infra/local/{name}.sql"
                sql = self.checker.sql_text((root / name).read_text(encoding="utf-8"))
                used = {".".join(found) for found in re.findall(
                    r'(?<![\w.])"?(' + schemas + r')"?\.([a-z_][a-z_0-9]*)', sql)}
                own = {item for item in used if known.get(item, consumer if item.startswith(private) else None) == consumer}
                exception, = [entry for entry in self.map["cross_module_sql_exceptions"]
                              if (entry["consumer"], entry["migration"]) == (consumer, name)]
                self.assertEqual(exception["decision"], "QISHA-ENG-CROSS-MODULE-SQL-005")
                listed = {entry["identifier"]: entry for entry in exception["objects"]}
                # The checker rejects a use without a declaration; none is declared that is not used.
                self.assertLessEqual(set(listed), used - own)
                for identifier, entry in listed.items():
                    self.assertEqual(entry["owner"], known.get(identifier), identifier)
                    self.assertTrue(entry["access"])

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
