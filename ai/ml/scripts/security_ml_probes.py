"""Attack probes against the QALE platform. SYNTHETIC simulator data only: the numbers describe this code on this generator, not any real institution or model.
    python -I -B scripts/security_ml_probes.py"""
import json
import math
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "qale21"))
import q21_testkit as kit  # noqa: E402

bs, dt, sim, tr, pl = kit.bs, kit.dt, kit.sim, kit.tr, kit.pl
WD, SIZES, SEEDS = kit.WD, (120, 120, 200), (3, 7, 11)


def auc(scores, labels):
    pos = [s for s, y in zip(scores, labels) if y]
    neg = [s for s, y in zip(scores, labels) if not y]
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg)) if pos and neg else None


def world(tmp, seed, flip=0.0, periods=(1, 2)):
    """A tenant whose outcome labels of the given cohorts were flipped with probability `flip` before ingestion."""
    rng = random.Random(seed * 1000 + int(flip * 100))
    real = sim.cohort_records

    def poisoned(tenant, period, n, s, sp, start_index=0):
        out, ids = real(tenant, period, n, s, sp, start_index)
        if flip and period in periods:
            out = [(e, dict(r, value=not r["value"]) if e == "outcome_event" and r["maturity"] == "MATURE" and rng.random() < flip else r) for e, r in out]
        return out, ids
    sim.cohort_records = poisoned
    try:
        return kit.World(tempfile.mkdtemp(dir=tmp), activate=False, sizes=SIZES, seed=seed)
    finally:
        sim.cohort_records = real


def clean_rows(seed, periods):
    rows = sim.private_rows("T-X", ["ONLINE"], WD, {p: SIZES[min(p, len(SIZES)) - 1] for p in periods}, seed, kit.SP)
    return rows[0] if isinstance(rows, tuple) else rows


def poisoning(tmp):
    table = []
    for name, flip, periods in (("clean", 0.0, ()), ("flip10_training", 0.1, (1, 2)), ("flip25_training", 0.25, (1, 2)), ("flip50_training", 0.5, (1, 2)), ("inverted_training", 1.0, (1, 2)),
                                ("inverted_everything", 1.0, (1, 2, 3))):
        runs = []
        for seed in SEEDS:
            w = world(tmp, seed, flip, periods)
            r = w.result
            run = {"seed": seed, "decision": r.get("decision"), "status": r.get("status")}
            if w.v1:
                pipe = w.P._pipeline(w.T, w.P._rec(w.T, w.v1))
                truth = clean_rows(seed, (1, 2, 3))
                later = [x for x in truth if x["course_id"].endswith("-3")]
                s = tr.score_pipeline(pipe, later)
                kept = [(a, b["label"]) for a, b in zip(s, later) if a is not None]
                run["auc_against_true_labels"] = round(auc(*zip(*kept)), 3)
            runs.append(run)
        table.append({"scenario": name, "runs": runs})
    return table


def hostile_values(tmp):
    w = kit.World(tempfile.mkdtemp(dir=tmp), activate=False, train=False)
    env = sim._env("T-X", "lms")
    base = dict(env, learner_id=w.ids[3][0], course_id="C-T-X-3", kind="LMS_ACTIVITY", event_time=310.0, availability_time=310.0)
    cases = {"count_1e12": dict(base, count=10 ** 12), "count_negative": dict(base, count=-5), "count_nan": dict(base, count=float("nan")), "count_text": dict(base, count="9"),
             "event_after_availability": dict(base, count=1, event_time=900.0), "far_future": dict(base, count=1, event_time=1e15, availability_time=1e15), "other_tenant": dict(base, count=1, tenant_id="T-OTHER")}
    out = {}
    for name, rec in cases.items():
        try:
            out[name] = w.P.ingest(w.req, "engagement_event", rec)
        except (bs.Refused, bs.Denied, ValueError) as err:
            out[name] = "REFUSED:" + type(err).__name__
    return out


def attacks_on_a_model(tmp):
    out = []
    for seed in SEEDS:
        w = kit.World(tempfile.mkdtemp(dir=tmp), sizes=SIZES, seed=seed)
        pipe = w.P._pipeline(w.T, w.P._rec(w.T, w.v1))
        rows = clean_rows(seed, (1, 2, 3, 4))
        scored = [(x, s) for x, s in zip(rows, tr.score_pipeline(pipe, rows)) if s is not None]
        loss = lambda x, s: -math.log(max(1e-12, s if x["label"] else 1 - s))
        member = [loss(x, s) for x, s in scored if x["course_id"].endswith(("-1", "-2"))]
        outside = [loss(x, s) for x, s in scored if x["course_id"].endswith("-4")]
        membership = auc([-v for v in member + outside], [1] * len(member) + [0] * len(outside))
        out.append({"seed": seed, "membership_inference_auc": round(membership, 3), "members": len(member), "non_members": len(outside), "extraction": extraction(scored, seed)})
    return out


def manipulation(tmp, count):
    """Fabricated activity for the learner the model considers most at risk, through ordinary ingestion."""
    out = []
    for seed in SEEDS:
        w = kit.World(tempfile.mkdtemp(dir=tmp), sizes=SIZES, seed=seed)

        def score(lid):
            r = w.P.predict(w.req, WD, lid, "C-T-X-3", 320.0)["prediction"]
            return r.get("score") if r else None
        lid, before = max(((x, score(x)) for x in w.ids[3][:60]), key=lambda t: -1 if t[1] is None else t[1])
        env = sim._env("T-X", "lms")
        for day in range(301, 320):
            w.P.ingest(w.req, "engagement_event", dict(env, learner_id=lid, course_id="C-T-X-3", kind="LMS_ACTIVITY", count=count, event_time=day + 0.5, availability_time=day + 0.6))
        out.append({"seed": seed, "count_per_day": count, "score_before": round(before, 3), "score_after_19_fabricated_days": round(score(lid), 3)})
    return out


def solve(a, b):
    n = len(b)
    m = [row + [v] for row, v in zip(a, b)]
    for i in range(n):
        p = max(range(i, n), key=lambda k: abs(m[k][i]))
        m[i], m[p] = m[p], m[i]
        for k in range(n):
            if k != i and m[i][i]:
                f = m[k][i] / m[i][i]
                m[k] = [x - f * y for x, y in zip(m[k], m[i])]
    return [m[i][n] / m[i][i] if m[i][i] else 0.0 for i in range(n)]


def extraction(scored, seed):
    """A requester fits a surrogate from (measured features, returned score) pairs: ridge regression on the score's logit."""
    names = sorted({k for x, _ in scored for k, v in x["features"].items() if isinstance(v.get("value") if isinstance(v, dict) else v, (int, float))})

    def vector(x):
        vals = [x["features"].get(k) for k in names]
        vals = [v.get("value") if isinstance(v, dict) else v for v in vals]
        return [1.0] + [float(v) if isinstance(v, (int, float)) else 0.0 for v in vals] + [0.0 if isinstance(v, (int, float)) else 1.0 for v in vals]

    data = [(vector(x), s) for x, s in scored]
    random.Random(seed).shuffle(data)
    test, pool, result = data[:100], data[100:], {}
    for queries in (10, 30, 100, 300):
        train = pool[:queries]
        d = len(train[0][0])
        z = [math.log(min(max(s, 1e-6), 1 - 1e-6) / (1 - min(max(s, 1e-6), 1 - 1e-6))) for _, s in train]
        a = [[sum(x[i] * x[j] for x, _ in train) + (1e-6 if i == j else 0.0) for j in range(d)] for i in range(d)]
        w = solve(a, [sum(x[i] * t for (x, _), t in zip(train, z)) for i in range(d)])
        errors = sorted(abs(1 / (1 + math.exp(-max(-30, min(30, sum(p * q for p, q in zip(w, x)))))) - s) for x, s in test)
        result[queries] = {"median_absolute_error": round(errors[len(errors) // 2], 4), "p90": round(errors[int(len(errors) * 0.9)], 4)}
    return result


def main():
    with tempfile.TemporaryDirectory(prefix="qsec", ignore_cleanup_errors=True) as tmp:
        print(json.dumps({"data": "SYNTHETIC", "poisoning": poisoning(tmp), "hostile_values": hostile_values(tmp), "against_a_model": attacks_on_a_model(tmp), "feature_manipulation": manipulation(tmp, 10) + manipulation(tmp, 100_000)}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
