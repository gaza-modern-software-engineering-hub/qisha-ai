"""v1.17: independent check that a test-run record is bound to the exact source tree under a directory (it does not import tests/run_all.py).
    python -I -B scripts/verify_source_binding.py <tree-root> <run-summary.json>
Recomputes the sorted-path SHA-256 over pipeline, tests, contracts, scripts, fixtures and the packaged files of env/, and compares file count and digest with the
fingerprint written by the test run. Exit 0 = bound, 1 = not bound. Standard library only."""
import hashlib
import json
import sys
from pathlib import Path

DIRS = ("pipeline", "tests", "contracts", "scripts", "fixtures", "env")


def is_source(rel):
    if "__pycache__" in rel or rel.endswith(".pyc"):
        return False
    if rel.startswith("env/"):
        return (rel.startswith("env/dependency-lock") or rel in ("env/environment-report.json", "env/python-version.txt")
                or (rel.count("/") == 1 and rel.startswith("env/research-") and rel.endswith(".requirements.txt")))
    return True


def tree(root):
    root = Path(root)
    files = []
    for d in DIRS:
        base = root / d
        if not base.is_dir():
            continue
        if d == "env":  # local virtual environments are not source and are not walked
            found = list(base.glob("*")) + [q for p in base.glob("dependency-lock*") if p.is_dir() for q in p.rglob("*")]
        else:
            found = list(base.rglob("*"))
        files += [p.relative_to(root).as_posix() for p in sorted(found) if p.is_file()]
    files = [f for f in files if is_source(f)]
    h = hashlib.sha256()
    for rel in files:
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256((root / rel).read_bytes()).digest())
    return h.hexdigest(), len(files), files


def check(root, summary_path):
    fp = json.loads(Path(summary_path).read_text(encoding="utf-8"))["fingerprint"]
    digest, n, _ = tree(root)
    return {"bound": digest == fp["source_tree_sha256"] and n == fp["source_files"], "recorded": {"sha256": fp["source_tree_sha256"], "files": fp["source_files"]},
            "recomputed": {"sha256": digest, "files": n}}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    r = check(sys.argv[1], sys.argv[2])
    print(json.dumps(r, indent=1, sort_keys=True))
    raise SystemExit(0 if r["bound"] else 1)
