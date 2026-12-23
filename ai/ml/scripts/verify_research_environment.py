"""Verify the created research environment (v1.11): interpreter, installed versions vs the hash lock, import checks, installed-distribution hashes are checked by pip at install time.
Run INSIDE the environment: env/research-venv/Scripts/python.exe -I -B scripts/verify_research_environment.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "training"))
import research_env as renv  # noqa: E402

lock = renv.check_lock((ROOT / "env" / "research-v1.8.PROPOSED.requirements.txt").read_text(encoding="utf-8"))
rep = renv.compat_report(lock)
import importlib.metadata as md  # noqa: E402
installed = {d.metadata["Name"].lower(): d.version for d in md.distributions()}
extra = sorted(set(installed) - set(lock) - {"pip"})
out = {"python": "%d.%d.%d" % sys.version_info[:3], "implementation": sys.implementation.name, "compat": rep, "installed_not_in_lock": extra,
       "status": "PASS" if sys.version_info[:2] == (3, 13) and all(v["status"] == "PASS" or k in ("cloudpickle", "joblib", "threadpoolctl", "narwhals", "tzdata", "python-dateutil") and installed.get(k) == lock[k]["version"] for k, v in rep.items()) and not extra else "FAIL"}
print(json.dumps(out, indent=1, sort_keys=True))
(ROOT / "verification" / "l2" / "research-environment-verification-v1.11.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
