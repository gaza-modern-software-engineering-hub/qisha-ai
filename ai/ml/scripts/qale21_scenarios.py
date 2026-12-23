"""v1.21 driver: runs the SYNTHETIC QALE scenarios A-E and the adaptation experiments, writing JSON evidence to verification/l2/v121/.
Usage: python -I -B scripts/qale21_scenarios.py --workdir DIR [--only A,B,C,D,E,X]   (X = adaptation experiments).
The protocol (policy, seeds, specifications, sizes) is frozen openly in contracts/research-v121-qale.json BEFORE the first run; a changed protocol needs a new freeze, recorded openly.
Everything produced is SIMULATED; nothing validates QISHA at a real institution."""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "qale21"))
import q21_scenarios as sc  # noqa: E402
import q21_sim as sim  # noqa: E402
import q21_platform as pl  # noqa: E402

PROTOCOL_PATH = ROOT / "contracts" / "research-v121-qale.json"
OUT = ROOT / "verification" / "l2" / "v121"
SEEDS = {"A": 5, "B": 6, "C": 7, "D": 8, "E": 9}
EXPERIMENT = {"seeds": [1, 2], "sizes": [60, 150, 300], "test_n": 300}


def protocol():
    return {"protocol": "qale21-synthetic-scenarios/1", "evidence_class": "SIMULATED", "policy": sim.POLICY, "policy_origin": sim.POLICY["policy_origin"], "base_spec": sim.BASE, "scenario_seeds": SEEDS,
            "experiment": EXPERIMENT, "rules": {"strategy_selection": sc.tr.SELECTION_RULE, "promotion": sc.tr.PROMOTION_RULE, "update_modes": sc.tr.UPDATE_RULE},
            "no_real_data": True, "holdout_2014_untouched": True}


def freeze():
    p = protocol()
    text = json.dumps(p, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if PROTOCOL_PATH.exists():
        if PROTOCOL_PATH.read_text(encoding="utf-8") != text:
            raise SystemExit("protocol differs from the frozen protocol: a new freeze must be recorded openly (new file name)")
    else:
        PROTOCOL_PATH.write_text(text, encoding="utf-8", newline="\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--only", default="A,B,C,D,E,X")
    a = ap.parse_args()
    fsha = freeze()
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(a.workdir)
    for name in a.only.split(","):
        d = work / name
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
        if name == "X":
            res = sc.adaptation_experiment(tuple(EXPERIMENT["seeds"]), tuple(EXPERIMENT["sizes"]), EXPERIMENT["test_n"])
        else:
            fn = {"A": sc.scenario_a, "B": sc.scenario_b, "C": sc.scenario_c, "D": sc.scenario_d, "E": sc.scenario_e}[name]
            try:
                res = fn(str(d), SEEDS[name])[0]
            except Exception:
                (OUT / ("scenario_%s_partial_after_error.json" % name)).write_text(json.dumps(sc.Run.last.steps, indent=1, default=str), encoding="utf-8")
                raise
        res["protocol_sha256"] = fsha
        res["environment"] = pl._env_fingerprint()
        (OUT / ("scenario_%s.json" % name)).write_text(json.dumps(res, indent=1, sort_keys=True, default=str), encoding="utf-8", newline="\n")
        print("done", name, res.get("runtime_seconds"), flush=True)


if __name__ == "__main__":
    main()
