"""v1.19 stage 2 (research venv): SEPARATE-OBJECTIVE experiments on the UPV dropout dataset (Zenodo 17239943). EXPLORATORY, not confirmatory.
    env/research-venv/Scripts/python.exe -I -B scripts/upv_v119s2_experiments.py --build | --synthetic | --freeze | --real
The target is institutional dropout of a student (source label A/B, polarity ASSUMED), NOT the T01 course withdrawal of OULAD: it is evaluated as its own objective with a
forward-in-time design (train on earlier academic years, test on a later one, students of the test year removed from training). Nothing here is external validation of T01."""
import hashlib
import json
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import ParameterGrid, ParameterSampler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "upv"))
import upv_adapter as ad  # noqa: E402
import oulad_v118_experiments as ex  # noqa: E402
import oulad_v119_within as w  # noqa: E402
import oulad_v119s2_robust as ob  # noqa: E402
import research_v118 as rv  # noqa: E402
import robust_features as rf  # noqa: E402

RAW = ROOT / "data-RESTRICTED" / "upv-zenodo17239943" / "raw"
CACHE = ROOT / "research-RESTRICTED" / "v119s2"
OUT = ROOT / "verification" / "l2" / "v119s2"
CONFIG = ROOT / "contracts" / "research-v119s2-upv.json"
FREEZE = OUT / "protocol_freeze_upv.json"
PART = OUT / "partial"  # one aggregate file per window and task: an interrupted run resumes (added in a recorded re-freeze; results do not depend on it)
FROZEN_FILES = ["ML-handover-v1.19-stage2/Revised_Evaluation_Protocol.md", "contracts/research-v119s2-upv.json", "pipeline/l2/upv/upv_adapter.py",
                "pipeline/l2/oulad/robust_features.py", "scripts/upv_v119s2_experiments.py", "scripts/oulad_v119s2_robust.py", "scripts/oulad_v119_within.py", "scripts/oulad_v118_experiments.py",
                "pipeline/l2/oulad/research_v118.py", "pipeline/l2/oulad/within_module.py", "verification/l2/v119s2/upv_source_fingerprints.json"]


def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def build(cfg):
    CACHE.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    fingerprints = {}
    for year in cfg["years"]:
        zpath = RAW / ("dataset_%d_hash.zip" % year)
        fingerprints["dataset_%d_hash.zip" % year] = file_sha(zpath)
        z = zipfile.ZipFile(zpath)
        for wname, months in cfg["windows"].items():
            with z.open(z.namelist()[0]) as f:
                recs, cov = ad.student_records(ad.read_rows(f, year, months), year, months)
            (CACHE / ("upv-%d-%s.json" % (year, wname))).write_text(json.dumps(recs, sort_keys=True), encoding="utf-8")
            unobs = sum(1 for v in cov.values() if v < ad.MIN_COURSE_COVERAGE)
            print(year, wname, "students", len(recs), "positives", sum(r["y"] for r in recs), "courses", len(cov), "unobserved courses", unobs, flush=True)
    (OUT / "upv_source_fingerprints.json").write_text(json.dumps({"source": ad.SOURCE, "sha256": fingerprints}, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def load(year, wname, data):
    if data is not None:
        return data[(year, wname)]
    return json.loads((CACHE / ("upv-%d-%s.json" % (year, wname))).read_text(encoding="utf-8"))


def matrix(recs, feats):
    return np.array([[np.nan if r["f"][k] is None else r["f"][k] for k in feats] for r in recs], dtype=float)


def fit_predict(Xtr, ytr, gtr, ltr, Xte, gte, name, grid, seed, binned, bins, inner_k):
    folds = rv.grouped_folds(list(ltr), ytr.tolist(), inner_k, seed)
    folds = np.array(folds)
    tr_idx = np.arange(len(ytr))
    best = None
    for params in ParameterGrid(grid):
        inner = np.full(len(ytr), np.nan)
        for k in range(inner_k):
            a, b = tr_idx[folds != k], tr_idx[folds == k]
            if binned:
                Xa, Xb = ob.fold_matrix(Xtr, gtr, a, a, bins), ob.fold_matrix(Xtr, gtr, a, b, bins)
            else:
                Xa, Xb = Xtr[a], Xtr[b]
            m = ex.estimator(name, params, seed)
            m.fit(Xa, ytr[a])
            inner[b] = m.predict_proba(Xb)[:, 1]
        s = average_precision_score(ytr, inner)
        if best is None or s > best[0]:
            best = (s, params)
    if binned:
        Xt, Xe = ob.fold_matrix(Xtr, gtr, tr_idx, tr_idx, bins), None
        allx = np.vstack([Xtr, Xte])
        gall = np.concatenate([gtr, gte])
        Xt = ob.fold_matrix(allx, gall, np.arange(len(ytr)), np.arange(len(ytr)), bins)
        Xe = ob.fold_matrix(allx, gall, np.arange(len(ytr)), np.arange(len(ytr), len(allx)), bins)
    else:
        keep = ex.observed(Xtr)
        Xt, Xe = Xtr[:, keep], Xte[:, keep]
    m = ex.estimator(name, best[1], seed)
    m.fit(Xt, ytr)
    return m.predict_proba(Xe)[:, 1], best[1]


def task_data(task, wname, data):
    """-> (rows_for_evaluation, train_rows or None, removed). within_year tasks have no separate train rows (nested CV on one year)."""
    if task["kind"] == "within_year":
        return load(task["year"], wname, data), None, 0
    tr = [r for y in task["train"] for r in load(y, wname, data)]
    te = load(task["test"], wname, data)
    removed = 0
    if task["overlap"] == "remove":
        seen = {r["learner"] for r in te}
        removed = sum(1 for r in tr if r["learner"] in seen)
        tr = [r for r in tr if r["learner"] not in seen]
    return te, tr, removed


def year_ok(task, years_allowed):
    used = [task["year"]] if task["kind"] == "within_year" else task["train"] + [task["test"]]
    return all(y in years_allowed for y in used)


def run(cfg, out_dir, data=None):
    seed, bins = cfg["seed"], cfg["bins"]
    G = ob.grids(cfg, seed)
    result = {"label": "SYNTHETIC_MACHINERY_CHECK" if data is not None else "EXPLORATORY_SEPARATE_OBJECTIVE_NOT_T01_NOT_EXTERNAL_VALIDATION", "tasks": {}}
    for wname in cfg["windows"]:
        for task in cfg["tasks"]:
            ck = PART / ("upv-%s-%s-%s.json" % (wname, task["name"], rv.file_sha(FREEZE)[:12] if FREEZE.exists() else "nofreeze"))
            if data is None and ck.exists():
                result["tasks"]["%s|%s" % (wname, task["name"])] = json.loads(ck.read_text(encoding="utf-8"))
                print("resumed", wname, task["name"], flush=True)
                continue
            te, tr, removed = task_data(task, wname, data)
            yte = np.array([r["y"] for r in te])
            gte = np.array([r["group"] for r in te])
            lte = [r["learner"] for r in te]
            T = result["tasks"]["%s|%s" % (wname, task["name"])] = {"kind": task["kind"], "test_rows": len(te), "test_prevalence": float(yte.mean()), "removed_overlapping_students": removed, "results": {}, "differences_vs_S": {}}
            if tr is not None:
                T["train_rows"], T["train_prevalence"] = len(tr), float(np.mean([r["y"] for r in tr]))
            ev = [r["f"]["E-EVENTS-PER-COURSE"] for r in te]
            ok = [i for i, v in enumerate(ev) if v is not None]
            T["polarity_check"] = {"coverage": len(ok) / len(te), "auroc_of_low_engagement_for_label_positive": float(roc_auc_score(yte[ok], [-ev[i] for i in ok])) if len(set(yte[ok])) == 2 else None}
            T["test_state"] = {s: sum(1 for r in te if r["state"] == s) for s in sorted({r["state"] for r in te})}
            boot = ex.resamples(lte, cfg["bootstrap_resamples"], seed)
            splits = rv.nested_splits(lte, yte.tolist(), cfg["outer_folds"], cfg["inner_folds"], seed) if task["kind"] == "within_year" else None
            oof = {}
            for sname, feats in cfg["feature_sets"].items():
                if not year_ok(task, cfg["set_years"].get(sname, cfg["years"])):
                    T["results"]["SKIPPED|%s" % sname] = {"reason": "feature available only in %s" % cfg["set_years"][sname]}
                    continue
                reps = cfg["representations"] if sname in cfg["binned_sets"] else ["raw"]
                ad.check_no_forbidden(feats)
                for rep in reps:
                    Xte = matrix(te, feats)
                    for mname in cfg["models"]["names"]:
                        t = time.time()
                        if task["kind"] == "within_year":
                            p = ex.nested(Xte, yte, splits, mname, G[mname], seed)[0] if rep == "raw" else ob.nested_binned(Xte, yte, gte, splits, mname, G[mname], seed, False, bins)
                            chosen = None
                        else:
                            ytr, gtr, ltr = np.array([r["y"] for r in tr]), np.array([r["group"] for r in tr]), [r["learner"] for r in tr]
                            p, chosen = fit_predict(matrix(tr, feats), ytr, gtr, ltr, Xte, gte, mname, G[mname], seed, rep == "binned_inductive", bins, cfg["inner_folds"])
                        key = "%s|%s|%s" % (rep, sname, mname)
                        oof[key] = p
                        pos_cov = sum(int(yte[gte == g].sum()) for g in set(gte) if yte[gte == g].sum() >= 10 and (gte == g).sum() - yte[gte == g].sum() >= 10) / max(1, int(yte.sum()))
                        T["results"][key] = dict(w.within(yte, p, gte, 0.1), pooled_ap=float(average_precision_score(yte, p)), pooled_ap_ci=ex.interval([average_precision_score(yte[i], p[i]) for i in boot]),
                                                 auroc=float(roc_auc_score(yte, p)), brier=float(brier_score_loss(yte, p)), calibration=ex.calibration(p, yte),
                                                 budgets={str(b): rv.at_budget(p.tolist(), yte.tolist(), b) for b in cfg["budgets"]}, chosen=chosen, n_features=len(feats),
                                                 share_of_positives_in_evaluated_groups=pos_cov, seconds=round(time.time() - t, 1))
                        print(wname, task["name"], key, "AP %.4f within %.4f" % (T["results"][key]["pooled_ap"], T["results"][key]["ap"]), flush=True)
            T["prevalence_ap"] = float(yte.mean())
            for key, p in oof.items():
                rep, sname, mname = key.split("|")
                base_name = cfg["baseline_of"].get(sname)
                if base_name is None or "%s|%s|%s" % (rep, base_name, mname) not in oof:
                    continue
                base = oof["%s|%s|%s" % (rep, base_name, mname)]
                dp = [average_precision_score(yte[i], p[i]) - average_precision_score(yte[i], base[i]) for i in boot]
                rec = {"baseline": base_name, "pooled_ap_difference": float(average_precision_score(yte, p) - average_precision_score(yte, base)), "pooled_ci": ex.interval(dp), "pooled_p": rf.bootstrap_p(dp),
                       "within_ap_difference": float(ob.wap(yte, p, gte) - ob.wap(yte, base, gte)), "within_ci": "primary only"}
                if key == cfg["primary_comparison"]["key"] and wname == cfg["primary_comparison"]["window"] and task["name"] in cfg["primary_comparison"]["tasks"]:
                    big = ex.resamples(lte, cfg["primary_resamples"], seed + 99)
                    dd = [x for x in (ob.wap(yte[i], p[i], gte[i]) - ob.wap(yte[i], base[i], gte[i]) for i in big) if x == x]
                    rec.update({"within_ci": ex.interval(dd), "within_p": rf.bootstrap_p(dd), "resamples": len(dd)})
                T["differences_vs_S"][key] = rec
            if data is None:
                PART.mkdir(parents=True, exist_ok=True)
                ck.write_text(json.dumps(T, sort_keys=True), encoding="utf-8")
    pk, pw = cfg["primary_comparison"]["key"], cfg["primary_comparison"]["window"]
    names = ["%s|%s" % (pw, n) for n in cfg["primary_comparison"]["tasks"]]
    raw = [result["tasks"][n]["differences_vs_S"][pk]["within_p"] for n in names]
    adj = rf.holm(raw)
    result["primary_comparison"] = {"key": pk, "window": pw, "tasks": {n: {"within_p": raw[i], "holm_p": adj[i], "difference": result["tasks"][n]["differences_vs_S"][pk]["within_ap_difference"],
                                                                         "ci": result["tasks"][n]["differences_vs_S"][pk]["within_ci"]} for i, n in enumerate(names)}}
    sec = [(n, k) for n in result["tasks"] for k in result["tasks"][n]["differences_vs_S"] if "within_p" not in result["tasks"][n]["differences_vs_S"][k]]
    sadj = rf.holm([result["tasks"][n]["differences_vs_S"][k]["pooled_p"] for n, k in sec])
    for (n, k), a in zip(sec, sadj):
        result["tasks"][n]["differences_vs_S"][k]["pooled_holm_p_secondary_family"] = a
    result["secondary_family_size"] = len(sec)
    result["primary_criterion_met"] = all(x["holm_p"] < 0.05 and x["ci"][0] > 0 for x in result["primary_comparison"]["tasks"].values())
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "upv_v1.19s2.json").write_bytes((json.dumps(result, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    return result


def synthetic(cfg):
    rng = np.random.default_rng(3)
    data = {}
    for y in cfg["years"]:
        for wname in cfg["windows"]:
            recs = []
            for i in range(600):
                lab = int(rng.random() < 0.1)
                ev = float(rng.poisson(20 - 8 * lab))
                recs.append({"learner": "s%d" % (i + 540 * cfg["years"].index(y)), "year": y, "group": "g%d" % (i % 4), "y": lab, "state": "OBSERVED",
                             "f": {"S-PART-TIME": float(i % 5 == 0), "S-YEARS-SINCE-ENROL": float(i % 4), "S-CREDITS-ENROLLED": 60.0, "S-N-COURSES": float(5 + i % 3), "E-EVENTS-SUM": ev,
                                   "E-EVENTS-PER-COURSE": ev / 6, "E-ACTIVE-COURSE-SHARE": min(1.0, ev / 30), "E-RESOURCE-EVENTS-SUM": ev / 3, "M-LMS-SUBMISSIONS": None if i % 2 else 1.0,
                                   "W-WIFI-DAYS": None if y == 2018 else 5.0}})
            data[(y, wname)] = recs
    return data


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    mode = sys.argv[1:]
    if mode == ["--build"]:
        build(cfg)
    elif mode == ["--synthetic"]:
        small = dict(cfg, bootstrap_resamples=20, models=dict(cfg["models"], LR={"C": [1.0]}, HGB=dict(cfg["models"]["HGB"], draws=2, space={"learning_rate": [0.1], "max_leaf_nodes": [7], "max_iter": [20]})))
        run(small, OUT / "synthetic", data=synthetic(cfg))
    elif mode == ["--freeze"]:
        rv.freeze(ROOT, FROZEN_FILES, FREEZE, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        print("frozen")
    elif mode == ["--real"]:
        rv.require_frozen(ROOT, FROZEN_FILES, FREEZE)
        run(cfg, OUT)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
