"""v1.17: the independent source-binding check detects a changed, added or removed source file, and ignores caches and local environments. SYNTHETIC tree."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verify_source_binding as vb  # noqa: E402


class Binding(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        for rel, text in (("pipeline/a.py", "x = 1\n"), ("tests/t.py", "pass\n"), ("env/python-version.txt", "3\n"), ("env/research-venv/lib.py", "ignored\n"),
                          ("pipeline/__pycache__/a.pyc", "ignored\n")):
            p = self.d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        digest, n, _ = vb.tree(self.d)
        self.summary = self.d / "summary.json"
        self.summary.write_text(json.dumps({"fingerprint": {"source_tree_sha256": digest, "source_files": n}}), encoding="utf-8")

    def bound(self):
        return vb.check(self.d, self.summary)["bound"]

    def test_local_environments_and_caches_do_not_count_and_the_tree_is_bound(self):
        self.assertTrue(self.bound())
        self.assertEqual(vb.tree(self.d)[1], 3)

    def test_a_changed_added_or_removed_source_file_breaks_the_binding(self):
        (self.d / "pipeline/a.py").write_text("x = 2\n", encoding="utf-8")
        self.assertFalse(self.bound())
        (self.d / "pipeline/a.py").write_text("x = 1\n", encoding="utf-8")
        (self.d / "pipeline/b.py").write_text("", encoding="utf-8")
        self.assertFalse(self.bound())
        (self.d / "pipeline/b.py").unlink()
        (self.d / "tests/t.py").unlink()
        self.assertFalse(self.bound())


if __name__ == "__main__":
    unittest.main()
