"""v1.18 POST_HOC check, written AFTER the frozen results were seen: how much of each gain is between-module (module identity leaking through due counts) and how much
is ranking learners WITHIN a module. Uses the saved out-of-fold predictions; fits nothing except a module-only reference. Aggregates only.
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v118_posthoc.py"""
import json
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
RES, OUT = ROOT / "research-RESTRICTED" / "v118", ROOT / "verification" / "l2" / "v118"
SHOW = ["E1_historical", "E3_plus_temporal", "E4_plus_assessment", "E5_plus_missingness", "E7_combined_eligible"]


def within(y, p, mod):
    """Per-module AUROC and AP, then the mean weighted by the number of positives."""
    per = {m: {"n": int((mod == m).sum()), "auroc": float(roc_auc_score(y[mod == m], p[mod == m])), "ap": float(average_precision_score(y[mod == m], p[mod == m])),
               "prevalence": float(y[mod == m].mean())} for m in sorted(set(mod)) if min(y[mod == m].sum(), (1 - y[mod == m]).sum()) >= 10}
    w = np.array([v["prevalence"] * v["n"] for v in per.values()])
    return {"modules": per, "weighted_auroc": float(np.average([v["auroc"] for v in per.values()], weights=w)),
            "weighted_ap": float(np.average([v["ap"] for v in per.values()], weights=w))}


def main():
    res = {"label": "POST_HOC_EXPLORATORY_NOT_IN_FROZEN_PROTOCOL", "seasons": {}}
    for s in "BJ":
        rows = json.loads((RES / ("snapshot-%s-lag0-SUM_ALL_ROWS.json" % s)).read_text(encoding="utf-8"))
        z = np.load(RES / ("oof-%s.npz" % s))
        y = z["y"]
        assert y.tolist() == [r["y"] for r in rows]
        mod = np.array([r["module"] for r in rows])
        module_rate = np.array([y[mod == m].mean() for m in mod])  # in-sample module rate: an upper bound on what module identity alone can do
        S = res["seasons"][s] = {"module_identity_only": {"ap": float(average_precision_score(y, module_rate)), "auroc": float(roc_auc_score(y, module_rate))},
                                 "share_nothing_due_by_module": {m: float(np.mean([r["f"]["F5-NOTHING-DUE"] == 1 for r in rows if r["module"] == m])) for m in sorted(set(mod))},
                                 "within_module": {}}
        for e in SHOW:
            S["within_module"][e] = within(y, z[e + "__LR"], mod)
        groups = {}
        for i, r in enumerate(rows):
            groups.setdefault(r["learner"], []).append(i)
        members, rng, diffs = list(groups.values()), np.random.default_rng(20261210), []
        for _ in range(1000):
            i = np.concatenate([members[j] for j in rng.integers(0, len(members), len(members))])
            a, b = (within(y[i], z[e + "__LR"][i], mod[i]) for e in ("E7_combined_eligible", "E1_historical"))
            diffs.append([a["weighted_ap"] - b["weighted_ap"], a["weighted_auroc"] - b["weighted_auroc"]])
        d = np.array(diffs)
        full = [S["within_module"]["E7_combined_eligible"][k] - S["within_module"]["E1_historical"][k] for k in ("weighted_ap", "weighted_auroc")]
        S["within_module_E7_minus_E1_LR"] = {"ap": {"difference": full[0], "ci": np.quantile(d[:, 0], [0.025, 0.975]).tolist()},
                                             "auroc": {"difference": full[1], "ci": np.quantile(d[:, 1], [0.025, 0.975]).tolist()}}
        print(s, "within E7-E1", S["within_module_E7_minus_E1_LR"])
        print(s, "module-only AP %.4f AUROC %.4f" % (S["module_identity_only"]["ap"], S["module_identity_only"]["auroc"]))
        print(" nothing-due", {m: round(v, 3) for m, v in S["share_nothing_due_by_module"].items()})
        for e, v in S["within_module"].items():
            print("  %-24s within AUROC %.4f AP %.4f" % (e, v["weighted_auroc"], v["weighted_ap"]), {m: round(x["auroc"], 3) for m, x in v["modules"].items()})
    (OUT / "posthoc_within_module_v1.18.json").write_bytes((json.dumps(res, indent=1, sort_keys=True) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
