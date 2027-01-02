"""F05-01 project gate and source-tree rejection evidence."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
CHECKER = REPO / "infra/check_module_boundaries.py"
PROBE = Path("backend/qisha/modules/m06/_f05_01_reverse_edge_probe.py")


def run_checker(*args):
    result = subprocess.run(
        [sys.executable, "-B", str(CHECKER), *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


def write_fixture(root, name, source=""):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def scaffold(root, missing=None):
    write_fixture(root, "backend/qisha/__init__.py")
    write_fixture(root, "backend/qisha/modules/__init__.py")
    for number in range(16):
        module = f"m{number:02d}"
        if module != missing:
            write_fixture(root, f"backend/qisha/modules/{module}/__init__.py")


class ProjectGateTests(unittest.TestCase):
    def test_real_source_tree(self):
        code, output = run_checker()
        self.assertEqual(code, 0, output)

    def test_real_source_tree_rejects_reverse_edge_and_cleans_up(self):
        path = REPO / PROBE
        # Exclusive creation: never remove a file we did not create.
        file = path.open("x", encoding="utf-8")
        try:
            with file:
                file.write("import qisha.modules.m08\n")
            code, output = run_checker()
        finally:
            path.unlink()
        self.assertFalse(path.exists())
        self.assertEqual(code, 1, output)
        self.assertIn("FORBIDDEN_IMPORT", output)
        self.assertIn(PROBE.name, output)
        print(f"F05-01 real-tree probe: checker exit {code}; cleanup confirmed")
        code, output = run_checker()
        self.assertEqual(code, 0, output)
        print(f"F05-01 clean-tree recheck: checker exit {code}")

    def test_project_gate_rejects_incomplete_and_unknown_modules(self):
        for case in ("empty", "missing", "extra", "extra_file"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                if case != "empty":
                    scaffold(root, missing="m06" if case == "missing" else None)
                if case == "extra":
                    write_fixture(root, "backend/qisha/modules/m16/__init__.py",
                                  "from qisha.modules import m06")
                if case == "extra_file":
                    write_fixture(root, "backend/qisha/modules/m16.py")
                code, output = run_checker("--project-root", str(root))
                self.assertEqual(code, 1, output)
                self.assertIn("MODULE_STRUCTURE", output)

    def test_project_gate_rejects_bridges_and_public_reexports(self):
        for bridge in ("backend/qisha/bridge.py", "backend/qisha/modules/m00/contracts.py"):
            with self.subTest(bridge=bridge), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                scaffold(root)
                write_fixture(root, bridge, "from qisha.modules import m08 as recommendations")
                source = (
                    "from qisha import bridge"
                    if bridge.endswith("bridge.py")
                    else "from qisha.modules.m00.contracts import recommendations"
                )
                write_fixture(root, "backend/qisha/modules/m06/work.py", source)
                code, output = run_checker("--project-root", str(root))
                self.assertEqual(code, 1, output)
                self.assertIn("IMPORT_BOUNDARY", output)
                self.assertIn(Path(bridge).name, output)

    def test_interface_delegates_only_to_same_module_inside_a_function(self):
        cases = (
            ("__init__.py", "def project():\n    from .disclosure import project", 0),
            ("ports.py", "def render():\n    from .disclosure import project", 0),
            ("ports.py", "from .disclosure import project", 1),
            ("contracts.py", "def project():\n    from .disclosure import project", 1),
            ("__init__.py", "def render():\n    from ..m15.numbers import format_exact", 1),
            ("ports.py", "def render():\n    from qisha.modules.m15.numbers import format_exact", 1),
            ("ports.py", "def render():\n    from .disclosure import project as internal\n    return internal()", 0),
            ("ports.py", "def render():\n    global public\n    from .disclosure import project as public", 1),
            ("__init__.py", "def render():\n    from .disclosure import project\n    return project", 1),
            ("ports.py", "def render():\n    from .disclosure import project\n    return [project]", 1),
            ("ports.py", "def render():\n    from .disclosure import project\n    return locals()", 1),
            ("ports.py", "def render():\n    from .disclosure import *", 1),
            ("__init__.py", "def render():\n    from ....disclosure import project", 1),
        )
        for filename, source, expected in cases:
            with self.subTest(filename=filename, source=source), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                scaffold(root)
                write_fixture(root, "backend/qisha/modules/m11/disclosure.py")
                write_fixture(root, "backend/qisha/modules/m15/numbers.py")
                write_fixture(root, Path("backend/qisha/modules/m11") / filename, source)
                code, output = run_checker("--project-root", str(root))
                self.assertEqual(code, expected, output)
                if expected:
                    self.assertIn("IMPORT_BOUNDARY", output)
                    self.assertIn(filename, output)

    def test_project_gate_reports_cycle_in_actual_import_edges(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scaffold(root)
            write_fixture(root, "backend/qisha/modules/m08/work.py",
                          "from qisha.modules.m06.contracts import Measurement")
            write_fixture(root, "backend/qisha/modules/m06/work.py",
                          "from qisha.modules.m08.contracts import Recommendation")
            code, output = run_checker("--project-root", str(root))
            self.assertEqual(code, 1, output)
            self.assertIn("CYCLE: m06 -> m08 -> m06", output)

    def test_rejected_interface_imports_still_contribute_cycle_edges(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scaffold(root)
            write_fixture(root, "backend/qisha/modules/m08/ports.py",
                          "def delegate():\n    from ..m06.contracts import Measurement")
            write_fixture(root, "backend/qisha/modules/m06/work.py",
                          "from qisha.modules.m08.ports import delegate")
            code, output = run_checker("--project-root", str(root))
            self.assertEqual(code, 1, output)
            self.assertIn("CYCLE: m06 -> m08 -> m06", output)
            self.assertIn("IMPORT_BOUNDARY", output)

    def test_composition_can_import_public_ports_but_modules_cannot_import_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scaffold(root)
            write_fixture(root, "backend/qisha/composition.py",
                          "from qisha.modules.m02.ports import StaffAssignmentReader")
            code, output = run_checker("--project-root", str(root))
            self.assertEqual(code, 0, output)
            write_fixture(root, "backend/qisha/modules/m06/work.py",
                          "from qisha import composition")
            code, output = run_checker("--project-root", str(root))
            self.assertEqual(code, 1, output)
            self.assertIn("IMPORT_BOUNDARY", output)

    def test_module_code_denies_unauthorized_ml_nlp_imports(self):
        for source in ("import torch as model", "from transformers import pipeline",
                       "import spacy", "import sklearn", "from backend import ai"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                scaffold(root)
                write_fixture(root, "backend/qisha/modules/m07/work.py", source)
                code, output = run_checker("--project-root", str(root))
                self.assertEqual(code, 1, output)
                self.assertIn("ML_NLP_IMPORT", output)

    def test_undeclared_cross_module_sql_is_rejected(self):
        read = "CREATE FUNCTION app.m06_read() RETURNS uuid LANGUAGE sql AS $$ SELECT id FROM %s $$;"
        declared = {"consumer": "m06", "migration": "infra/local/002_m06_new.sql",
                    "objects": [{"identifier": "core.roster_version", "owner": "m03", "access": "read"}]}
        module = "backend/qisha/modules/m06/read.py"
        cases = {
            "own object": (read % "measure.run", "", {}, None),
            "object of the same migration": ("CREATE TABLE measure.extra (id uuid);" + read % "measure.extra", "", {}, None),
            "undeclared": (read % "core.roster_version", "", {}, "002_m06_new.sql uses core.roster_version (m03)"),
            "declared": (read % "core.roster_version", "", {"cross_module_sql_exceptions": [declared]}, None),
            "in a comment": ("-- core.roster_version\n" + read % "measure.run", "", {}, None),
            "after a literal with dashes": ("SELECT '--'; " + read % "core.roster_version", "", {}, "uses core.roster_version (m03)"),
            "in a dynamic statement": ("DO $$ BEGIN EXECUTE 'SELECT id FROM core.roster_version'; END $$;", "", {},
                                       "uses core.roster_version (m03)"),
            "in a rewritten definition": (r"SELECT regexp_replace('', 'FROM core\.roster_version', '');", "", {},
                                          "uses core.roster_version (m03)"),
            "in other letters and spaces": (read % 'CORE . "roster_version"', "", {}, "uses core.roster_version (m03)"),
            "in the text of a comment": ("COMMENT ON TABLE measure.run IS 'Not core.roster_version; it''s apart';", "", {}, None),
            "in a block comment": ("/* core.roster_version, isn't it */" + read % "measure.run", "", {}, None),
            "in small letters in code": (read % "measure.run", 'Q = "select id from core.roster_version"', {},
                                         "m06/read.py uses core.roster_version (m03)"),
            "in a docstring": (read % "measure.run", '"""Select from core.roster_version elsewhere."""', {}, None),
            "owner from its migration": (read % "core.cohort_note", "", {}, "uses core.cohort_note (m03)"),
            "object without an owner": (read % "core.older", "", {}, "uses core.older (no recorded owner)"),
            "new use in code": (read % "measure.run", 'Q = "SELECT id FROM core.roster_version"', {},
                                "m06/read.py uses core.roster_version (m03)"),
            "recorded use in code": (read % "measure.run", 'Q = "SELECT id FROM core.roster_version"',
                                     {"code": {module: ["core.roster_version"]}}, None),
            "recorded use that is gone": (read % "measure.run", "", {"code": {module: ["core.roster_version"]}},
                                          "m06/read.py no longer uses core.roster_version"),
        }
        for name, (migration, code, extra, expected) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                scaffold(root)
                write_fixture(root, module, code)
                write_fixture(root, "infra/local/000_base.sql", "CREATE TABLE core.older (id uuid);")
                write_fixture(root, "infra/local/001_m03_notes.sql", "CREATE TABLE core.cohort_note (id uuid);")
                write_fixture(root, "infra/local/002_m06_new.sql", migration)
                write_fixture(root, "backend/qisha/architecture/module_map.json", json.dumps({
                    "modules": {"m03": {"owned_logical_records": ["core.roster_version"]},
                                "m06": {"owned_logical_records": ["measure.run"]}},
                    "physical_storage": [],
                    "cross_module_sql_exceptions": extra.get("cross_module_sql_exceptions", []),
                    "cross_module_sql_before_rule": {"migrations": ["infra/local/000_base.sql"],
                                                     "code": extra.get("code", {})}}))
                status, output = run_checker("--project-root", str(root))
                self.assertEqual(status, 1 if expected else 0, output)
                self.assertIn(expected or "PASS", output)

    def test_sql_outside_the_modules_is_rejected_as_well(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scaffold(root)
            write_fixture(root, "backend/qisha/composition.py", 'Q = "SELECT id FROM core.roster_version"')
            write_fixture(root, "backend/qisha/architecture/module_map.json", json.dumps({
                "modules": {"m03": {"owned_logical_records": ["core.roster_version"]}}, "physical_storage": [],
                "cross_module_sql_exceptions": [], "cross_module_sql_before_rule": {"migrations": [], "code": {}}}))
            status, output = run_checker("--project-root", str(root))
        self.assertEqual(status, 1, output)
        self.assertIn("backend/qisha/composition.py uses core.roster_version (m03)", output)

    def test_map_records_limits_of_architecture_evidence(self):
        path = REPO / "backend/qisha/architecture/module_map.json"
        module_map = json.loads(path.read_text(encoding="utf-8"))
        evidence = module_map["architecture_fitness"]
        self.assertEqual(evidence["TP-032"]["status"], "PARTIAL")
        self.assertEqual(evidence["TP-110"]["status"], "NOT_RUN")
        self.assertEqual(evidence["TP-191/G-09"]["status"], "PARTIAL")
        self.assertEqual(evidence["dependency_diagram"]["status"], "NOT_DONE")
        self.assertEqual(evidence["dependency_diagram"]["decision_owner"], "Product Owner")
        self.assertEqual(module_map["modules"]["m07"]["triage_mode"], "MANUAL_ONLY")
