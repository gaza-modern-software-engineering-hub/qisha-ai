"""Release builder (v1.12). Builds the package from the WORKING TREE with an allowlist and REFUSES to build when a required file is missing, when a banned path or a
personal path/account name is present, or when a required test layer is absent. Standard library only. Deterministic zip (fixed timestamps).
    python -I -B scripts/build_release.py <out.zip> <handover-dir>
Required files: contracts/required-release-files.txt. v1.11 omitted executable tests and contracts because it re-assembled a package from a previous zip plus a short list of
directories; this builder cannot do that."""
import hashlib
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE_DIRS = ("contracts", "fixtures", "pipeline", "planning", "scripts", "tests", "verification", "docker", ".github-proposed")
INCLUDE_ENV = ("env/dependency-lock", "env/environment-report.json", "env/python-version.txt")
BANNED = ("__pycache__", ".pyc", "research-venv", "site-packages", "records.jsonl", "RESTRICTED", "source-extracted", "/references/", ".tmp", "/.env", ".password", ".ruff_cache")
LAYER_DIRS = ("tests/measurement/unit", "tests/measurement/contract", "tests/measurement/regression", "tests/measurement/leakage", "tests/measurement/artifact", "tests/data_contract",
              "tests/t01", "tests/temporal", "tests/evaluation", "tests/robustness", "tests/integration", "tests/oulad", "tests/training", "tests/adaptive", "tests/qale21", "tests/service")
PERSONAL = [bytes([67, 58, 92, 85, 115, 101, 114, 115]).decode(), bytes([67, 58, 47, 85, 115, 101, 114, 115]).decode(), bytes([216, 167, 217, 132, 216, 180, 216, 167, 216, 185, 216, 177]).decode("utf-8")]  # drive-user path (both slashes) and the account name, kept out of source as literals


def collect():
    files = {}
    for d in INCLUDE_DIRS:
        for r, ds, fs in os.walk(ROOT / d):
            ds[:] = [x for x in ds if x != "__pycache__"]
            for f in fs:
                rel = (Path(r) / f).relative_to(ROOT).as_posix()
                files[rel] = (ROOT / rel).read_bytes()
    for p in INCLUDE_ENV:
        pp = ROOT / p
        if pp.is_file():
            files[p] = pp.read_bytes()
        elif pp.is_dir():
            for f in pp.rglob("*"):
                if f.is_file():
                    files[f.relative_to(ROOT).as_posix()] = f.read_bytes()
    for f in ROOT.glob("env/research-*.requirements.txt"):
        files["env/" + f.name] = f.read_bytes()
    return files


def fresh_log_problems(files):
    """v1.13: the packaged test logs must belong to the EXACT source file set being released. The newest run's recorded source-tree hash must equal the hash of the
    tree as it is now, and every packaged run directory must be that run (plus the historical RUN-L2 evidence, which is indexed rather than re-claimed)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("run_all_mod", str(ROOT / "tests" / "run_all.py"))
    ra = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ra)
    runs = sorted(d for d in (ROOT / "verification" / "runs").glob("RUN-V123-*") if (d / "summary.json").is_file())
    if not runs:
        return ["no fresh RUN-V123 test log directory with summary.json"]
    if len(runs) != 1:
        return ["exactly one RUN-V123 log directory must be packaged; found %d" % len(runs)]
    import json
    rec = json.loads((runs[0] / "summary.json").read_text(encoding="utf-8"))
    now, n = ra.tree_sha(ra.FINGERPRINT_DIRS)
    probs = []
    fp = set(ra.source_files(ra.FINGERPRINT_DIRS))
    shipped = {k[len("ML_LOCAL/"):] for k in files if k.split("/")[1] in ra.FINGERPRINT_DIRS}
    probs += ["fingerprinted file not packaged: " + r for r in sorted(fp - shipped)]
    probs += ["packaged source file not fingerprinted: " + r for r in sorted(shipped - fp)]
    if rec["fingerprint"]["source_tree_sha256"] != now or rec["fingerprint"]["source_files"] != n:
        probs.append("test logs are not for this source tree (re-run tests/run_all.py after the last change)")
    if rec.get("failed_layers") or rec["totals"].get("failures") or rec["totals"].get("errors"):
        probs.append("the recorded run has failures")
    return probs


def main():
    out, handover = Path(sys.argv[1]), Path(sys.argv[2])
    files = {"ML_LOCAL/" + k: v for k, v in collect().items() if not any(b in "/" + k for b in BANNED)}
    problems = []
    required = [x.strip() for x in (ROOT / "contracts" / "required-release-files.txt").read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
    problems += ["required file missing: " + r for r in required if "ML_LOCAL/" + r not in files]
    problems += ["required test layer empty or missing: " + d for d in LAYER_DIRS if not any(k.startswith("ML_LOCAL/" + d + "/") and k.endswith(".py") for k in files)]
    problems += fresh_log_problems(files)
    for f in sorted(handover.rglob("*")):
        if f.is_file():
            rel = f.relative_to(handover).as_posix()
            if rel in files or rel == "MANIFEST.sha256" or rel.startswith("ML_LOCAL/"):  # v1.13: a handover file may never collide with a source path or the manifest
                problems.append("packaging collision: " + rel)
                continue
            files[rel] = f.read_bytes()
    problems += ["banned path: " + k for k in files if any(b in "/" + k for b in BANNED)]
    problems += ["personal path in " + k for k, b in files.items() if any(p.encode("utf-8") in b for p in PERSONAL)]
    if problems:
        print("\n".join(problems[:40]))
        return 2
    man = "".join("%s  %s\n" % (hashlib.sha256(b).hexdigest(), n) for n, b in sorted(files.items()))
    if out.exists():
        raise SystemExit("refusing to overwrite " + str(out))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in sorted(files.items()):
            zi = zipfile.ZipInfo(n, (2026, 12, 6, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, b)
        zi = zipfile.ZipInfo("MANIFEST.sha256", (2026, 12, 6, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, man)
    d = hashlib.sha256(out.read_bytes()).hexdigest()
    Path(str(out) + ".sha256").write_text("%s  %s\n" % (d, out.name), encoding="utf-8", newline="\n")
    print(len(files) + 1, "entries", d)
    return 0


if __name__ == "__main__":
    sys.exit(main())
