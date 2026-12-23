"""v1.21: adaptation strategies A-E, update-mode comparison, candidate pipelines, independent evaluation and explanation contributions. Standard library only.

Pooling and transfer are NEVER assumed to help. Every strategy is compared on the institution's own DEVELOPMENT data (learner-grouped out-of-fold scores) by a rule declared
before the results are seen; the selected candidate is then evaluated ONCE on a fresh, learner-disjoint, later cohort against the active model and the prevalence baseline.
All thresholds come from the owner-supplied policy (SYNTHETIC_CONFIG in demonstrations): none is invented here."""
import hashlib
import math
import os
import random
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import q21_objectives as ob  # noqa: E402
import q21_data as dt  # noqa: E402
import evaluate as ev  # noqa: E402
import explain as xp  # noqa: E402
import models  # noqa: E402
from q21_base import Refused, sha  # noqa: E402

STRATEGIES = ("B_INSTITUTION_ONLY", "A_PUBLIC_BASELINE_TRANSFER", "D_RECALIBRATED_BASELINE", "C_PUBLIC_PLUS_INSTITUTION", "E_DOMAIN_SPECIFIC_INITIALIZATION")  # tie order: most local first
POLICY_KEYS = {"min_labelled", "min_positives", "min_negatives", "min_new_mature_labels", "min_eval_labelled", "min_eval_positives", "min_eval_negatives", "max_unknown_rate",
               "promotion_min_ap_gain", "grid", "calibration", "threshold_policy", "seed", "k_folds", "bootstrap_resamples", "bootstrap_tail", "calibration_bins", "pooling_weights",
               "prior_strength", "drift_alpha", "drift_null_repeats", "period_length", "min_distinct_periods", "policy_origin"}
SELECTION_RULE = ("highest development out-of-fold average precision among the COMPATIBLE strategies (ties keep the earlier entry of STRATEGIES); its learner-clustered interval "
                  "must lie entirely above the development prevalence, otherwise NO_STRATEGY_SELECTED; the evaluation cohort is never used here")
PROMOTION_RULE = ("PASS only when ALL criteria hold: enough fresh evaluation data; candidate AP interval above prevalence; (with an active model) paired AP difference interval above "
                  "promotion_min_ap_gain on the same scored rows; Brier not significantly worse; no single metric decides")
UPDATE_RULE = ("full retraining is the default (reproducible from the dataset fingerprint and configuration alone); another update mode is preferred only if its paired AP difference to "
               "full retraining on the validation cohort has an interval entirely above zero")


def check_policy(p):
    if not isinstance(p, dict) or not POLICY_KEYS <= set(p):
        raise Refused("policy_incomplete:" + ",".join(sorted(POLICY_KEYS - set(p or {}))))
    if p["calibration"] not in ("platt", "none") or p["threshold_policy"] not in models.THRESHOLD_POLICIES:
        raise Refused("policy_value_invalid")
    return p


def fold_fn(seed, k):
    return lambda learner: int(hashlib.sha256(("fold|%s|%s" % (seed, learner)).encode()).hexdigest()[:8], 16) % k


def feature_plan(rows, candidates, max_unknown):
    rates = dt.unknown_rates(rows, candidates)
    req, opt, excl = [], [], {}
    for f in candidates:
        if rates[f] == 0:
            req.append(f)
        elif rates[f] <= max_unknown:
            opt.append(f)
        else:
            excl[f] = "unknown_rate_%.3f_above_limit" % rates[f]
    return {"required": req, "optional": opt, "excluded": excl, "unknown_rate": rates}


def _fit(name, params, rows, features, seed):
    pre = models.fit_preprocessor([r["features"] for r in rows], features)
    X = models.transform(pre, [r["features"] for r in rows])
    return pre, models.fit_model(name, X, [r["label"] for r in rows], params, seed)


def _score_raw(pre, m, rows):
    return models.predict_proba(m, models.transform(pre, [r["features"] for r in rows]))


def _both(rows):
    return any(r["label"] == 1 for r in rows) and any(r["label"] == 0 for r in rows)


def _oof(items, rows, features, seed, k, extra, ff):
    res = []
    for name, params in items:
        s = [None] * len(rows)
        for f in range(k):
            tr = extra + [r for r in rows if ff(r["learner_id"]) != f]
            va = [i for i, r in enumerate(rows) if ff(r["learner_id"]) == f]
            if not va or not _both(tr):
                raise Refused("fold_without_both_classes")
            pre, m = _fit(name, params, tr, features, seed)
            for i, p in zip(va, _score_raw(pre, m, [rows[i] for i in va])):
                s[i] = p
        res.append((name, params, s))
    return res


def _best(cands, y):
    best = None
    for c in cands:
        ap = ev.average_precision(y, c[2])
        if ap != ev.NOT_ESTIMABLE and (best is None or ap > best[0] + 1e-15):
            best = (ap, c)
    return best


def _zmean(pre, model_rows):
    X = models.transform(pre, [r["features"] for r in model_rows])
    return [sum(c) / len(c) for c in zip(*X)] if X else []


def _pipeline(strategy, name, params, pre, m, cal, oof_cal, y, features, required, optional, seed, policy, fit_rows, extra=None):
    thr = models.choose_threshold(y, oof_cal, policy["threshold_policy"])
    return {"strategy": strategy, "model_name": name, "params": params, "preprocessor": pre, "model": m, "calibration": cal, "threshold": thr, "features": list(features),
            "required": sorted(required), "optional": sorted(optional), "seed": seed, "oof_ap": ev.average_precision(y, oof_cal), "z_mean": _zmean(pre, fit_rows),
            "n_fit_rows": len(fit_rows) + len(extra or []), "implementation": models.VERSION}


def develop(rows, plan, policy, seed, strategy="B_INSTITUTION_ONLY", extra=None, features=None):
    """Grid-select by development out-of-fold AP, fit the final model, calibrate and choose the threshold on out-of-fold scores only. `extra` = additional training rows (strategy C)."""
    extra = extra or []
    feats = features or (plan["required"] + plan["optional"])
    y = [r["label"] for r in rows]
    items = models._grid_items(policy["grid"])
    b = _best(_oof(items, rows, feats, seed, policy["k_folds"], extra, fold_fn(seed, policy["k_folds"])), y)
    if b is None:
        raise Refused("no_estimable_model")
    ap, (name, params, s) = b
    pre, m = _fit(name, params, extra + rows, feats, seed)
    cal = models.fit_platt(s, y) if policy["calibration"] == "platt" else {"method": "none"}
    oc = models.apply_calibration(cal, s)
    return _pipeline(strategy, name, params, pre, m, cal, oc, y, feats, [f for f in feats if f in plan["required"]], [f for f in feats if f not in plan["required"]], seed, policy, extra + rows,
                     None), oc


def score_pipeline(pipe, rows):
    """Calibrated scores; None where a REQUIRED feature is missing (abstention, never a fabricated value)."""
    out = [None] * len(rows)
    idx = [i for i, r in enumerate(rows) if all(r["features"].get(f) is not None for f in pipe["required"])]
    if idx:
        raw = _score_raw(pipe["preprocessor"], pipe["model"], [rows[i] for i in idx])
        for i, p in zip(idx, models.apply_calibration(pipe["calibration"], raw)):
            out[i] = p
    return out


# ---- strategy E and incremental update: logistic regression pulled towards a prior ----------------------------------------------------------
def fit_logistic_prior(X, y, C, class_weight, prior, strength, iters=30):
    """Penalised logistic regression whose penalty pulls the coefficients towards `prior` (the baseline or the previous model): lam * (beta - prior)^2. strength=0 would ignore the prior."""
    d = len(X[0])
    if len(prior) != d + 1:
        raise Refused("prior_dimension_mismatch")
    w, beta, lam = models._weights(y, class_weight), list(prior), strength / C
    for _ in range(iters):
        H = [[0.0] * (d + 1) for _ in range(d + 1)]
        g = [0.0] * (d + 1)
        for xi, yi, wi in zip(X, y, w):
            p = models._sig(beta[0] + sum(b * v for b, v in zip(beta[1:], xi)))
            r, s = wi * (p - yi), wi * p * (1 - p)
            row = [1.0] + xi
            for a in range(d + 1):
                g[a] += r * row[a]
                for b in range(d + 1):
                    H[a][b] += s * row[a] * row[b]
        for a in range(1, d + 1):
            g[a] += lam * (beta[a] - prior[a])
            H[a][a] += lam
        H[0][0] += 1e-9
        step = models._solve(H, g)
        beta = [b - s for b, s in zip(beta, step)]
        if max(abs(s) for s in step) < 1e-9:
            break
    return {"type": "M2-logistic", "beta": beta}


def _prior_fit(base_pipe, rows, policy, seed, strategy):
    """Fit on `rows` in the preprocessing space of `base_pipe`, starting from and pulled towards its coefficients. Out-of-fold scores come from fold models fitted the same way."""
    pre, prior = base_pipe["preprocessor"], base_pipe["model"]["beta"]
    X = models.transform(pre, [r["features"] for r in rows])
    y = [r["label"] for r in rows]
    ff, k = fold_fn(seed, policy["k_folds"]), policy["k_folds"]
    C, cw, st = 1.0, None, policy["prior_strength"]
    s = [None] * len(rows)
    for f in range(k):
        tr = [i for i, r in enumerate(rows) if ff(r["learner_id"]) != f]
        va = [i for i, r in enumerate(rows) if ff(r["learner_id"]) == f]
        if not va or len({y[i] for i in tr}) < 2:
            raise Refused("fold_without_both_classes")
        m = fit_logistic_prior([X[i] for i in tr], [y[i] for i in tr], C, cw, prior, st)
        for i, p in zip(va, models.predict_proba(m, [X[i] for i in va])):
            s[i] = p
    m = fit_logistic_prior(X, y, C, cw, prior, st)
    cal = models.fit_platt(s, y) if policy["calibration"] == "platt" else {"method": "none"}
    oc = models.apply_calibration(cal, s)
    p = _pipeline(strategy, "M2-logistic", {"C": C, "class_weight": cw, "prior_strength": st}, pre, m, cal, oc, y, base_pipe["features"], base_pipe["required"], base_pipe["optional"], seed, policy, rows)
    return p, oc


def baseline_pipeline(rows, features, seed):
    """The pipeline of a registered baseline: a fixed, unregularised-calibration logistic fitted on the baseline rows only."""
    pre, m = _fit("M2-logistic", {"C": 1.0, "class_weight": None}, rows, features, seed)
    return {"strategy": "BASELINE", "model_name": "M2-logistic", "params": {"C": 1.0, "class_weight": None}, "preprocessor": pre, "model": m, "calibration": {"method": "none"},
            "threshold": None, "features": list(features), "required": list(features), "optional": [], "seed": seed, "z_mean": _zmean(pre, rows), "n_fit_rows": len(rows), "implementation": models.VERSION}


# ---- baseline compatibility --------------------------------------------------------------------------------------------------------------------
def baseline_compat(bl, objective_name, tenant, policy, domains, equivalences=None):
    """tenant: {"availability": {fid: {...}}, "signatures": {...}, "domains": [...]} . Each strategy gets its own answer; the reasons are explicit."""
    why = []
    tc = ob.target_route(bl["target_id"], objective_name, equivalences)
    if tc["status"] not in ("COMPATIBLE", "COMPATIBLE_BY_DOCUMENTED_EQUIVALENCE"):
        why.append("target:" + tc["status"])
    if bl["qualification"] not in ("QUALIFIED", "MECHANISM_ONLY_SYNTHETIC"):
        why.append("baseline_not_qualified:%s" % bl["qualification"])
    if bl["dictionary_version"] != ob.pf.DICTIONARY_VERSION:
        why.append("dictionary_version_differs")
    usable = []
    for f in bl["feature_ids"]:
        if tenant["availability"].get(f, {}).get("status") != "AVAILABLE":
            why.append("feature_unavailable_at_institution:" + f)
        elif tenant["signatures"].get(f, "std") != bl["semantic_signatures"].get(f, "std"):
            why.append("semantic_signature_differs:%s:%s_vs_%s" % (f, bl["semantic_signatures"].get(f, "std"), tenant["signatures"].get(f, "std")))
        else:
            usable.append(f)
    pos = sum(r["label"] for r in bl["rows"])
    if pos < policy["min_positives"] or len(bl["rows"]) - pos < policy["min_negatives"]:
        why.append("baseline_class_support_insufficient")
    same_domain = bool(set(bl.get("domains", [])) & set(domains))
    return {"compatible_for_transfer": not why, "usable_shared_features": usable, "reasons": sorted(set(why)), "same_domain": same_domain}


def paired_diff(y, learners, s_new, s_old, policy, metric=ev.average_precision):
    groups = {}
    for i, c in enumerate(learners):
        groups.setdefault(c, []).append(i)
    keys, rng, vals = sorted(groups, key=str), random.Random(policy["seed"]), []
    for _ in range(policy["bootstrap_resamples"]):
        idx = [i for _k in keys for i in groups[keys[rng.randrange(len(keys))]]]
        a, b = metric([y[i] for i in idx], [s_new[i] for i in idx]), metric([y[i] for i in idx], [s_old[i] for i in idx])
        if a != ev.NOT_ESTIMABLE and b != ev.NOT_ESTIMABLE:
            vals.append(a - b)
    vals.sort()
    t = policy["bootstrap_tail"]
    pt_a, pt_b = metric(y, s_new), metric(y, s_old)
    if not vals or pt_a == ev.NOT_ESTIMABLE or pt_b == ev.NOT_ESTIMABLE:
        return {"value": ev.NOT_ESTIMABLE, "interval": ev.NOT_ESTIMABLE}
    return {"value": pt_a - pt_b, "interval": [vals[int(t * (len(vals) - 1))], vals[int(math.ceil((1 - t) * (len(vals) - 1)))]]}


def _restrict(rows, feats):
    return [dict(r, features={f: r["features"].get(f) for f in feats}) for r in rows]


def compare_strategies(dev, plan, baselines, compat, policy, seed):
    """baselines: {id: baseline}; compat: {id: baseline_compat result}. Returns the full comparison; fitted pipelines are under "pipelines" (not part of the hash)."""
    y = [r["label"] for r in dev]
    L = [r["learner_id"] for r in dev]
    if sum(y) in (0, len(y)):
        raise Refused("development_needs_both_classes")
    prevalence = sum(y) / len(y)
    out, pipes, scores = {}, {}, {}
    try:
        p, s = develop(dev, plan, policy, seed)
        pipes["B_INSTITUTION_ONLY"], scores["B_INSTITUTION_ONLY"] = p, s
    except Refused as err:
        out["B_INSTITUTION_ONLY"] = {"status": "NOT_ESTIMABLE:" + str(err)}
    own = set(plan["required"]) | set(plan["optional"])
    for bid in sorted(baselines):
        bl, cp = baselines[bid], compat[bid]
        tag = "[%s]" % bid
        if not cp["compatible_for_transfer"] and not cp["usable_shared_features"]:
            for s_name in STRATEGIES[1:]:
                out[s_name + tag] = {"status": "NOT_COMPATIBLE:" + ",".join(cp["reasons"])}
            continue
        full = cp["compatible_for_transfer"]
        bp = bl["pipeline"]
        rows_b = _restrict(dev, bl["feature_ids"])
        if full:
            ok_feats = all(any(r["features"].get(f) is not None for r in dev) for f in bl["feature_ids"])
            if not ok_feats:
                for s_name in ("A_PUBLIC_BASELINE_TRANSFER", "D_RECALIBRATED_BASELINE", "E_DOMAIN_SPECIFIC_INITIALIZATION"):
                    out[s_name + tag] = {"status": "NOT_COMPATIBLE:baseline_feature_unknown_for_every_institution_row"}
            else:
                # A: transfer as is
                sa = score_pipeline(bp, rows_b)
                if not all(v is not None for v in sa):
                    for s_name in ("A_PUBLIC_BASELINE_TRANSFER", "D_RECALIBRATED_BASELINE", "E_DOMAIN_SPECIFIC_INITIALIZATION"):
                        out[s_name + tag] = {"status": "NOT_COMPATIBLE:baseline_required_feature_missing_for_some_institution_rows (the baseline would abstain)"}
                else:
                    pa = dict(bp, strategy="A_PUBLIC_BASELINE_TRANSFER", threshold=models.choose_threshold(y, sa, policy["threshold_policy"]), oof_ap=ev.average_precision(y, sa))
                    pipes["A_PUBLIC_BASELINE_TRANSFER" + tag], scores["A_PUBLIC_BASELINE_TRANSFER" + tag] = pa, sa
                    # D: recalibration with calibration learned on institution development rows (cross-fitted for the comparison)
                    ff, k = fold_fn(seed, policy["k_folds"]), policy["k_folds"]
                    ds = [None] * len(dev)
                    try:
                        for f in range(k):
                            tr = [i for i in range(len(dev)) if ff(L[i]) != f]
                            va = [i for i in range(len(dev)) if ff(L[i]) == f]
                            if not va or len({y[i] for i in tr}) < 2:
                                raise Refused("fold_without_both_classes")
                            cf_ = models.fit_platt([sa[i] for i in tr], [y[i] for i in tr])
                            for i, v in zip(va, models.apply_calibration(cf_, [sa[i] for i in va])):
                                ds[i] = v
                        cal = models.fit_platt(sa, y)
                        pd_ = dict(bp, strategy="D_RECALIBRATED_BASELINE", calibration=cal, threshold=models.choose_threshold(y, ds, policy["threshold_policy"]), oof_ap=ev.average_precision(y, ds))
                        pipes["D_RECALIBRATED_BASELINE" + tag], scores["D_RECALIBRATED_BASELINE" + tag] = pd_, ds
                    except Refused as err:
                        out["D_RECALIBRATED_BASELINE" + tag] = {"status": "NOT_ESTIMABLE:" + str(err)}
                    # E: domain-specific initialisation (only from a same-domain baseline)
                    if cp["same_domain"] and bp["model"]["type"] == "M2-logistic":
                        try:
                            pe, se = _prior_fit(dict(bp, required=bl["feature_ids"]), rows_b, policy, seed, "E_DOMAIN_SPECIFIC_INITIALIZATION")
                            pipes["E_DOMAIN_SPECIFIC_INITIALIZATION" + tag], scores["E_DOMAIN_SPECIFIC_INITIALIZATION" + tag] = pe, se
                        except Refused as err:
                            out["E_DOMAIN_SPECIFIC_INITIALIZATION" + tag] = {"status": "NOT_ESTIMABLE:" + str(err)}
                    else:
                        out["E_DOMAIN_SPECIFIC_INITIALIZATION" + tag] = {"status": "NOT_AVAILABLE:no_same_domain_baseline"}
        else:
            for s_name in ("A_PUBLIC_BASELINE_TRANSFER", "D_RECALIBRATED_BASELINE", "E_DOMAIN_SPECIFIC_INITIALIZATION"):
                out.setdefault(s_name + tag, {"status": "NOT_COMPATIBLE:" + ",".join(cp["reasons"] or ["baseline_features_not_all_usable"])})
        # C: public + institution rows over the SHARED features, with a source-weight investigation (public share kept in the training data)
        shared = [f for f in cp["usable_shared_features"] if f in own]
        c_variants = {}
        if shared and (cp["compatible_for_transfer"] or True) and not [r for r in cp["reasons"] if r.startswith(("target:", "baseline_not_qualified", "dictionary", "baseline_class"))]:
            for w in policy["pooling_weights"]:
                rng = random.Random("%s|%s|%s" % (seed, bid, w))
                pub = [{"learner_id": "PUB-%d" % i, "features": {f: r["features"].get(f) for f in shared}, "label": r["label"]} for i, r in enumerate(bl["rows"]) if rng.random() < w]
                if not pub or not _both(pub):
                    continue
                try:
                    sub_plan = {"required": [f for f in shared if f in plan["required"]], "optional": [f for f in shared if f not in plan["required"]]}
                    pc, sc = develop(dev, sub_plan, policy, seed, "C_PUBLIC_PLUS_INSTITUTION", extra=pub, features=shared)
                    pc["source_weight"] = w
                    c_variants[w] = (pc, sc)
                except Refused:
                    continue
        if c_variants:
            wbest = max(sorted(c_variants), key=lambda w: (ev.average_precision(y, c_variants[w][1]), -w))
            pipes["C_PUBLIC_PLUS_INSTITUTION" + tag], scores["C_PUBLIC_PLUS_INSTITUTION" + tag] = c_variants[wbest]
            out["C_PUBLIC_PLUS_INSTITUTION" + tag] = {"source_weight_investigation": {str(w): ev.average_precision(y, c_variants[w][1]) for w in sorted(c_variants)}, "chosen_weight": wbest}
        else:
            out.setdefault("C_PUBLIC_PLUS_INSTITUTION" + tag, {"status": "NOT_COMPATIBLE:" + ",".join(cp["reasons"] or ["no_shared_feature_or_class_support"])})
    for name in pipes:
        r = ev.cluster_bootstrap(ev.average_precision, y, scores[name], L, policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])
        out[name] = dict(out.get(name, {}), status="FITTED_DEVELOPMENT_ONLY", dev_ap=ev.average_precision(y, scores[name]), dev_brier=ev.brier(y, scores[name]), ap_interval=r["interval"], model=pipes[name]["model_name"],
                         features=pipes[name]["features"])
    pooling = {}
    if "B_INSTITUTION_ONLY" in scores:
        for name in sorted(pipes):
            if name.startswith("C_PUBLIC_PLUS_INSTITUTION") and len(scores[name]) == len(y):
                d = paired_diff(y, L, scores[name], scores["B_INSTITUTION_ONLY"], policy)
                pooling[name] = {"difference_vs_B": d, "claim": "HELPED" if d["interval"] != ev.NOT_ESTIMABLE and d["interval"][0] > 0 else ("HURT" if d["interval"] != ev.NOT_ESTIMABLE and d["interval"][1] < 0 else "NOT_SHOWN")}
    order = {s: i for i, s in enumerate(STRATEGIES)}
    best = None
    for name in sorted(pipes, key=lambda n: (order[n.split("[")[0]], n)):
        ap = out[name]["dev_ap"]
        if ap != ev.NOT_ESTIMABLE and (best is None or ap > out[best]["dev_ap"] + 1e-15):
            best = name
    selected = best
    if best is not None:
        iv = out[best]["ap_interval"]
        if iv == ev.NOT_ESTIMABLE or iv[0] <= prevalence:
            selected = None
    return {"strategies": out, "selected": selected, "pipelines": pipes, "pooling": pooling, "development_prevalence": prevalence, "selection_rule": SELECTION_RULE,
            "comparison_sha256": sha({"strategies": out, "selected": selected, "pooling": pooling})}


# ---- update modes ----------------------------------------------------------------------------------------------------------------------------
def compare_update_modes(active_pipe, train_rows, new_rows, val_rows, plan, policy, seed, window_start):
    """Full retraining | periodic batch (rows from window_start) | incremental (prior = active model, new rows only) | recalibration (active model, new calibration). Validation rows are a
    separate cohort. Returns metrics, the recommendation under UPDATE_RULE and a reproducibility note per mode."""
    y = [r["label"] for r in val_rows]
    L = [r["learner_id"] for r in val_rows]
    allrows = train_rows + new_rows
    res, scores = {}, {}

    def add(mode, pipe, note):
        s = score_pipeline(pipe, val_rows)
        if any(v is None for v in s):
            res[mode] = {"status": "ABSTAINS_ON_SOME_VALIDATION_ROWS"}
            return
        scores[mode] = s
        res[mode] = {"status": "FITTED", "validation_ap": ev.average_precision(y, s), "validation_brier": ev.brier(y, s), "reproducibility": note, "artifact_features": pipe["features"]}
    full, _ = develop(allrows, plan, policy, seed, "FULL_RETRAINING")
    add("FULL_RETRAINING", full, "reproducible from dataset fingerprint + configuration + seed alone")
    win = [r for r in allrows if r["as_of"] >= window_start]
    if _both(win) and len(win) >= policy["min_labelled"]:
        pb, _ = develop(win, plan, policy, seed, "PERIODIC_BATCH")
        add("PERIODIC_BATCH", pb, "reproducible from the window dataset fingerprint + configuration + seed (discards older rows)")
    else:
        res["PERIODIC_BATCH"] = {"status": "NOT_AVAILABLE:window_too_small_or_one_class"}
    if active_pipe is not None and active_pipe["model"]["type"] == "M2-logistic" and _both(new_rows):
        rows_a = _restrict(new_rows, active_pipe["features"])
        try:
            pi, _ = _prior_fit(active_pipe, rows_a, policy, seed, "INCREMENTAL")
            add("INCREMENTAL", pi, "depends on the previous model artifact (not reproducible from the dataset alone): lineage must be kept")
        except Refused as err:
            res["INCREMENTAL"] = {"status": "NOT_ESTIMABLE:" + str(err)}
    else:
        res["INCREMENTAL"] = {"status": "NOT_AVAILABLE:no_linear_active_model_or_one_class"}
    if active_pipe is not None and _both(new_rows):
        sa = score_pipeline(active_pipe, new_rows)
        if all(v is not None for v in sa):
            pr = dict(active_pipe, strategy="RECALIBRATION")
            sraw = _score_raw(active_pipe["preprocessor"], active_pipe["model"], new_rows)
            pr["calibration"] = models.fit_platt(sraw, [r["label"] for r in new_rows])
            add("RECALIBRATION", pr, "reproducible given the previous model artifact; model weights unchanged")
        else:
            res["RECALIBRATION"] = {"status": "ABSTAINS_ON_SOME_NEW_ROWS"}
    else:
        res["RECALIBRATION"] = {"status": "NOT_AVAILABLE:no_active_model_or_one_class"}
    preferred, why = "FULL_RETRAINING", "default: reproducible"
    for mode in ("PERIODIC_BATCH", "INCREMENTAL", "RECALIBRATION"):
        if mode in scores and "FULL_RETRAINING" in scores:
            d = paired_diff(y, L, scores[mode], scores["FULL_RETRAINING"], policy)
            res[mode]["paired_ap_difference_vs_full"] = d
            if d["interval"] != ev.NOT_ESTIMABLE and d["interval"][0] > 0 and preferred == "FULL_RETRAINING":
                preferred, why = mode, "paired AP difference to full retraining has an interval entirely above zero"
    return {"modes": res, "recommended": preferred, "reason": why, "rule": UPDATE_RULE, "full_pipeline": full, "validation_rows": len(val_rows)}


# ---- independent evaluation -------------------------------------------------------------------------------------------------------------------
def _ece(y, p, bins):
    cc = ev.calibration_curve(y, p, bins)
    n = len(y)
    return sum(b["n"] / n * abs(b["mean_predicted"] - b["observed_rate"]) for b in cc if b["n"])


def metrics_on(y, s, thr, policy, learners):
    ok = [i for i, v in enumerate(s) if v is not None]
    yy, ss = [y[i] for i in ok], [s[i] for i in ok]
    out = {"n_rows": len(y), "n_scored": len(ok), "n_scored_positives": sum(yy), "scored_prevalence": (sum(yy) / len(yy)) if yy else None, "coverage": len(ok) / len(y) if y else None, "abstention_rate": 1 - len(ok) / len(y) if y else None}
    if len(set(yy)) < 2 or not ok:
        return dict(out, status="NOT_ESTIMABLE:one_class_or_no_scored_rows")
    tm = ev.threshold_metrics(yy, ss, thr) if thr is not None else None
    ci = ev.cluster_bootstrap(ev.average_precision, yy, ss, [learners[i] for i in ok], policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])
    return dict(out, status="OK", average_precision=ev.average_precision(yy, ss), ap_interval=ci["interval"], roc_auc=ev.roc_auc(yy, ss), brier=ev.brier(yy, ss),
                ece=_ece(yy, ss, policy["calibration_bins"]), calibration_curve=ev.calibration_curve(yy, ss, policy["calibration_bins"]),
                at_threshold={"threshold": thr, "precision": tm["precision"], "recall": tm["recall"], "f1": tm["f1"], "confusion": tm["confusion"]} if tm else None,
                alert_rate=(sum(1 for v in ss if v >= thr) / len(ss)) if thr is not None else None)


def independent_evaluation(candidate, active, eval_rows, policy):
    """Frozen candidate (and active model) scored on a fresh cohort. Returns {"decision": PASS|REJECT|DEFERRED_INSUFFICIENT_EVALUATION_DATA, criteria, metrics, paired}."""
    y = [r["label"] for r in eval_rows]
    L = [r["learner_id"] for r in eval_rows]
    pos = sum(y)
    ev_out = {"rule": PROMOTION_RULE, "cohort": {"n": len(y), "positives": pos, "negatives": len(y) - pos, "prevalence": pos / len(y) if y else None}}
    support = len(y) >= policy["min_eval_labelled"] and pos >= policy["min_eval_positives"] and len(y) - pos >= policy["min_eval_negatives"]
    if not support:
        return dict(ev_out, decision="DEFERRED_INSUFFICIENT_EVALUATION_DATA", criteria={"enough_fresh_evaluation_data": {"pass": False}}, metrics={}, paired=None)
    sc = score_pipeline(candidate, eval_rows)
    mc = metrics_on(y, sc, candidate["threshold"]["threshold"], policy, L)
    prev = mc.get("scored_prevalence") if mc.get("scored_prevalence") is not None else pos / len(y)  # the prevalence of the rows that were actually scored
    ns, ps = mc["n_scored"], mc.get("n_scored_positives", 0)
    scored_support = ns >= policy["min_eval_labelled"] and ps >= policy["min_eval_positives"] and ns - ps >= policy["min_eval_negatives"]
    yy_ = [y[i] for i in range(len(y)) if sc[i] is not None]
    prev_brier = ev.brier(yy_, [prev] * len(yy_)) if yy_ else ev.brier(y, [pos / len(y)] * len(y))
    crit = {"enough_fresh_evaluation_data": {"pass": True}}
    crit["enough_scored_rows_after_abstention"] = {"pass": scored_support, "value": {"scored": ns, "positives": ps, "abstention_rate": mc["abstention_rate"]}}
    metrics = {"candidate": mc, "prevalence_baseline": {"average_precision": prev, "brier": prev_brier}}
    if mc["status"] != "OK":
        return dict(ev_out, decision="REJECT", criteria=dict(crit, candidate_estimable={"pass": False}), metrics=metrics, paired=None)
    crit["ap_interval_above_prevalence"] = {"pass": mc["ap_interval"] != ev.NOT_ESTIMABLE and mc["ap_interval"][0] > prev, "value": mc["ap_interval"], "prevalence": prev}
    crit["brier_better_than_prevalence_predictor"] = {"pass": mc["brier"] < prev_brier, "value": mc["brier"], "reference": prev_brier}
    paired = None
    if active is not None:
        sa = score_pipeline(active, eval_rows)
        metrics["active"] = metrics_on(y, sa, active["threshold"]["threshold"] if active.get("threshold") else None, policy, L)
        common = [i for i in range(len(y)) if sc[i] is not None and sa[i] is not None]
        yc, Lc = [y[i] for i in common], [L[i] for i in common]
        if len(set(yc)) == 2 and len(yc) >= policy["min_eval_labelled"]:
            dap = paired_diff(yc, Lc, [sc[i] for i in common], [sa[i] for i in common], policy)
            dbr = paired_diff(yc, Lc, [sc[i] for i in common], [sa[i] for i in common], policy, metric=ev.brier)
            paired = {"rows_scored_by_both": len(common), "ap_difference_candidate_minus_active": dap, "brier_difference_candidate_minus_active": dbr}
            crit["paired_ap_gain_over_active"] = {"pass": dap["interval"] != ev.NOT_ESTIMABLE and dap["interval"][0] > policy["promotion_min_ap_gain"], "value": dap}
            crit["brier_not_significantly_worse_than_active"] = {"pass": dbr["interval"] != ev.NOT_ESTIMABLE and dbr["interval"][0] <= 0, "value": dbr}
        else:
            crit["paired_ap_gain_over_active"] = {"pass": False, "value": "NOT_ESTIMABLE"}
    decision = "PASS" if all(c["pass"] for c in crit.values()) else "REJECT"
    return dict(ev_out, decision=decision, criteria=crit, metrics=metrics, paired=paired)


# ---- explanation connection -------------------------------------------------------------------------------------------------------------------
def contributions(pipe, feature_row):
    """Exact Shapley values of the LOGIT for a logistic model (calibration is a monotone map on top and is not part of the explanation). None for other model types."""
    if pipe["model"]["type"] != "M2-logistic":
        return None
    pre = pipe["preprocessor"]
    z = models.transform(pre, [feature_row])[0]
    beta = pipe["model"]["beta"][1:]
    phi = xp.linear_contributions(beta, z, pipe["z_mean"] if pipe.get("z_mean") else [0.0] * len(z))
    names, k = [], 0
    for c in pre["columns"]:
        names.append(c["feature"])
        if c["indicator"]:
            names.append(c["feature"])
    agg = {}
    for n, v in zip(names, phi):
        agg[n] = agg.get(n, 0.0) + v
    return [{"feature": f, "contribution": agg[f]} for f in sorted(agg)]


def explanation_stability(pipes, feature_rows):
    """Mean absolute contribution per feature for each (logistic) pipeline and the Spearman rank agreement between every pair, over the same rows."""
    imp = {}
    for name, p in pipes.items():
        cs = [contributions(p, r) for r in feature_rows]
        if not cs or cs[0] is None:
            continue
        acc = {}
        for c in cs:
            for e in c:
                acc[e["feature"]] = acc.get(e["feature"], 0.0) + abs(e["contribution"]) / len(cs)
        imp[name] = acc
    out = {"importance": imp, "rank_agreement": {}}
    names = sorted(imp)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            shared = sorted(set(imp[a]) & set(imp[b]))
            if len(shared) >= 3:
                out["rank_agreement"]["%s|%s" % (a, b)] = {"features": shared, "spearman": xp.spearman([imp[a][f] for f in shared], [imp[b][f] for f in shared]) if hasattr(xp, "spearman") else None}
            else:
                out["rank_agreement"]["%s|%s" % (a, b)] = {"features": shared, "spearman": "NOT_ESTIMABLE:fewer_than_3_shared_features"}
    return out
