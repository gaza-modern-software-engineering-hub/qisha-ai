"""v1.20: paired pre/post skill analytics. Standard library only. Does NOT replace or alter the frozen W03 measurement rules; it is a separate, research-labelled module.

What is computed is what was observed: a change between two measurements of the same learner on the same instrument. It is never reported as a causal training effect.
Evidence levels: OBSERVED_IMPROVEMENT (a learner's own pre/post change), STATISTICAL_ASSOCIATION (a difference between groups that were not randomised), PREDICTED_IMPROVEMENT (a model;
not produced here), CAUSAL_TRAINING_IMPACT (never produced here). No mastery threshold is invented: a skill gap exists only against a reference level that the institution supplies."""
import math
import random

EVIDENCE = ("OBSERVED_IMPROVEMENT", "STATISTICAL_ASSOCIATION", "PREDICTED_IMPROVEMENT", "CAUSAL_TRAINING_IMPACT")
PRODUCED = ("OBSERVED_IMPROVEMENT", "STATISTICAL_ASSOCIATION")


class Unavailable(ValueError):
    pass


def _mean(v):
    return sum(v) / len(v)


def _sd(v):
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) if len(v) > 1 else 0.0


def check_pairs(pre, post, instrument_pre, instrument_post, scale_min, scale_max=None):
    """pre, post: {learner_id: score}. instrument_*: (instrument_id, version, assessor_basis). Returns a comparability report; `comparable` is False when anything makes the pairing unsafe."""
    problems = []
    if tuple(instrument_pre) != tuple(instrument_post):
        problems.append("instrument_or_assessor_basis_differs_between_occasions")
    both = sorted(set(pre) & set(post))
    only_pre, only_post = sorted(set(pre) - set(post)), sorted(set(post) - set(pre))
    for name, d in (("pre", pre), ("post", post)):
        for k, v in d.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                problems.append("non_numeric_score:%s" % name)
                break
            if v < scale_min or (scale_max is not None and v > scale_max):
                problems.append("score_outside_declared_scale:%s" % name)
                break
    if not both:
        problems.append("no_paired_learners")
    return {"comparable": not problems, "problems": problems, "paired": len(both), "only_pre": len(only_pre), "only_post": len(only_post)}


def gains(pre, post):
    return {k: post[k] - pre[k] for k in sorted(set(pre) & set(post))}


def normalized_gain(pre, post, scale_max):
    """Hake gain (post - pre) / (max - pre). Unavailable when the maximum possible score is unknown; a learner already at the maximum has no defined value."""
    if scale_max is None:
        raise Unavailable("scale_maximum_not_confirmed_from_the_instrument")
    out = {}
    for k in sorted(set(pre) & set(post)):
        room = scale_max - pre[k]
        out[k] = (post[k] - pre[k]) / room if room > 0 else None
    return out


def bootstrap_ci(values, statistic, resamples=5000, seed=0, level=0.95):
    rng = random.Random(seed)
    n = len(values)
    stats = sorted(statistic([values[rng.randrange(n)] for _ in range(n)]) for _ in range(resamples))
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    return [stats[int(lo * (resamples - 1))], stats[int(hi * (resamples - 1))]]


def cohort_gain(pre, post, resamples=5000, seed=0):
    g = list(gains(pre, post).values())
    if len(g) < 2:
        raise Unavailable("fewer_than_two_pairs")
    sd = _sd(g)
    return {"n": len(g), "mean_gain": _mean(g), "sd": sd, "ci95_bootstrap": bootstrap_ci(g, _mean, resamples, seed), "standardized_change_dz": (_mean(g) / sd) if sd > 0 else None,
            "improved": sum(1 for x in g if x > 0), "unchanged": sum(1 for x in g if x == 0), "declined": sum(1 for x in g if x < 0), "evidence_level": "OBSERVED_IMPROVEMENT"}


def group_difference(pre_a, post_a, pre_b, post_b, resamples=5000, seed=0):
    """Difference in mean gain between two groups that were not randomised (intact classes): an association, not an effect of training."""
    ga, gb = list(gains(pre_a, post_a).values()), list(gains(pre_b, post_b).values())
    if len(ga) < 2 or len(gb) < 2:
        raise Unavailable("fewer_than_two_pairs_in_a_group")
    rng = random.Random(seed)
    diffs = sorted(_mean([ga[rng.randrange(len(ga))] for _ in ga]) - _mean([gb[rng.randrange(len(gb))] for _ in gb]) for _ in range(resamples))
    pooled = ga + gb
    observed = _mean(ga) - _mean(gb)
    perm_rng, extreme = random.Random(seed + 1), 0
    for _ in range(resamples):
        perm_rng.shuffle(pooled)
        if abs(_mean(pooled[:len(ga)]) - _mean(pooled[len(ga):])) >= abs(observed) - 1e-12:
            extreme += 1
    sa, sb = _sd(ga), _sd(gb)
    sp = math.sqrt(((len(ga) - 1) * sa ** 2 + (len(gb) - 1) * sb ** 2) / (len(ga) + len(gb) - 2))
    return {"n_a": len(ga), "n_b": len(gb), "mean_gain_a": _mean(ga), "mean_gain_b": _mean(gb), "difference": observed, "ci95_bootstrap": [diffs[int(0.025 * (resamples - 1))], diffs[int(0.975 * (resamples - 1))]],
            "permutation_p": (extreme + 1) / (resamples + 1), "standardized_difference_d": (observed / sp) if sp > 0 else None, "evidence_level": "STATISTICAL_ASSOCIATION",
            "not_randomised": True, "note": "groups were intact classes; a difference in gains is not evidence that the training caused it. The permutation p and the interval treat each student as an independent unit, which intact classes do not guarantee (class-level clustering is ignored), so both are descriptive, not inferential."}


def pretest_adjusted_difference(pre_a, post_a, pre_b, post_b, resamples=2000, seed=0):
    """Group difference in post score after a linear adjustment for the pretest (ANCOVA by least squares, no interaction). Still an association for non-randomised groups."""
    rows = [(1.0, 1.0, pre_a[k], post_a[k]) for k in sorted(set(pre_a) & set(post_a))] + [(1.0, 0.0, pre_b[k], post_b[k]) for k in sorted(set(pre_b) & set(post_b))]
    if len(rows) < 6:
        raise Unavailable("too_few_pairs")

    def fit(data):
        # normal equations for y = b0 + b1*group + b2*pre
        s = [[0.0] * 3 for _ in range(3)]
        t = [0.0] * 3
        for _, g, x, y in data:
            v = (1.0, g, x)
            for i in range(3):
                t[i] += v[i] * y
                for j in range(3):
                    s[i][j] += v[i] * v[j]
        for c in range(3):  # Gauss-Jordan
            piv = max(range(c, 3), key=lambda r: abs(s[r][c]))
            if abs(s[piv][c]) < 1e-12:
                raise Unavailable("singular_design")
            s[c], s[piv], t[c], t[piv] = s[piv], s[c], t[piv], t[c]
            for r in range(3):
                if r != c:
                    f = s[r][c] / s[c][c]
                    for k in range(3):
                        s[r][k] -= f * s[c][k]
                    t[r] -= f * t[c]
        return [t[i] / s[i][i] for i in range(3)]
    base = fit(rows)
    rng = random.Random(seed)
    est = []
    for _ in range(resamples):
        try:
            est.append(fit([rows[rng.randrange(len(rows))] for _ in rows])[1])
        except Unavailable:
            continue
    est.sort()
    return {"adjusted_group_difference_in_post": base[1], "pre_slope": base[2], "ci95_bootstrap": [est[int(0.025 * (len(est) - 1))], est[int(0.975 * (len(est) - 1))]], "evidence_level": "STATISTICAL_ASSOCIATION", "not_randomised": True}


def skill_gap(score, reference_level):
    """A gap exists only against a reference level supplied by the institution; QISHA invents none."""
    if reference_level is None:
        raise Unavailable("no_institution_reference_level")
    return reference_level - score


def passport_evidence(learner_id, skill_id, instrument, pre, post, comparable_report, scale_max=None):
    """Prepares evidence for a Skill Passport; it does not issue or certify anything. Unavailable evidence stays explicit."""
    if not comparable_report["comparable"]:
        return {"learner_id": learner_id, "skill_id": skill_id, "status": "UNAVAILABLE", "reasons": comparable_report["problems"]}
    out = {"learner_id": learner_id, "skill_id": skill_id, "status": "EVIDENCE_PREPARED", "instrument": instrument, "pre": pre, "post": post, "gain": post - pre, "evidence_level": "OBSERVED_IMPROVEMENT",
           "normalized_gain": None, "limitations": ["a pre/post change does not show that the training caused it", "assessor basis as recorded by the source"]}
    if scale_max is not None and scale_max > pre:
        out["normalized_gain"] = (post - pre) / (scale_max - pre)
    return out
