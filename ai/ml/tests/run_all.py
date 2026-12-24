"""Portable runner (Windows and Linux): runs every test layer in an isolated interpreter, prints counts, and saves FRESH raw logs. Standard library only.
Usage: python -I -B tests/run_all.py [--log-dir DIR] [--layers a,b]   (exit 1 if any layer fails, is MISSING, or runs fewer tests than its recorded floor).
v1.12: a missing layer directory or an empty layer is a FAILURE (v1.11 silently skipped missing layers). Raw logs + a release/environment fingerprint are written to
verification/runs/<run-id>/ (or --log-dir) so that no historical log is ever presented as current evidence."""
import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# (layer, directory, minimum number of tests that must run - the count of the previous release; a smaller count means tests went missing)
LAYERS = [("unit", "tests/measurement/unit", 24), ("contract", "tests/measurement/contract", 23), ("regression", "tests/measurement/regression", 84),
          ("leakage", "tests/measurement/leakage", 12), ("artifact", "tests/measurement/artifact", 26), ("data_contract", "tests/data_contract", 72),
          ("t01", "tests/t01", 39), ("temporal", "tests/temporal", 34), ("evaluation", "tests/evaluation", 10), ("robustness", "tests/robustness", 14),
          ("integration", "tests/integration", 36), ("oulad", "tests/oulad", 204), ("training", "tests/training", 157), ("adaptive", "tests/adaptive", 178), ("multidomain", "tests/multidomain", 90), ("qale21", "tests/qale21", 96), ("service", "tests/service", 40)]
FINGERPRINT_DIRS = ("pipeline", "tests", "contracts", "scripts", "fixtures", "env", "docker")


def packaged_env(rel):
    """v1.14: under env/ only the files the release builder packages are source; local virtual environments are not (v1.13 counted env/venv, so the extracted tree differed)."""
    return (rel.startswith("env/dependency-lock") or rel in ("env/environment-report.json", "env/python-version.txt")
            or (rel.count("/") == 1 and rel.startswith("env/research-") and rel.endswith(".requirements.txt")))


def source_files(dirs):
    out = []
    for d in dirs:
        base = ROOT / d
        if not base.is_dir():
            continue
        if d == "env":  # v1.18: only the packaged candidates are listed; the local virtual environments are never walked (REV-17-07)
            found = [p for p in base.glob("*")]
            for p in base.glob("dependency-lock*"):
                if p.is_dir():
                    found += list(p.rglob("*"))
        else:
            found = list(base.rglob("*"))
        for p in sorted(found):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_file() and "__pycache__" not in rel and not rel.endswith((".pyc", "/.env")) and (d != "env" or packaged_env(rel)):
                out.append(rel)
    return out


def tree_sha(dirs):
    h = hashlib.sha256()
    files = source_files(dirs)
    for rel in files:
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256((ROOT / rel).read_bytes()).digest())
    return h.hexdigest(), len(files)


def fingerprint():
    src, nfiles = tree_sha(FINGERPRINT_DIRS)
    lock = ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt"
    return {"release": "v1.23", "source_tree_sha256": src, "source_files": nfiles, "python": sys.version.split()[0], "implementation": platform.python_implementation(),
            "platform": platform.system() + "-" + platform.machine(), "linux": platform.system() == "Linux",
            "dependency_lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.exists() else None,
            "linux_status": "RUN_ON_LINUX" if platform.system() == "Linux" else "NOT_RUN_LINUX"}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--log-dir")
    ap.add_argument("--layers")
    a = ap.parse_args(argv)
    fp = fingerprint()
    run_id = "RUN-V123-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + fp["source_tree_sha256"][:6]
    log_dir = Path(a.log_dir) if a.log_dir else ROOT / "verification" / "runs" / run_id
    log_dir.mkdir(parents=True, exist_ok=True)
    only = None
    if a.layers is not None:  # v1.13: an empty or unknown selector is an error, never "run nothing and succeed"
        only = {x.strip() for x in a.layers.split(",")}
        known = {n for n, _d, _f in LAYERS}
        if not a.layers.strip() or "" in only or only - known:
            print("invalid --layers selector; known layers: " + ",".join(n for n, _d, _f in LAYERS) + (" ; unknown: " + ",".join(sorted(only - known)) if only - known else ""))
            return 2
    bad, summary = 0, []
    for name, d, floor in LAYERS:
        if only and name not in only:
            continue
        if not (ROOT / d).is_dir():
            print("%-14s MISSING layer directory %s  FAILED" % (name, d))
            summary.append({"layer": name, "status": "MISSING", "run": 0})
            bad += 1
            continue
        p = subprocess.run([sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", d, "-p", "test_*.py", "-v"], cwd=ROOT, capture_output=True, text=True)
        out = p.stderr + p.stdout
        (log_dir / (name + ".log")).write_text(out, encoding="utf-8", newline="\n")
        m = re.search(r"Ran (\d+) test", out)
        ran = int(m.group(1)) if m else 0
        sk = re.search(r"skipped=(\d+)", out)
        fl = re.search(r"failures=(\d+)", out)
        er = re.search(r"errors=(\d+)", out)
        status = "OK" if p.returncode == 0 else "FAILED"
        if ran < floor:
            status = "FAILED_TOO_FEW_TESTS(floor=%d)" % floor
        passed = ran - (int(sk.group(1)) if sk else 0) - (int(fl.group(1)) if fl else 0) - (int(er.group(1)) if er else 0)
        print("%-14s run=%-4s passed=%-4s skipped=%-3s exit=%d %s" % (name, ran, passed, sk.group(1) if sk else 0, p.returncode, status))
        summary.append({"layer": name, "dir": d, "run": ran, "passed": passed, "skipped": int(sk.group(1)) if sk else 0, "failures": int(fl.group(1)) if fl else 0, "errors": int(er.group(1)) if er else 0,
                        "exit": p.returncode, "status": status, "log": name + ".log", "log_sha256": hashlib.sha256(out.encode("utf-8")).hexdigest()})
        bad += status != "OK"
    totals = {k: sum(s.get(k, 0) for s in summary) for k in ("run", "passed", "skipped", "failures", "errors")}
    rec = {"run_id": run_id, "fingerprint": fp, "layers": summary, "totals": totals, "failed_layers": bad, "not_run": [] if fp["linux"] else ["NOT_RUN_LINUX"],
           "note": "author-run; not independent acceptance"}
    (log_dir / "summary.json").write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print("total run=%d passed=%d skipped=%d failures=%d errors=%d failed_layers=%d  %s  logs: %s" % (totals["run"], totals["passed"], totals["skipped"], totals["failures"], totals["errors"], bad, fp["linux_status"],
                                                                                          log_dir.relative_to(ROOT).as_posix() if log_dir.is_relative_to(ROOT) else "<external>"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
