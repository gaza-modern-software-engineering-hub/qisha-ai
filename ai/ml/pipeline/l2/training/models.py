"""Executable model pipelines M0-M5 (v1.8): STANDARD-LIBRARY REFERENCE IMPLEMENTATIONS (no scikit-learn, no numpy; nothing is installed).
M0 prevalence, M1 rule, M2 L2 logistic regression (IRLS), M3 CART decision tree, M4 random forest (bagging + feature subsampling), M5 gradient
boosting (log-loss, Newton leaves). Every hyper-parameter grid, fold layout and threshold policy is SUPPLIED by the caller (protocol or owner);
values used in tests are labelled SYNTHETIC_CONFIG and are never operational defaults.

Rules enforced here: preprocessing (median imputation, missing indicators, standardization) is fitted on training rows only - an unknown value is
imputed AND flagged by an indicator column, never silently turned into zero; fitting is authorized at the execution boundary
(gate.authorize_execution) on every call; hyper-parameters, calibration and the threshold are chosen from development out-of-fold predictions
only (learner-grouped folds); the holdout is only reachable through `evaluate_frozen`, which needs the stage-S8 authorization bound to the
frozen selection hash and applies the frozen pipeline without any tuning."""
import hashlib
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate as ev  # noqa: E402
import gate  # noqa: E402

VERSION = "qisha-stdlib-models/1"
ORDER = ("M0-prevalence", "M1-rule", "M2-logistic", "M3-tree", "M4-forest", "M5-boosting")


class Refused(ValueError):
    pass


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("utf-8")).hexdigest()


# ---- class imbalance analysis ------------------------------------------------------------------------------------------------------------
def imbalance_report(y):
    if not y or any(v not in (0, 1) for v in y):
        raise Refused("labels_must_be_0_or_1")
    pos = sum(y)
    return {"n": len(y), "positives": pos, "negatives": len(y) - pos, "prevalence": pos / len(y),
            "minority": "positive" if pos <= len(y) - pos else "negative", "note": "class weighting is chosen by development cross-validation, not by a fixed rule"}


# ---- preprocessing (training rows only) ----------------------------------------------------------------------------------------------------
def fit_preprocessor(rows, features):
    """rows: list of {feature: number|None}. Median of known values, missing-indicator columns, standardization - all from THESE rows."""
    cols = []
    for f in features:
        known = sorted(r[f] for r in rows if r.get(f) is not None)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in known):
            raise Refused("feature_values_must_be_finite_numbers")
        med = (known[(len(known) - 1) // 2] + known[len(known) // 2]) / 2 if known else 0.0
        imp = [r[f] if r.get(f) is not None else med for r in rows]
        mean = sum(imp) / len(imp)
        sd = math.sqrt(sum((v - mean) ** 2 for v in imp) / len(imp)) or 1.0
        n_missing = sum(1 for r in rows if r.get(f) is None)
        cols.append({"feature": f, "median": med, "mean": mean, "sd": sd, "indicator": n_missing > 0})
    return {"columns": cols, "n_fit_rows": len(rows)}


def transform(pre, rows):
    out = []
    for r in rows:
        x = []
        for c in pre["columns"]:
            v = r.get(c["feature"])
            x.append(((c["median"] if v is None else v) - c["mean"]) / c["sd"])
            if c["indicator"]:
                x.append(1.0 if v is None else 0.0)
        out.append(x)
    return out


# ---- numeric helpers -----------------------------------------------------------------------------------------------------------------------
def _sig(z):
    return 1.0 / (1.0 + math.exp(-z)) if z >= 0 else math.exp(z) / (1.0 + math.exp(z))


def _logit(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-12:
            raise Refused("singular_system")
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * bb for a, bb in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] for i in range(n)]


def _weights(y, class_weight):
    if class_weight in (None, "none"):
        return [1.0] * len(y)
    if class_weight == "balanced":
        pos = sum(y)
        neg = len(y) - pos
        if pos == 0 or neg == 0:
            return [1.0] * len(y)
        return [len(y) / (2.0 * pos) if v == 1 else len(y) / (2.0 * neg) for v in y]
    raise Refused("class_weight_invalid")


# ---- M2 logistic regression ---------------------------------------------------------------------------------------------------------------
def fit_logistic(X, y, C, class_weight, iters=30):
    if not X or not isinstance(C, (int, float)) or C <= 0:
        raise Refused("logistic_params_invalid")
    d, w = len(X[0]), _weights(y, class_weight)
    beta = [0.0] * (d + 1)
    lam = 1.0 / C
    for _ in range(iters):
        H = [[0.0] * (d + 1) for _ in range(d + 1)]
        g = [0.0] * (d + 1)
        for xi, yi, wi in zip(X, y, w):
            z = beta[0] + sum(b * v for b, v in zip(beta[1:], xi))
            p = _sig(z)
            r, s = wi * (p - yi), wi * p * (1 - p)
            row = [1.0] + xi
            for a in range(d + 1):
                g[a] += r * row[a]
                for b in range(d + 1):
                    H[a][b] += s * row[a] * row[b]
        for a in range(1, d + 1):
            g[a] += lam * beta[a]
            H[a][a] += lam
        H[0][0] += 1e-9
        step = _solve(H, g)
        beta = [b - s for b, s in zip(beta, step)]
        if max(abs(s) for s in step) < 1e-9:
            break
    return {"type": "M2-logistic", "beta": beta}


def _p_logistic(m, x):
    return _sig(m["beta"][0] + sum(b * v for b, v in zip(m["beta"][1:], x)))


# ---- trees (CART) used by M3, M4, M5 --------------------------------------------------------------------------------------------------------
def _best_split(X, t, w, idx, feats, min_leaf, loss):
    best = None
    for f in feats:
        order = sorted(idx, key=lambda i: X[i][f])
        for k in range(1, len(order)):
            a, b = X[order[k - 1]][f], X[order[k]][f]
            if a == b or k < min_leaf or len(order) - k < min_leaf:
                continue
            left, right = order[:k], order[k:]
            score = loss(left) + loss(right)
            if best is None or score < best[0] - 1e-15:
                best = (score, f, (a + b) / 2.0)
    return best


def _grow(X, t, w, idx, depth, max_depth, min_leaf, feats_fn, leaf_fn, loss):
    if depth >= max_depth or len(idx) < 2 * min_leaf:
        return {"leaf": leaf_fn(idx)}
    sp = _best_split(X, t, w, idx, feats_fn(), min_leaf, loss)
    if sp is None:
        return {"leaf": leaf_fn(idx)}
    _s, f, thr = sp
    L = [i for i in idx if X[i][f] <= thr]
    R = [i for i in idx if X[i][f] > thr]
    if not L or not R:
        return {"leaf": leaf_fn(idx)}
    return {"f": f, "t": thr, "l": _grow(X, t, w, L, depth + 1, max_depth, min_leaf, feats_fn, leaf_fn, loss),
            "r": _grow(X, t, w, R, depth + 1, max_depth, min_leaf, feats_fn, leaf_fn, loss)}


def _walk(node, x):
    while "leaf" not in node:
        node = node["l"] if x[node["f"]] <= node["t"] else node["r"]
    return node["leaf"]


def fit_tree(X, y, max_depth, min_leaf, class_weight, rng=None, max_features=None, idx=None):
    if not X or not isinstance(max_depth, int) or max_depth < 1 or not isinstance(min_leaf, int) or min_leaf < 1:
        raise Refused("tree_params_invalid")
    w = _weights(y, class_weight)
    d = len(X[0])

    def gini(ix):
        sw = sum(w[i] for i in ix)
        sp = sum(w[i] for i in ix if y[i] == 1)
        return 0.0 if sw == 0 else sw * 2 * (sp / sw) * (1 - sp / sw)

    def leaf(ix):
        sw = sum(w[i] for i in ix)
        return (sum(w[i] for i in ix if y[i] == 1) / sw) if sw else 0.0

    def feats():
        if rng is None or max_features is None or max_features >= d:
            return list(range(d))
        return sorted(rng.sample(range(d), max_features))
    return {"type": "M3-tree", "tree": _grow(X, y, w, idx if idx is not None else list(range(len(X))), 0, max_depth, min_leaf, feats, leaf, gini)}


def fit_forest(X, y, n_estimators, max_depth, min_leaf, class_weight, seed):
    if not isinstance(n_estimators, int) or n_estimators < 1 or not isinstance(seed, int):
        raise Refused("forest_params_invalid")
    rng = random.Random(seed)
    d = len(X[0])
    mf = max(1, int(math.sqrt(d)))
    trees = []
    for _ in range(n_estimators):
        boot = [rng.randrange(len(X)) for _ in range(len(X))]
        Xb, yb = [X[i] for i in boot], [y[i] for i in boot]
        trees.append(fit_tree(Xb, yb, max_depth, min_leaf, class_weight, rng, mf)["tree"])
    return {"type": "M4-forest", "trees": trees}


def fit_boosting(X, y, n_estimators, max_depth, learning_rate, min_leaf, class_weight):
    if not isinstance(n_estimators, int) or n_estimators < 1 or not isinstance(learning_rate, (int, float)) or not 0 < learning_rate <= 1:
        raise Refused("boosting_params_invalid")
    w = _weights(y, class_weight)
    pos = sum(wi for wi, yi in zip(w, y) if yi == 1) / sum(w)
    base = _logit(pos)
    F = [base] * len(X)
    trees = []
    for _ in range(n_estimators):
        g = [w[i] * (y[i] - _sig(F[i])) for i in range(len(X))]
        h = [w[i] * _sig(F[i]) * (1 - _sig(F[i])) for i in range(len(X))]

        def sse(ix):
            return -(sum(g[i] for i in ix) ** 2) / (sum(h[i] for i in ix) + 1e-9) if ix else 0.0

        def leaf(ix):
            return learning_rate * sum(g[i] for i in ix) / (sum(h[i] for i in ix) + 1e-9)
        tree = _grow(X, y, w, list(range(len(X))), 0, max_depth, min_leaf, lambda: list(range(len(X[0]))), leaf, sse)
        trees.append(tree)
        F = [F[i] + _walk(tree, X[i]) for i in range(len(X))]
    return {"type": "M5-boosting", "base": base, "trees": trees}


def predict_proba(m, X):
    t = m["type"]
    if t == "M0-prevalence":
        return [m["p"]] * len(X)
    if t == "M2-logistic":
        return [_p_logistic(m, x) for x in X]
    if t == "M3-tree":
        return [_walk(m["tree"], x) for x in X]
    if t == "M4-forest":
        return [sum(_walk(tr, x) for tr in m["trees"]) / len(m["trees"]) for x in X]
    if t == "M5-boosting":
        return [_sig(m["base"] + sum(_walk(tr, x) for tr in m["trees"])) for x in X]
    raise Refused("model_type_unknown")


def fit_model(name, X, y, params, seed):
    if name == "M0-prevalence":
        return {"type": name, "p": sum(y) / len(y)}
    if name == "M2-logistic":
        return fit_logistic(X, y, params["C"], params["class_weight"])
    if name == "M3-tree":
        return fit_tree(X, y, params["max_depth"], params["min_leaf"], params["class_weight"])
    if name == "M4-forest":
        return fit_forest(X, y, params["n_estimators"], params["max_depth"], params["min_leaf"], params["class_weight"], seed)
    if name == "M5-boosting":
        return fit_boosting(X, y, params["n_estimators"], params["max_depth"], params["learning_rate"], params["min_leaf"], params["class_weight"])
    raise Refused("model_name_unknown")


# ---- calibration and threshold (development out-of-fold only) -----------------------------------------------------------------------------
def fit_platt(p, y, iters=50):
    """Sigmoid(a*logit(p)+b) fitted by Newton on development OOF predictions. NOT_ESTIMABLE-safe: needs both classes."""
    if sum(y) in (0, len(y)):
        raise Refused("calibration_needs_both_classes")
    a, b = 1.0, 0.0
    z = [_logit(v) for v in p]
    for _ in range(iters):
        g = [0.0, 0.0]
        H = [[1e-9, 0.0], [0.0, 1e-9]]
        for zi, yi in zip(z, y):
            q = _sig(a * zi + b)
            r, s = q - yi, q * (1 - q)
            g[0] += r * zi
            g[1] += r
            H[0][0] += s * zi * zi
            H[0][1] += s * zi
            H[1][0] += s * zi
            H[1][1] += s
        st = _solve(H, g)
        a, b = a - st[0], b - st[1]
        if max(abs(st[0]), abs(st[1])) < 1e-10:
            break
    return {"method": "platt", "a": a, "b": b}


def apply_calibration(cal, p):
    if cal["method"] == "none":
        return list(p)
    return [_sig(cal["a"] * _logit(v) + cal["b"]) for v in p]


THRESHOLD_POLICIES = ("max_f1_on_development_oof",)


def choose_threshold(y, p, policy):
    if policy not in THRESHOLD_POLICIES:
        raise Refused("threshold_policy_not_in_protocol")
    if sum(y) == 0:
        raise Refused("threshold_needs_positives")
    best = None
    for t in sorted(set(p), reverse=True):
        f1 = ev.threshold_metrics(y, p, t)["f1"]
        if f1 != ev.NOT_ESTIMABLE and (best is None or f1 > best[0] + 1e-15):
            best = (f1, t)
    return {"policy": policy, "threshold": best[1], "oof_f1_at_threshold": best[0]}


# ---- development: grouped cross-validation, selection, freeze -----------------------------------------------------------------------------
def _grid_items(grid):
    out = []
    for name in ORDER:
        if name in grid:
            for params in grid[name]:
                out.append((name, params))
    return out


def check_learner_isolation(learners, fold_ids):
    """Training-boundary guard (QA-18-03): every learner must sit in exactly ONE validation fold, whatever fold ids the caller supplied. Checked on the
    learner keys themselves, so a caller cannot defeat it by relabelling folds."""
    if not isinstance(learners, (list, tuple)) or not isinstance(fold_ids, (list, tuple)) or len(learners) != len(fold_ids):
        raise Refused("inputs_length_mismatch")
    seen = {}
    for L, f in zip(learners, fold_ids):
        if L is None or isinstance(f, bool) or not isinstance(f, int):
            raise Refused("learner_or_fold_invalid")
        seen.setdefault(L, set()).add(f)
    if any(len(v) > 1 for v in seen.values()):
        raise Refused("learner_in_multiple_folds")
    if len({f for v in seen.values() for f in v}) < 2:
        raise Refused("at_least_two_folds_required")


def oof_predictions(name, params, X, y, fold_ids, seed, learners=None):
    if learners is not None:
        check_learner_isolation(learners, fold_ids)
    folds = sorted(set(fold_ids))
    if len(folds) < 2:
        raise Refused("at_least_two_folds_required")
    oof = [None] * len(X)
    for f in folds:
        tr = [i for i in range(len(X)) if fold_ids[i] != f]
        va = [i for i in range(len(X)) if fold_ids[i] == f]
        ytr = [y[i] for i in tr]
        if not tr or not va:
            raise Refused("empty_fold")
        m = fit_model(name, [X[i] for i in tr], ytr, params, seed)
        for i, p in zip(va, predict_proba(m, [X[i] for i in va])):
            oof[i] = p
    return oof


SYNTHETIC_SCOPE = "SYNTHETIC_TEST_EVIDENCE"


def check_research_bindings(bound, run, expect, matrix):
    """R-02/R-03 (v1.12): the protocol used for training must be THE approved protocol (its hash equals the protocol_sha256 in the authorization
    request, which authorize_execution binds to the PROTOCOL_LOCKED artifact), and the development matrix must hash to the value recorded when
    it was prepared. A self-consistent replacement protocol/lock pair or an edited dev-matrix is refused."""
    if run["request"].get("protocol_sha256") != bound["lock"].get("protocol_sha256"):
        raise Refused("protocol_not_the_approved_protocol")
    if not isinstance(expect, dict) or not all(isinstance(expect.get(k), str) and len(expect[k]) == 64 for k in ("dev_matrix_sha256", "dataset_manifest_sha256")):
        raise Refused("research_expectations_required")
    if run["request"].get("dataset_manifest_sha256") != expect["dataset_manifest_sha256"]:
        raise Refused("dataset_manifest_not_the_approved_one")
    sup = bound["protocol"].get("support")  # R-11: eligibility comes from the LOCKED protocol's thresholds, nothing else
    need = ("min_dev_positives", "min_dev_negatives", "min_fold_positives", "min_fold_negatives")
    if not isinstance(sup, dict) or any(not isinstance(sup.get(k), int) or isinstance(sup.get(k), bool) or sup[k] < 1 for k in need):
        raise Refused("protocol_support_limits_missing")
    yy, ff = matrix[1], matrix[3]
    if sum(yy) < sup["min_dev_positives"] or len(yy) - sum(yy) < sup["min_dev_negatives"]:
        raise Refused("support_not_established:dev")
    for f in sorted(set(ff)):
        pos = sum(v for v, g in zip(yy, ff) if g == f)
        n = sum(1 for g in ff if g == f)
        if pos < sup["min_fold_positives"] or n - pos < sup["min_fold_negatives"]:
            raise Refused("support_not_established:fold")
    keys = ("rows", "y", "learners", "folds", "features")
    if sha(dict(zip(keys, matrix[:4] + [matrix[4]]))) != expect["dev_matrix_sha256"]:
        raise Refused("dev_matrix_hash_mismatch")


def check_bound(bound, features, grid, rule, calibration, threshold_policy, seed):
    """QA-18-05: training configuration must equal the locked protocol (feature allowlist, candidate grid, rule, calibration, threshold rule, seed).
    Returns the protocol's bootstrap block. `bound` = {"protocol": locked protocol, "lock": its lock record}."""
    if not isinstance(bound, dict) or set(bound) != {"protocol", "lock"} or not isinstance(bound["protocol"], dict) or not isinstance(bound["lock"], dict):
        raise Refused("protocol_binding_required")
    p, L = bound["protocol"], bound["lock"]
    if sha(p) != L.get("protocol_sha256") or sha({k: v for k, v in L.items() if k != "lock_sha256"}) != L.get("lock_sha256"):
        raise Refused("protocol_lock_mismatch")
    mc = p.get("model_config")
    if not isinstance(mc, dict):
        raise Refused("protocol_without_model_config")
    if sorted(features) != sorted(p["feature_allowlist"]) or len(set(features)) != len(features):
        raise Refused("features_not_protocol_allowlist")
    if grid != mc["candidate_grid"]:
        raise Refused("grid_not_protocol_grid")
    if rule != mc["rule"]:
        raise Refused("rule_not_protocol_rule")
    if calibration != mc["calibration"]:
        raise Refused("calibration_not_protocol")
    if threshold_policy != mc["threshold_rule"]:
        raise Refused("threshold_policy_not_protocol")
    if seed != p["seed"]:
        raise Refused("seed_not_protocol")
    return mc["bootstrap"]


def authorize_candidates(run, names):
    """R-01 (v1.12): each candidate re-verifies ALL authorizations it needs (its dependency items included) at the training boundary, exactly as
    gate.plan() reports them. A gate-blocked candidate is never executed. Returns {candidate: authorization}."""
    need = dict(gate.CANDIDATES)
    out = {}
    for n in names:
        if n not in need:
            raise Refused("candidate_unknown:" + str(n))
        try:
            out[n] = ev._authorize(run, extra=need[n])
        except ev.Refused as err:
            raise Refused("candidate_not_authorized:%s:%s" % (n, err)) from err
    return out


def develop(rows, y, learners, fold_ids, features, grid, rule, calibration, threshold_policy, seed, run, tracker=None, bound=None, expect=None):
    """Development-only comparison of the supplied candidates. Preprocessing is re-fitted inside every training fold; the out-of-fold
    predictions of each candidate are scored (AP primary). Selection rule (declared before looking at results): highest development OOF average
    precision among M2-M5, and its clustered interval must lie above the prevalence baseline, otherwise NOTHING is selected."""
    auth = ev._authorize(run)
    cand_names = ["M0-prevalence"] + (["M1-rule"] if rule is not None else []) + [n for n in ORDER if n in grid]
    if not isinstance(grid, dict) or set(grid) - set(ORDER[2:]):
        raise Refused("grid_has_unknown_candidate")
    cand_auth = authorize_candidates(run, cand_names)  # R-01: per-candidate authorization (dependency items included)
    if not (len(rows) == len(y) == len(learners) == len(fold_ids)) or not rows:
        raise Refused("inputs_length_mismatch")
    if calibration not in ("none", "platt"):
        raise Refused("calibration_method_invalid")
    boot = {"dev_resamples": 200, "dev_tail": 0.05, "seed": seed}  # SYNTHETIC_CONFIG: only reachable in SYNTHETIC_TEST mode
    if bound is not None or auth["scope"] != SYNTHETIC_SCOPE:
        boot = check_bound(bound, features, grid, rule, calibration, threshold_policy, seed)  # research mode REQUIRES the locked protocol
        if auth["scope"] != SYNTHETIC_SCOPE:
            check_research_bindings(bound, run, expect, [rows, y, learners, fold_ids, features])  # R-02/R-03
    check_learner_isolation(learners, fold_ids)
    results = []
    base_oof = [sum(y) / len(y)] * len(y)  # constant score: AP equals the prevalence (a leave-fold-out prevalence would be anti-informative)
    results.append(_entry("M0-prevalence", {}, base_oof, y, learners, boot))
    if rule is not None:
        rp = ev.fit_rule(rule, run)["predict"](rows)
        results.append(_entry("M1-rule", rule, rp, y, learners, boot))
    for name, params in _grid_items(grid):
        oof = [None] * len(rows)
        for f in sorted(set(fold_ids)):
            tr = [i for i in range(len(rows)) if fold_ids[i] != f]
            va = [i for i in range(len(rows)) if fold_ids[i] == f]
            pre = fit_preprocessor([rows[i] for i in tr], features)
            m = fit_model(name, transform(pre, [rows[i] for i in tr]), [y[i] for i in tr], params, seed)
            for i, p in zip(va, predict_proba(m, transform(pre, [rows[i] for i in va]))):
                oof[i] = p
        results.append(_entry(name, params, oof, y, learners, boot))
    for r in results:  # v1.15: the same descriptive metrics for every candidate, development out-of-fold only; they play no part in selection
        r["development_metrics"] = _development_metrics(y, r["oof"], learners, boot, threshold_policy)
    for r in results:
        if tracker is not None:
            tracker.log({"stage": "development", "model": r["model"], "params": r["params"], "seed": seed, "dev_oof_ap": r["ap"], "scope": auth["scope"]})
    base_ap = results[0]["ap"]
    cand = [r for r in results[2 if rule is not None else 1:] if r["ap"] != ev.NOT_ESTIMABLE]
    best = None
    for r in cand:  # grid order is deterministic, ties keep the earlier (simpler) candidate
        if best is None or r["ap"] > best["ap"] + 1e-15:
            best = r
    lo = best["ap_interval"]["interval"][0] if best is not None and best["ap_interval"] != ev.NOT_ESTIMABLE and best["ap_interval"]["interval"] != ev.NOT_ESTIMABLE else None
    selected = best if (lo is not None and base_ap != ev.NOT_ESTIMABLE and lo > base_ap) else None
    out = {"results": [{k: v for k, v in r.items() if k != "oof"} for r in results], "selected": None, "authorization": auth, "imbalance": imbalance_report(y),
           "selection_rule": "highest development OOF average precision among M2-M5; its learner-clustered AP interval must lie entirely above the M0 prevalence AP (interval tail is a protocol parameter); no numeric margin invented"}
    if selected is None:
        out["note"] = "NO_MODEL_SELECTED: no candidate's clustered AP interval lay above the prevalence baseline on development out-of-fold predictions"
        return out
    cal = fit_platt(selected["oof"], y) if calibration == "platt" else {"method": "none"}
    calp = apply_calibration(cal, selected["oof"])
    thr = choose_threshold(y, calp, threshold_policy)
    pre = fit_preprocessor(rows, features)
    model = fit_model(selected["model"], transform(pre, rows), y, selected["params"], seed)
    out["selected"] = {"model_name": selected["model"], "params": selected["params"], "preprocessor": pre, "model": model, "calibration": cal, "threshold": thr,
                       "features": list(features), "seed": seed, "dev_oof_ap": selected["ap"], "dev_data_sha256": sha([rows, y, learners, fold_ids]),
                       "learner_isolation": "VERIFIED_EACH_LEARNER_IN_ONE_FOLD", "protocol_bound": bound is not None,
                       "implementation": VERSION, "candidate_authorizations": sorted(cand_auth)}
    return out


def _entry(name, params, oof, y, learners, boot):
    ap = ev.average_precision(y, oof, "drop") if any(v is not None for v in oof) else ev.NOT_ESTIMABLE
    ci = ev.NOT_ESTIMABLE
    if ap != ev.NOT_ESTIMABLE and all(v is not None for v in oof):
        ci = ev.cluster_bootstrap(ev.average_precision, y, oof, learners, boot["dev_resamples"], boot["seed"], boot["dev_tail"])
    return {"model": name, "params": params, "ap": ap, "ap_interval": ci, "oof": oof}


def _development_metrics(y, oof, learners, boot, threshold_policy):
    """ROC-AUC (with learner-clustered interval), Brier, and precision/recall/F1/confusion at the threshold the declared rule picks on these same out-of-fold
    scores (therefore optimistic, and labelled so). Uncalibrated scores. NOT_ESTIMABLE when a score is missing."""
    if any(v is None for v in oof):
        return ev.NOT_ESTIMABLE
    thr = choose_threshold(y, oof, threshold_policy)
    at = ev.threshold_metrics(y, oof, thr["threshold"])
    return {"roc_auc": ev.roc_auc(y, oof), "roc_auc_interval": ev.cluster_bootstrap(ev.roc_auc, y, oof, learners, boot["dev_resamples"], boot["seed"], boot["dev_tail"]),
            "brier": ev.brier(y, oof), "threshold": thr["threshold"], "precision": at["precision"], "recall": at["recall"], "f1": at["f1"], "confusion": at["confusion"],
            "note": "development_out_of_fold_threshold_chosen_on_the_same_scores"}


def freeze(selected, protocol_sha256, frozen_on, dev_membership_sha256):
    """Model-selection freeze record, created BEFORE the holdout is opened. The hash binds model, preprocessing, calibration, threshold, features."""
    need = ("model_name", "params", "preprocessor", "model", "calibration", "threshold", "features", "seed", "implementation")
    if not isinstance(selected, dict) or any(k not in selected for k in need) or not isinstance(protocol_sha256, str) or len(protocol_sha256) != 64 or not isinstance(frozen_on, str)             or not isinstance(dev_membership_sha256, str) or len(dev_membership_sha256) != 64:
        raise Refused("freeze_inputs_invalid")
    body = {k: selected[k] for k in ("model_name", "params", "preprocessor", "model", "calibration", "threshold", "features", "seed", "implementation")}
    body["dev_membership_sha256"] = dev_membership_sha256
    body["dev_data_sha256"] = selected.get("dev_data_sha256")
    rec = {"protocol_sha256": protocol_sha256, "frozen_on": frozen_on, "body": body}
    rec["selection_sha256"] = sha({"protocol_sha256": protocol_sha256, "body": body})
    return rec


def evaluate_frozen(freeze_record, rows, y, learners, run, bins, resamples, seed, tail):
    """The only route to the holdout. Re-authorizes stage S8 bound to the frozen selection hash; applies the frozen pipeline as is."""
    if not isinstance(freeze_record, dict) or sha({"protocol_sha256": freeze_record.get("protocol_sha256"), "body": freeze_record.get("body")}) != freeze_record.get("selection_sha256"):
        raise Refused("freeze_record_altered")
    run8 = dict(run, request=dict(run["request"], selection_sha256=freeze_record["selection_sha256"], protocol_sha256=freeze_record["protocol_sha256"]))
    try:
        auth = gate.authorize_execution("S8_HOLDOUT_EVALUATION", run8["evidence"], run8["ctx"], run8["request"])
    except gate.NotAuthorized as err:
        raise Refused("holdout_not_authorized:" + err.code) from err
    b = freeze_record["body"]
    X = transform(b["preprocessor"], rows)
    p = apply_calibration(b["calibration"], predict_proba(b["model"], X))
    rep = ev.full_report(y, p, b["threshold"]["threshold"], bins, scope=auth["scope"])
    rep["ap_interval"] = ev.cluster_bootstrap(ev.average_precision, y, p, learners, resamples, seed, tail)
    rep["roc_auc_interval"] = ev.cluster_bootstrap(ev.roc_auc, y, p, learners, resamples, seed, tail)  # v1.15
    rep["brier_interval"] = ev.cluster_bootstrap(ev.brier, y, p, learners, resamples, seed, tail)  # v1.15
    rep["authorization"] = auth
    rep["selection_sha256"] = freeze_record["selection_sha256"]
    return rep


# ---- experiment tracking and serialization ---------------------------------------------------------------------------------------------------
class Tracker:
    """Append-only JSON-lines experiment log with a hash chain (tamper evident). No identifiers or raw rows are logged."""

    def __init__(self, path):
        self.path, self.prev = path, "0" * 64
        if os.path.exists(path):
            raise Refused("tracker_file_exists")

    def log(self, entry):
        rec = dict(entry, prev=self.prev, seq=getattr(self, "n", 0))
        rec["entry_sha256"] = sha(rec)
        self.prev, self.n = rec["entry_sha256"], rec["seq"] + 1
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(canon(rec) + "\n")
        return rec["entry_sha256"]


def verify_log(path):
    prev, n = "0" * 64, 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            body = {k: v for k, v in rec.items() if k != "entry_sha256"}
            if rec["prev"] != prev or rec["seq"] != n or sha(body) != rec["entry_sha256"]:
                return False
            prev, n = rec["entry_sha256"], n + 1
    return True


def serialize(selected, provenance):
    """Deterministic JSON bytes + sha256 for a fitted pipeline with provenance (dataset manifest, protocol, environment, scope)."""
    doc = {"pipeline": {k: selected[k] for k in ("model_name", "params", "preprocessor", "model", "calibration", "threshold", "features", "seed", "implementation")},
           "provenance": provenance}
    raw = canon(doc).encode("utf-8")
    return raw, hashlib.sha256(raw).hexdigest()
