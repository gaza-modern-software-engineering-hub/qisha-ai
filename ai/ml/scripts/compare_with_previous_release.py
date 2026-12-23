"""v1.12: run the NEW regression tests against an extracted PREVIOUS release tree and against the current tree; records pass/fail counts only.
Usage: python -I -B scripts/compare_with_previous_release.py <extracted ML_LOCAL dir of previous release> <out.json>
The previous tree is copied into nothing: only the test files are copied INTO it (it is a scratch extraction)."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ["tests/training/test_research_hardening_v112.py", "tests/oulad/test_adapter_quality_v112.py", "tests/oulad/test_oulad_research_hardening_v112.py", "tests/adaptive/test_qale_v112.py"]


def run(tree, t):
    p = subprocess.run([sys.executable, "-I", "-B", str(Path(tree) / t)], capture_output=True, text=True, cwd=str(tree), timeout=900)
    txt = p.stderr + p.stdout
    ran = re.search(r"Ran (\d+) tests", txt)
    fail = re.search(r"FAILED \((.*?)\)", txt)
    n = int(ran.group(1)) if ran else 0
    bad = sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", fail.group(1))) if fail else 0
    if not ran:
        bad = n = 1  # import error: the module could not even load
    return {"tests": n, "not_passing": bad, "passing": n - bad}


def main(prev, out):
    prev = Path(prev)
    for t in TESTS:
        (prev / t).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / t, prev / t)
    rep = {"purpose": "each v1.12 regression test must FAIL on the previous release and PASS on the current tree", "previous": {}, "current": {}}
    for t in TESTS:
        rep["previous"][t] = run(prev, t)
        rep["current"][t] = run(ROOT, t)
    Path(out).write_text(json.dumps(rep, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(rep, indent=1, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
