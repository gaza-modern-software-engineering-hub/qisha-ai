"""Judges a run of tests/run_all.py made from the published tree. Usage: published_tree.py <log dir> [--layers a,b]

Exit 0 only if every error or failure is listed in withheld_material.json with the same cause, every listed one still occurs, only the listed layers are absent,
and every layer passed at least as many tests as recorded. The listed tests are reported as NOT RUN, never as passed."""
import json
import re
import sys
from pathlib import Path


def judge(log_dir, only=None, spec=None):
    spec = spec or json.loads((Path(__file__).with_name("withheld_material.json")).read_text(encoding="utf-8"))
    summary = json.loads((Path(log_dir) / "summary.json").read_text(encoding="utf-8"))
    problems, not_run, passed = [], 0, 0
    layers = {l["layer"]: l for l in summary["layers"]}
    for name in only or sorted(set(spec["minimum_passed"]) | set(spec["absent_layers"]) | set(layers)):
        layer = layers.get(name)
        if layer is None or layer["status"] == "MISSING":
            if name not in spec["absent_layers"]:
                problems.append("layer %s did not run" % name)
            continue
        passed += layer["passed"]
        if layer["passed"] < spec["minimum_passed"].get(name, 0):
            problems.append("layer %s passed %d, expected at least %d" % (name, layer["passed"], spec["minimum_passed"][name]))
        text = (Path(log_dir) / layer["log"]).read_text(encoding="utf-8", errors="replace")
        seen = {}
        for block in re.split(r"^={50,}\r?\n", text, flags=re.M)[1:]:
            found = re.match(r"(?:ERROR|FAIL): [^(]*\(([\w.]+)\)", block)
            if found:
                seen.setdefault(found.group(1), []).append(block.split("\nRan ")[0])
        expected = spec["expected"].get(name, {})
        for test, blocks in sorted(seen.items()):
            if test not in expected or not all(expected[test] in b for b in blocks):
                problems.append("unexpected failure in %s: %s" % (name, test))
            else:
                not_run += 1
        problems += ["listed but no longer failing in %s: %s" % (name, t) for t in sorted(set(expected) - set(seen))]
        if layer["errors"] + layer["failures"] != sum(len(b) for b in seen.values()):
            problems.append("layer %s: the log does not account for every error" % name)
    return problems, passed, not_run


def main(argv):
    only = argv[argv.index("--layers") + 1].split(",") if "--layers" in argv else None
    problems, passed, not_run = judge(argv[0], only)
    print("passed=%d not_run_withheld_material=%d problems=%d" % (passed, not_run, len(problems)))
    for p in problems:
        print("PROBLEM", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
