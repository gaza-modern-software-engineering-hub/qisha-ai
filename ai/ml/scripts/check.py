"""Local quality gate (CI-ready). <service-venv>/python -I -B scripts/check.py [--quick]
format/static analysis (ruff, service code), OpenAPI compatibility, then the full test runner (which includes database, security, multi-process and migration tests)."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ["pipeline/l2/service", "tests/service", "scripts/service_demo.py", "scripts/export_openapi.py", "scripts/pg_local.py", "scripts/check.py"]


def main():
    out = Path(tempfile.mkdtemp(prefix="qchk"))
    steps = [("static analysis", [sys.executable, "-I", "-m", "ruff", "check", "--isolated", "--no-cache", "--select", "E4,E7,E9,F", "--line-length", "220", *TARGETS]),
             ("openapi compatibility", [sys.executable, "-I", "-B", "scripts/export_openapi.py", str(out / "openapi.json"), str(out / "comparison.md")])]
    if "--quick" not in sys.argv:
        steps.append(("tests", [sys.executable, "-I", "-B", "tests/run_all.py"]))
    bad = []
    for name, cmd in steps:
        print("==", name, flush=True)
        if subprocess.run(cmd, cwd=ROOT).returncode:
            bad.append(name)
    print("FAILED: " + ", ".join(bad) if bad else "all checks passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
