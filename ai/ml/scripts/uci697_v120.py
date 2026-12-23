"""v1.20 (research venv): academic-progression research objective on UCI 697 (dropout versus graduate). EXPLORATORY, a separate objective from T01.
    env/research-venv/Scripts/python.exe -I -B scripts/uci697_v120.py --synthetic | --freeze | --real
Aggregates only. The data are a single static table: there is no event time, so no timing or reporting-delay claim is made, and there is no independent evaluation (EXTERNAL_VALIDATION_UNAVAILABLE)."""
import io
import json
import sys
import time
import warnings
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "oulad"))
sys.path.insert(0, str(ROOT / "pipeline" / "l2" / "xai"))
import explain as xp  # noqa: E402
import research_v118 as rv  # noqa: E402
import robust_features as rf  # noqa: E402

warnings.filterwarnings("ignore")
OUT = ROOT / "verification" / "l2" / "v120"
CONFIG = ROOT / "contracts" / "research-v120-uci.json"
FREEZE = OUT / "protocol_freeze_uci.json"
RAW = ROOT / "data-RESTRICTED" / "uci697-portalegre" / "raw" / "uci697.zip"
FROZEN_FILES = ["ML-handover-v1.20/UCI697_Protocol_v1.20.md", "contracts/research-v120-uci.json", "scripts/uci697_v120.py", "pipeline/l2/xai/explain.py", "pipeline/l2/oulad/research_v118.py",
                "pipeline/l2/oulad/robust_features.py"]


def load(synthetic=False):
    if synthetic:
        rng = np.random.default_rng(1)
        n = 600
        df = pd.DataFrame({"Application mode": rng.integers(1, 6, n), "Application order": rng.integers(0, 5, n), "Course": rng.integers(1, 5, n), "Daytime/evening attendance": rng.integers(0, 2, n),
                           "Previous qualification": rng.integers(1, 4, n), "Previous qualification (grade)": rng.normal(130, 10, n), "Admission grade": rng.normal(125, 10, n), "Age at enrollment": rng.integers(17, 40, n)})
        for sem in ("1st", "2nd"):
            for k in ("credited", "enrolled", "evaluations", "approved", "grade", "without evaluations"):
                df["Curricular units %s sem (%s)" % (sem, k)] = rng.integers(0, 8, n)
        for k in ("Debtor", "Tuition fees up to date", "Scholarship holder"):
            df[k] = rng.integers(0, 2, n)
        risk = (df["Curricular units 1st sem (approved)"] < 3).astype(int) * 0.5 + rng.random(n) * 0.5
        df["Target"] = np.where(risk > 0.6, "Dropout", np.where(risk > 0.4, "Enrolled", "Graduate"))
        return df
    with zipfile.ZipFile(RAW) as z:
        df = pd.read_csv(io.BytesIO(z.read("data.csv")), sep=";")
    df.columns = [c.strip() for c in df.columns]
    return df


def build(cfg, cols, name, params):
    cats = [c for c in cols if c in cfg["categorical"]]
    nums = [c for c in cols if c not in cats]
    pre = ColumnTransformer([("cat", OneHotEncoder(handle_unknown="ignore", min_frequency=20, sparse_output=False), cats),
                             ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), nums)], verbose_feature_names_out=False)
    if name == "LR":
        est = LogisticRegression(max_iter=5000, **params)
    elif name == "HGB":
        est = HistGradientBoostingClassifier(random_state=cfg["seed"], early_stopping=False, **params)
    else:
        est = RandomForestClassifier(random_state=cfg["seed"], n_jobs=2, max_features="sqrt", **params)
    return Pipeline([("pre", pre), ("est", est)])


def params_of(cfg, name):
    return [{"C": c} for c in cfg["models"]["LR"]["C"]] if name == "LR" else [cfg["models"][name]]


def cv(df, y, cols, name, cfg, keep=False):
    outer = list(StratifiedKFold(cfg["outer_folds"], shuffle=True, random_state=cfg["seed"]).split(df, y))
    prob, folds = np.zeros(len(y)), []
    for train, test in outer:
        best, top = params_of(cfg, name)[0], None
        if name == "LR":
            for p in params_of(cfg, name):
                inner = np.zeros(len(train))
                for a, b in StratifiedKFold(cfg["inner_folds"], shuffle=True, random_state=cfg["seed"] + 1).split(train, y[train]):
                    m = build(cfg, cols, name, p).fit(df.iloc[train[a]][cols], y[train[a]])
                    inner[b] = m.predict_proba(df.iloc[train[b]][cols])[:, 1]
                s = average_precision_score(y[train], inner)
                if top is None or s > top:
                    top, best = s, p
        m = build(cfg, cols, name, best).fit(df.iloc[train][cols], y[train])
        prob[test] = m.predict_proba(df.iloc[test][cols])[:, 1]
        if keep:
            folds.append({"model": m, "train": train, "test": test, "params": best})
    return prob, folds


def calib_slope(p, y):
    z = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6))).reshape(-1, 1)
    return float(LogisticRegression(C=1e6, max_iter=5000).fit(z, y).coef_[0][0])


def block(y, p, cfg, boot):
    out = {"ap": float(average_precision_score(y, p)), "auroc": float(roc_auc_score(y, p)), "ap_ci": [float(np.quantile([average_precision_score(y[i], p[i]) for i in boot], q)) for q in (0.025, 0.975)],
           "prevalence": float(y.mean()), "coverage": 1.0, "abstention": 0.0, "budgets": {}}
    if p.min() >= 0 and p.max() <= 1:
        out["brier"], out["calibration_slope"] = float(brier_score_loss(y, p)), calib_slope(p, y)
    for b in cfg["budgets"]:
        r = rv.at_budget(p.tolist(), y.tolist(), b)
        pr_, rc = r["precision"], r["recall"]
        out["budgets"][str(b)] = {"alert_rate": r["alert_share"], "precision": pr_, "recall": rc, "f1": (2 * pr_ * rc / (pr_ + rc)) if rc and pr_ + rc else 0.0}
    return out


def explain_set(df, y, cols, name, cfg):
    _, folds = cv(df, y, cols, name, cfg, keep=True)
    perm = []
    coefs, shap = [], []
    for f in folds:
        m, test = f["model"], f["test"]
        sub = df.iloc[test][cols]
        rows = sub.values.tolist()

        def predict(R, m=m):
            return m.predict_proba(pd.DataFrame(R, columns=cols))[:, 1].tolist()
        perm.append(xp.permutation_importance(predict, rows, y[test].tolist(), lambda a, b: average_precision_score(a, b), {c: [i] for i, c in enumerate(cols)}, cfg["perm_repeats"], cfg["seed"]))
        if name == "LR":
            pre, lr = m["pre"], m["est"]
            names = list(pre.get_feature_names_out())
            Z = pre.transform(sub)
            Zt = pre.transform(df.iloc[f["train"]][cols])
            phi = lr.coef_[0] * (Z - Zt.mean(axis=0))
            raw = {c: 0.0 for c in cols}
            for j, n in enumerate(names):
                owner = next((c for c in cols if n == c or n.startswith(c + "_")), n)
                raw[owner] = raw.get(owner, 0.0) + float(np.abs(phi[:, j]).mean())
            coefs.append(dict(zip(names, lr.coef_[0].tolist())))
            shap.append(raw)
    res = {"perm_drop_mean": {c: float(np.mean([f[c]["drop"] for f in perm])) for c in cols}, "stability": xp.stability([[f[c]["drop"] for c in cols] for f in perm])}
    if name == "LR":
        labels = sorted(set().union(*[set(c) for c in coefs]))
        allc = [[c.get(l, 0.0) for l in labels] for c in coefs]
        ss = xp.sign_stability(allc)
        res["unstable_coefficient_directions"] = [l for l, s in zip(labels, ss) if s["unstable"]][:40]
        res["n_coefficients"] = len(labels)
        res["linear_shap_mean_abs_by_raw_feature"] = {c: float(np.mean([f.get(c, 0.0) for f in shap])) for c in cols}
        res["coefficient_stability"] = xp.stability(allc)
    return res


def run(cfg, out_dir, synthetic=False):
    df = load(synthetic)
    df = df[df["Target"].isin(["Dropout", "Graduate"])].reset_index(drop=True)
    y = (df["Target"] == "Dropout").astype(int).values
    rng = np.random.default_rng(cfg["seed"])
    boot = [rng.integers(0, len(y), len(y)) for _ in range(cfg["bootstrap_resamples"])]
    result = {"label": "SYNTHETIC_MACHINERY_CHECK" if synthetic else "EXPLORATORY_DEVELOPMENT_ONLY_NOT_CONFIRMATORY", "objective": cfg["objective"], "rows": int(len(y)), "positives": int(y.sum()),
              "external_validation": "EXTERNAL_VALIDATION_UNAVAILABLE", "sets": {}, "baselines": {}, "explain": {}, "excluded": cfg["excluded"]}
    result["baselines"]["prevalence"] = block(y, np.full(len(y), y.mean()), cfg, boot)
    oof = {}
    for sname, cols in cfg["feature_sets"].items():
        cols = [c for c in cols if c in df.columns]
        for name in ("LR", "HGB", "RF"):
            t = time.time()
            p, _ = cv(df, y, cols, name, cfg)
            oof["%s|%s" % (sname, name)] = p
            result["sets"]["%s|%s" % (sname, name)] = dict(block(y, p, cfg, boot), seconds=round(time.time() - t, 1), n_raw_features=len(cols))
            print(sname, name, "AP %.4f AUC %.4f" % (result["sets"]["%s|%s" % (sname, name)]["ap"], result["sets"]["%s|%s" % (sname, name)]["auroc"]), flush=True)
        if "Curricular units 1st sem (approved)" in df.columns and "Curricular units 1st sem (enrolled)" in df.columns and "1st" in " ".join(cols):
            rule = -(df["Curricular units 1st sem (approved)"] / df["Curricular units 1st sem (enrolled)"].replace(0, np.nan)).fillna(df["Curricular units 1st sem (approved)"].median() / max(1.0, df["Curricular units 1st sem (enrolled)"].median())).values
            result["baselines"]["rule_lowest_first_semester_approval_ratio|" + sname] = block(y, rule, cfg, boot)
    big = [rng.integers(0, len(y), len(y)) for _ in range(cfg["primary_resamples"])]
    prim = {}
    for name, ka, kb in (("P1_S2_minus_S1_LR", "S2_after_first_semester|LR", "S1_admission_time|LR"), ("P2_HGB_minus_LR_on_S2", "S2_after_first_semester|HGB", "S2_after_first_semester|LR")):
        d = [average_precision_score(y[i], oof[ka][i]) - average_precision_score(y[i], oof[kb][i]) for i in big]
        prim[name] = {"difference": float(average_precision_score(y, oof[ka]) - average_precision_score(y, oof[kb])), "ci": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))], "p": rf.bootstrap_p(d)}
    adj = rf.holm([v["p"] for v in prim.values()])
    for (k, v), a in zip(prim.items(), adj):
        v["holm_p"] = a
    result["primary"] = prim
    for sname in ("S1_admission_time", "S2_after_first_semester"):
        cols = [c for c in cfg["feature_sets"][sname] if c in df.columns]
        for name in ("LR", "HGB"):
            result["explain"]["%s|%s" % (sname, name)] = explain_set(df, y, cols, name, cfg)
            print("explain", sname, name, flush=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "uci697_v1.20.json").write_bytes((json.dumps(result, indent=1, sort_keys=True, default=lambda o: o.item() if hasattr(o, "item") else str(o)) + "\n").encode("utf-8"))
    return result


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    mode = sys.argv[1:]
    if mode == ["--synthetic"]:
        run(dict(cfg, bootstrap_resamples=20, primary_resamples=30, perm_repeats=1, models={"LR": {"C": [1.0]}, "HGB": {"max_iter": 10}, "RF": {"n_estimators": 10, "max_depth": 3}}), OUT / "synthetic", True)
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
