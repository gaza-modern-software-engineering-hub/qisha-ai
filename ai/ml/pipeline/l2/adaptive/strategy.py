"""QALE controlled adaptation-strategy comparison (v1.12, Phase 4). SYNTHETIC PROTOTYPE; standard library only; nothing here is a performance claim.

Four strategies for a NEW institution, compared ONLY on that institution's own development data (grouped, learner-isolated out-of-fold scores), selected by a rule declared
here BEFORE looking at results, and then sent through the platform's single-use independent temporal evaluation, baseline comparison, rejection rule, human review,
versioning and rollback exactly like any other candidate. No strategy is ever activated automatically.

  A  PUBLIC_BASELINE_TRANSFER      fitted on the registered public baseline only; scored on the institution's development rows (never trained on them)
  B  INSTITUTION_ONLY              fitted on the institution's development rows only
  C  PUBLIC_PLUS_INSTITUTION       fitted on the public baseline AND the institution's development rows (only if the baseline is COMPATIBLE)
  D  RECALIBRATED_PUBLIC_BASELINE  strategy A's model with a calibration learned on the institution's development rows

Rules: public rows are used only after a compatibility check (feature registry version, definitions, units, observed-outcome labels, class support from the owner policy).
Pooling is NEVER assumed to help: the report states, from a paired learner-clustered interval of C against B on development data, whether pooling helped; an interval that
includes zero is reported as NOT_SHOWN. Cross-tenant learning stays disabled: the only shared data is the operator-registered public baseline, which carries no tenant data."""
import hashlib
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "training"))
import evaluate as ev  # noqa: E402
import institution_adapter as adp  # noqa: E402
import models  # noqa: E402

STRATEGIES = ("B_INSTITUTION_ONLY", "A_PUBLIC_BASELINE_TRANSFER", "D_RECALIBRATED_PUBLIC_BASELINE", "C_PUBLIC_PLUS_INSTITUTION")  # tie order: most local / simplest first
SELECTION_RULE = ("highest development out-of-fold average precision among the COMPATIBLE strategies (ties keep the earlier entry of STRATEGIES); its learner-clustered interval "
                  "must lie entirely above the development prevalence, otherwise NO_STRATEGY_SELECTED; no numeric margin is invented; the evaluation cohort is never used here")
PUBLIC_ROW_KEYS = {"learner_key", "features", "label"}
TARGET_DEFINITION = "qale-target/non_completion_observed_outcome/1"  # the one target the platform trains on: 1 = the observed non-completion outcome
DESC_KEYS = {"baseline_id", "origin", "registry_version", "definitions", "units", "observed_outcome_labels", "target_definition", "target_positive_class"}


class Refused(ValueError):
    pass


def _canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(o):
    return hashlib.sha256(_canon(o).encode("utf-8")).hexdigest()


def check_public_baseline_shape(desc, rows, registered_tenants):
    """Structural checks at registration (operator action): exact keys, no tenant markers, canonical feature set. Compatibility is judged later, per tenant."""
    if not isinstance(desc, dict) or set(desc) != DESC_KEYS or not isinstance(desc["baseline_id"], str) or not desc["baseline_id"].replace("_", "").replace("-", "").isalnum():
        raise Refused("public_baseline_descriptor_invalid")
    if desc["origin"] != "SYNTHETIC_STAND_IN_FOR_PUBLIC_DATASET":
        raise Refused("public_baseline_origin_not_declared_synthetic")  # a real public dataset needs its own rights decision (not part of this prototype)
    if not isinstance(rows, list) or not rows:
        raise Refused("public_baseline_rows_empty")
    feats = set(adp.CANONICAL)
    for r in rows:
        if not isinstance(r, dict) or set(r) != PUBLIC_ROW_KEYS or not isinstance(r["learner_key"], str) or not r["learner_key"].startswith("PUB-"):
            raise Refused("public_baseline_row_invalid")
        if any(r["learner_key"].startswith(t + "-") for t in registered_tenants):
            raise Refused("public_baseline_contains_tenant_data_marker")
        if not isinstance(r["features"], dict) or set(r["features"]) != feats or r["label"] not in (0, 1) or isinstance(r["label"], bool):
            raise Refused("public_baseline_row_invalid")
        if any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0) for v in r["features"].values()):
            raise Refused("public_baseline_row_invalid")
    return {"rows": len(rows), "baseline_sha256": _sha({"descriptor": desc, "rows": rows})}


def compatibility(desc, rows, policy, feature_names, dev=None):
    """{"compatible": bool, "reasons": [...]} - the public baseline may feed strategies A, C and D only when ALL checks pass: feature registry/definitions/units, the
    TARGET definition and positive class, observed-outcome labels, class support, and (v1.13) the actual feature values: a feature that is unknown for every public row,
    unknown above the owner's unknown-rate limit, or unknown for every institution development row is not transferable."""
    why = []
    if desc.get("target_definition") != TARGET_DEFINITION:
        why.append("target_definition_mismatch")
    if desc.get("target_positive_class") != 1 or isinstance(desc.get("target_positive_class"), bool):
        why.append("target_positive_class_mismatch")
    for f in feature_names:
        pub_unknown = sum(1 for r in rows if r["features"].get(f) is None) / len(rows) if rows else 1.0
        if pub_unknown >= 1.0:
            why.append("feature_unavailable_in_public_baseline:" + f)
        elif pub_unknown > policy["max_unknown_rate"]:
            why.append("public_feature_unknown_rate_too_high:" + f)
        if dev is not None and dev and all(r["features"].get(f) is None for r in dev):
            why.append("feature_unavailable_in_institution_data:" + f)
    if dev is not None and any(r.get("label_source", "observed_outcome") != "observed_outcome" for r in dev):
        why.append("institution_labels_not_observed_outcomes")
    if desc["registry_version"] != adp.REGISTRY_VERSION:
        why.append("registry_version_mismatch")
    for f in feature_names:
        c = adp.CANONICAL[f]
        if desc["definitions"].get(f) != c["definition"] or desc["units"].get(f) != c["unit"]:
            why.append("definition_or_unit_mismatch:" + f)
    if desc["observed_outcome_labels"] is not True:
        why.append("labels_not_observed_outcomes")
    pos = sum(r["label"] for r in rows)
    if pos < policy["min_positives"] or len(rows) - pos < policy["min_negatives"]:
        why.append("public_class_support_insufficient")
    return {"compatible": not why, "reasons": sorted(set(why))}


# ---- fitting helpers (training rows only inside every call) -------------------------------------------------------------------------------
def _fit(name, params, train, features, seed):
    pre = models.fit_preprocessor([r["features"] for r in train], features)
    X = models.transform(pre, [r["features"] for r in train])
    m = models.fit_model(name, X, [r["label"] for r in train], params, seed)
    return pre, m


def _score(pre, m, rows):
    return models.predict_proba(m, models.transform(pre, [r["features"] for r in rows]))


def _ap_report(y, s, learners, policy):
    ap = ev.average_precision(y, s)
    ci = ev.cluster_bootstrap(ev.average_precision, y, s, learners, policy["bootstrap_resamples"], policy["seed"], policy["bootstrap_tail"])
    return {"dev_ap": ap, "ap_interval": ci["interval"]}


def paired_difference(y, learners, s_new, s_old, policy):
    groups = {}
    for i, c in enumerate(learners):
        groups.setdefault(c, []).append(i)
    keys, rng, vals = sorted(groups), random.Random(policy["seed"]), []
    for _ in range(policy["bootstrap_resamples"]):
        idx = [i for _k in keys for i in groups[keys[rng.randrange(len(keys))]]]
        a, b = ev.average_precision([y[i] for i in idx], [s_new[i] for i in idx]), ev.average_precision([y[i] for i in idx], [s_old[i] for i in idx])
        if a != ev.NOT_ESTIMABLE and b != ev.NOT_ESTIMABLE:
            vals.append(a - b)
    vals.sort()
    t = policy["bootstrap_tail"]
    point = ev.average_precision(y, s_new) - ev.average_precision(y, s_old)
    iv = [vals[int(t * (len(vals) - 1))], vals[int(math.ceil((1 - t) * (len(vals) - 1)))]] if vals else ev.NOT_ESTIMABLE
    return {"value": point, "interval": iv}


def _oof(items, dev, fold_of, features, seed, extra_train, k):
    """Out-of-fold scores of every grid item: fold f is scored by a model fitted on (extra_train + dev rows outside f)."""
    res = []
    for name, params in items:
        s = [None] * len(dev)
        for f in range(k):
            tr = extra_train + [r for r in dev if fold_of(r) != f]
            va = [i for i, r in enumerate(dev) if fold_of(r) == f]
            if not va or not any(r["label"] == 1 for r in tr) or not any(r["label"] == 0 for r in tr):
                raise Refused("fold_without_both_classes")
            pre, m = _fit(name, params, tr, features, seed)
            for i, p in zip(va, _score(pre, m, [dev[i] for i in va])):
                s[i] = p
        res.append((name, params, s))
    return res


def _finish(name, params, pre, m, cal, dev_scores_for_threshold, y, features, seed, ap, data_sha, policy, calibrated=False):
    cs = list(dev_scores_for_threshold) if calibrated else models.apply_calibration(cal, dev_scores_for_threshold)
    thr = models.choose_threshold(y, cs, policy["threshold_policy"])
    return {"model_name": name, "params": params, "preprocessor": pre, "model": m, "calibration": cal, "threshold": thr, "features": list(features), "seed": seed,
            "dev_oof_ap": ap, "dev_data_sha256": data_sha, "implementation": models.VERSION}


def compare(dev, public_rows, desc, policy, features, fold_of, seed):
    """Fit every applicable strategy on DEVELOPMENT data only and return {"strategies": {...}, "selected": strategy name|None, "pipelines": {...},
    "pooling": {...}, "selection_rule": ...}. `dev` rows carry features/label/learner_key; `fold_of(row)` is the grouped fold of the row."""
    k = policy["k_folds"]
    y = [r["label"] for r in dev]
    L = [r["learner_key"] for r in dev]
    if sum(y) == 0 or sum(y) == len(y):
        raise Refused("development_needs_both_classes")
    prevalence = sum(y) / len(y)
    items = models._grid_items(policy["grid"])
    data_sha = _sha([[r["features"], r["label"], r["learner_key"]] for r in dev])
    comp = compatibility(desc, public_rows, policy, features, dev) if public_rows is not None else {"compatible": False, "reasons": ["no_public_baseline_registered"]}
    pub = [{"features": r["features"], "label": r["label"], "learner_key": r["learner_key"]} for r in (public_rows or [])]
    out, pipes, scores = {}, {}, {}

    def pick(cands):  # best grid item by development AP (ties keep the earlier, simpler item)
        best = None
        for c in cands:
            ap = ev.average_precision(y, c[2]) if all(v is not None for v in c[2]) else ev.NOT_ESTIMABLE
            if ap != ev.NOT_ESTIMABLE and (best is None or ap > best[0] + 1e-15):
                best = (ap, c)
        return best

    # B institution only
    b = pick(_oof(items, dev, fold_of, features, seed, [], k))
    if b is not None:
        ap, (name, params, s) = b
        pre, m = _fit(name, params, dev, features, seed)
        cal = models.fit_platt(s, y) if policy["calibration"] == "platt" else {"method": "none"}
        scores["B_INSTITUTION_ONLY"] = s
        pipes["B_INSTITUTION_ONLY"] = _finish(name, params, pre, m, cal, s, y, features, seed, ap, data_sha, policy)
    if comp["compatible"]:
        # A public baseline transfer: fitted on public rows only; the institution's development rows are scored, never fitted
        cands = []
        for name, params in items:
            pre, m = _fit(name, params, pub, features, seed)
            cands.append((name, params, _score(pre, m, dev), pre, m))
        a = pick([c[:3] for c in cands])
        if a is not None:
            ap, (name, params, s) = a
            pre, m = next((c[3], c[4]) for c in cands if c[0] == name and c[1] == params)
            scores["A_PUBLIC_BASELINE_TRANSFER"] = s
            pipes["A_PUBLIC_BASELINE_TRANSFER"] = _finish(name, params, pre, m, {"method": "none"}, s, y, features, seed, ap, data_sha, policy)
            # D recalibration: calibration learned on development rows, scored out of fold
            ds = [None] * len(dev)
            for f in range(k):
                tr_idx = [i for i, r in enumerate(dev) if fold_of(r) != f]
                va_idx = [i for i, r in enumerate(dev) if fold_of(r) == f]
                ytr = [y[i] for i in tr_idx]
                if not va_idx or sum(ytr) in (0, len(ytr)):
                    raise Refused("fold_without_both_classes")
                cal_f = models.fit_platt([s[i] for i in tr_idx], ytr)
                for i, p in zip(va_idx, models.apply_calibration(cal_f, [s[i] for i in va_idx])):
                    ds[i] = p
            dap = ev.average_precision(y, ds)
            cal = models.fit_platt(s, y)
            scores["D_RECALIBRATED_PUBLIC_BASELINE"] = ds
            pipes["D_RECALIBRATED_PUBLIC_BASELINE"] = _finish(name, params, pre, m, cal, ds, y, features, seed, dap, data_sha, policy, calibrated=True)
        # C public + institution
        c = pick(_oof(items, dev, fold_of, features, seed, pub, k))
        if c is not None:
            ap, (name, params, s) = c
            pre, m = _fit(name, params, pub + dev, features, seed)
            cal = models.fit_platt(s, y) if policy["calibration"] == "platt" else {"method": "none"}
            scores["C_PUBLIC_PLUS_INSTITUTION"] = s
            pipes["C_PUBLIC_PLUS_INSTITUTION"] = _finish(name, params, pre, m, cal, s, y, features, seed, ap, data_sha, policy)
    for s_name in STRATEGIES:
        if s_name not in pipes:
            reason = "NOT_COMPATIBLE:" + ",".join(comp["reasons"]) if (s_name != "B_INSTITUTION_ONLY" and not comp["compatible"]) else "NOT_ESTIMABLE"
            out[s_name] = {"status": reason}
            continue
        r = _ap_report(y, scores[s_name], L, policy)
        out[s_name] = dict(r, status="FITTED_DEVELOPMENT_ONLY", model=pipes[s_name]["model_name"], params=pipes[s_name]["params"])
    # pooling is never assumed to help
    pooling = {"claim": "NOT_SHOWN", "basis": "paired learner-clustered interval of C minus B on development out-of-fold scores"}
    if "C_PUBLIC_PLUS_INSTITUTION" in scores and "B_INSTITUTION_ONLY" in scores:
        diff = paired_difference(y, L, scores["C_PUBLIC_PLUS_INSTITUTION"], scores["B_INSTITUTION_ONLY"], policy)
        pooling.update(difference=diff, claim="HELPED" if diff["interval"] != ev.NOT_ESTIMABLE and diff["interval"][0] > 0 else (
            "HURT" if diff["interval"] != ev.NOT_ESTIMABLE and diff["interval"][1] < 0 else "NOT_SHOWN"))
    best = None
    for s_name in STRATEGIES:
        if s_name in pipes and ev.NOT_ESTIMABLE != out[s_name]["dev_ap"] and (best is None or out[s_name]["dev_ap"] > out[best]["dev_ap"] + 1e-15):
            best = s_name
    selected = best
    if best is not None:
        iv = out[best]["ap_interval"]
        if iv == ev.NOT_ESTIMABLE or iv[0] <= prevalence:
            selected = None
    return {"strategies": out, "selected": selected, "pipelines": pipes, "pooling": pooling, "compatibility": comp, "development_prevalence": prevalence,
            "selection_rule": SELECTION_RULE, "comparison_sha256": _sha({"strategies": out, "selected": selected, "pooling": pooling, "compatibility": comp})}
