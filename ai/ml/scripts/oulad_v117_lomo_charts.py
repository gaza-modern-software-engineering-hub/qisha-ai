"""v1.17 diagnostics, step 3: leave-one-module-out on DEVELOPMENT data (does a model transfer to a module it never saw?) and aggregate SVG charts.
    env/research-venv/Scripts/python.exe -I -B scripts/oulad_v117_lomo_charts.py
Uses the restricted development tables of step 2. Exploratory only; no holdout row. Outputs aggregate JSON and SVG to verification/l2/v117/."""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import oulad_v117_analyze as an  # noqa: E402

OUT = ROOT / "verification" / "l2" / "v117"
S3 = ["f_act_zero_as_observed", "submitted", "no_activity_flag", "clicks_total", "mean_clicks_per_active_day", "sites", "types", "active_weeks", "clicks_wk1", "clicks_wk2", "clicks_wk3", "clicks_wk4",
      "late_minus_early", "max_gap", "days_since_last", "clicks_cv", "assess_due", "submitted_due", "sub_rate", "ontime", "mean_delay"]
SETS = {"S0_v116_two_features": ["f_act_v116", "submitted"], "S3_engagement_and_assessment": S3}


def lomo(dev):
    out = {}
    y_all, mod = dev["y"].to_numpy(), dev["module"].to_numpy()
    for sname, cols in SETS.items():
        for mname in ("LR", "HGB"):
            per = {}
            for m in sorted(set(mod)):
                tr, te = mod != m, mod == m
                X = dev[cols].to_numpy(dtype=float)
                clf = an.models()[mname]()
                clf.fit(X[tr], y_all[tr])
                p = clf.predict_proba(X[te])[:, 1]
                y = y_all[te]
                if y.sum() < an.MINCELL or (1 - y).sum() < an.MINCELL:
                    per[m] = {"suppressed_small_cell": True}
                    continue
                per[m] = {"n": int(te.sum()), "prevalence": float(y.mean()), "ap": float(average_precision_score(y, p)), "auroc": float(roc_auc_score(y, p)),
                          "mean_predicted": float(p.mean())}
            ok = [v for v in per.values() if "ap" in v]
            out["%s|%s" % (sname, mname)] = {"held_out_module": per, "mean_auroc": float(np.mean([v["auroc"] for v in ok])), "min_auroc": float(min(v["auroc"] for v in ok))}
    return out


def svg_bars(path, title, items, vmax=None, ref=None, unit=""):
    """items: list of (label, value, lo, hi). Horizontal bars with optional intervals and a reference line. Plain SVG, no library."""
    vmax = vmax or max((i[3] if i[3] is not None else i[1]) for i in items) * 1.1
    W, LW, row = 760, 250, 22
    H = 50 + row * len(items) + 20
    x = lambda v: LW + (W - LW - 70) * v / vmax
    s = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" font-family="sans-serif" font-size="12">' % (W, H), '<rect width="100%" height="100%" fill="white"/>',
         '<text x="10" y="22" font-size="14" font-weight="bold">%s</text>' % title]
    for i, (lab, v, lo, hi) in enumerate(items):
        y = 40 + i * row
        s.append('<text x="%d" y="%d" text-anchor="end">%s</text>' % (LW - 8, y + 13, lab))
        s.append('<rect x="%d" y="%d" width="%.1f" height="14" fill="#4a7ab5"/>' % (LW, y + 2, x(v) - LW))
        if lo is not None:
            s.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#222" stroke-width="1.5"/>' % (x(lo), x(hi), y + 9, y + 9))
        s.append('<text x="%.1f" y="%d">%.3f%s</text>' % (x(hi if hi is not None else v) + 6, y + 13, v, unit))
    if ref is not None:
        s.append('<line x1="%.1f" x2="%.1f" y1="34" y2="%d" stroke="#c0392b" stroke-dasharray="4 3"/>' % (x(ref), x(ref), H - 18))
        s.append('<text x="%.1f" y="%d" fill="#c0392b">no-skill %.3f</text>' % (x(ref) + 3, H - 6, ref))
    s.append("</svg>")
    path.write_text("\n".join(s), encoding="utf-8", newline="\n")


def main():
    res = {"label": "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "holdout_read": False}
    diag = json.load(open(OUT / "exploratory_diagnostics_v1.17.json", encoding="utf-8"))
    for s in "BJ":
        dev = pd.read_pickle(an.CACHE / ("dev-table-%s.pkl" % s))
        res[s] = lomo(dev)
        D = diag[s]
        comp = D["exploratory_feature_set_comparison"]["results"]
        items = [(k.replace("_", " "), v["ap"], v["ap_ci"][0], v["ap_ci"][1]) for k, v in comp.items() if k.endswith("|LR")]
        svg_bars(OUT / ("feature_sets_ap_%s.svg" % s), "Season %s: development OOF average precision by feature set (logistic regression), exploratory" % s,
                 [(a[0].replace("|LR", ""), a[1], a[2], a[3]) for a in items], ref=D["prevalence"])
        svg_bars(OUT / ("prevalence_by_module_%s.svg" % s), "Season %s: withdrawal rate by module, development" % s,
                 [(m, v["prevalence"], None, None) for m, v in D["by_module"].items() if v["prevalence"] is not None], ref=D["prevalence"])
        z = D["activity_semantics"]
        svg_bars(OUT / ("activity_semantics_%s.svg" % s), "Season %s: share of development enrollments by activity state" % s, [(k, v["share"], None, None) for k, v in z.items()], vmax=1.05)
        lags = D["sensitivity_per_season_visibility"]["lags"]
        svg_bars(OUT / ("visibility_by_lag_%s.svg" % s), "Season %s: share of day<=28 activity visible, by assumed availability delay" % s,
                 [("lag %s days" % k.split("_")[1], lags[k]["visible_share"], None, None) for k in ("lag_0", "lag_7", "lag_14")], vmax=1.1)
    (OUT / "lomo_v1.17.json").write_bytes((json.dumps(res, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    for s in "BJ":
        for k, v in res[s].items():
            print(s, k, "mean AUROC %.3f min %.3f" % (v["mean_auroc"], v["min_auroc"]), {m: (round(x["auroc"], 3), round(x["prevalence"], 3), round(x["mean_predicted"], 3)) for m, x in v["held_out_module"].items() if "auroc" in x})


if __name__ == "__main__":
    sys.exit(main())
