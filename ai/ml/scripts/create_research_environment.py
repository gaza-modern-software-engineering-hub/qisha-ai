"""Create the isolated research environment (v1.11, TASK 2). Reproducible: run from the package root with an interpreter of your choice for THIS script (it only
orchestrates). The environment itself is created by `research_env.create`, which re-verifies both approvals through the gate at call time and refuses unless the
target interpreter is CPython 3.13 and the hash lock is complete. It installs only the 10 hash-pinned packages (`--require-hashes --no-deps --only-binary=:all:`)
into a NEW empty directory and never touches the existing synthetic test environment.
    python -I -B scripts/create_research_environment.py [--python PATH_TO_CPYTHON_3_13] [--env DIR] [--date YYYY-MM-DD] [--execute]
Without --execute it only reports (dry run). Result JSON: verification/l2/research-environment-result-v1.11.json"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import evidence_discovery as disc  # noqa: E402
import research_env as renv  # noqa: E402

LOCK = ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt"


def version_of(exe):
    try:
        out = subprocess.run([exe, "-I", "-c", "import sys,platform;print('%d.%d.%d|%s' % (sys.version_info[:3] + (platform.python_implementation(),)))"], capture_output=True, text=True, timeout=30)
        return out.stdout.strip() if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def find_interpreters():
    cands = []
    for name in ("python3.13", "python3.13.exe"):
        p = shutil.which(name)
        if p:
            cands.append(p)
    if os.name == "nt":
        try:
            out = subprocess.run(["py", "-0p"], capture_output=True, text=True, timeout=30).stdout
            cands += [ln.split()[-1] for ln in out.splitlines() if ln.strip().startswith("-V:3.13")]
        except (OSError, subprocess.SubprocessError):
            pass
        for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", ""), "C:\\"):
            for sub in (r"Programs\Python\Python313", "Python313", r"Python\Python313"):
                p = os.path.join(base, sub, "python.exe")
                if base and os.path.isfile(p):
                    cands.append(p)
    seen, out = set(), [{"path": "<the interpreter running this script>", "version": version_of(sys.executable)}]
    for c in cands:
        if c not in seen:
            seen.add(c)
            v = version_of(c)
            out.append({"path": c, "version": v})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--python")
    ap.add_argument("--env", default=str(ROOT / "env" / "research-venv"))
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--execute", action="store_true")
    a = ap.parse_args()
    found = disc.discover(str(ROOT), a.date, "retrospective_portability_withdrawal_day28", "OULAD", "NOT_PINNED",
                          artifact_root=str(ROOT), artifacts=dict(disc.LOCK_ARTIFACTS))  # v1.13 R12-06: a lock-bound record is checked against the actual lock
    auth = renv.authorization(found["evidence"], found["ctx"])
    lock = renv.check_lock(LOCK.read_text(encoding="utf-8"))
    interp = [{"path": a.python, "version": version_of(a.python)}] if a.python else find_interpreters()
    ok_interp = next((i for i in interp if i["version"] and i["version"].startswith("3.13.") and i["version"].endswith("|CPython")), None)
    res = {"authorization": auth, "lock": {"packages": len(lock), "structurally_complete": True},
           "interpreters_checked": interp, "approved_python": "CPython 3.13", "environment_dir": os.path.relpath(a.env, ROOT).replace("\\", "/"), "executed": False}
    res["compatibility_in_running_interpreter"] = renv.compat_report(lock)  # observation only; nothing is installed
    res["library_vs_reference_comparison"] = {"status": "NOT_RUN", "reason": "scikit-learn is not importable here and the research environment does not exist yet; "
                                              "tolerances are defined in Research_Environment_Report_v1.11.md and applied by tests/training/test_research_env.py (dry run on synthetic data)"}         if all(v["status"] == "NOT_RUN" for v in res["compatibility_in_running_interpreter"].values()) else {"status": "PENDING_RUN_IN_RESEARCH_ENV"}
    if not auth["authorized"]:
        res["status"] = "BLOCKED_NOT_AUTHORIZED"
    elif ok_interp is None:
        res["status"] = "BLOCKED_NO_CPYTHON_3_13_INTERPRETER"
        res["detail"] = "Only the interpreters listed above exist on this machine. The approved lock contains cp313 wheel hashes, so another Python version cannot install it; installing an interpreter is a separate action and was not performed."
    elif not a.execute:
        res["status"] = "READY_DRY_RUN"
        res["commands"] = [[c if i else "<python>" for i, c in enumerate(cmd)] for cmd in renv.create_commands(a.env, LOCK, ok_interp["path"])]
    else:
        out = renv.create(a.env, LOCK, ok_interp["path"], found["evidence"], found["ctx"])
        out["environment"] = os.path.relpath(out["environment"], ROOT).replace("\\", "/")  # never record an absolute path
        res.update(status="CREATED", executed=True, created=out)
    home = os.path.expanduser("~")
    res["interpreters_checked"] = [dict(i, path=i["path"].replace(home, "<user-profile>").replace("\\", "/")) for i in res["interpreters_checked"]]  # never record a personal path
    print(json.dumps(res, indent=1, sort_keys=True))
    (ROOT / "verification" / "l2" / "research-environment-result-v1.11.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return 0 if res["status"] in ("CREATED", "READY_DRY_RUN") else 3


if __name__ == "__main__":
    sys.exit(main())
