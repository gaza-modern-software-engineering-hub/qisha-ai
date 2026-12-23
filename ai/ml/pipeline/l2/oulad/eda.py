"""Exploratory analysis for the OULAD workflow (v1.7). Standard library only. Aggregates only; no identifiers; no per-learner values.

Two separate reports, both built from DEVELOPMENT rows only (never the holdout presentation, enforced by `check_dev_only`):
  * quality_inspection  - label-free structure: enrollment counts, eligibility states, feature known/unknown and unknown reasons;
  * development_eda     - development labels: labelled/positive/negative counts, prevalence, per-fold support, feature distributions.
Holdout distributions, labels and performance are NOT produced here. The only pre-lock holdout evidence is the booleans of the predeclared,
independently controlled support verification in season.verify_holdout_support (RESTRICTED output).

Small-cell protection (min_cell is owner-set; this module invents no threshold):
  * primary suppression of every positive cell below min_cell (zero cells are reported: "no positives" is a class-support fact);
  * COMPLEMENTARY suppression across every declared sum relation (total = parts), repeated until no suppressed cell is uniquely
    determined by the published ones - solved with exact rational linear algebra, so cross-table sums cannot reconstruct a cell;
  * ratios are published only when numerator and denominator are both published."""
from collections import Counter
from fractions import Fraction

SUPPRESSED = "<suppressed>"


class Refused(ValueError):
    pass


def _min_cell(m):
    if not isinstance(m, int) or isinstance(m, bool) or m < 1:
        raise ValueError("min_cell_invalid")
    return m


def determined(cells, suppressed, relations):
    """Names in `suppressed` whose value is uniquely fixed by the relations (total = sum(parts)) and the published cells."""
    unk = sorted(suppressed)
    if not unk:
        return set()
    col = {n: i for i, n in enumerate(unk)}
    rows = []
    for tot, parts in relations:
        coef = {tot: 1}
        for p in parts:
            coef[p] = coef.get(p, 0) - 1
        row = [Fraction(0)] * (len(unk) + 1)
        for n, c in coef.items():
            if n in col:
                row[col[n]] += c
            else:
                row[-1] -= c * cells[n]
        if any(row[:-1]):
            rows.append(row)
    piv_rows, r = [], 0
    for c in range(len(unk)):
        p = next((i for i in range(r, len(rows)) if rows[i][c] != 0), None)
        if p is None:
            continue
        rows[r], rows[p] = rows[p], rows[r]
        rows[r] = [x / rows[r][c] for x in rows[r]]
        for i in range(len(rows)):
            if i != r and rows[i][c] != 0:
                f = rows[i][c]
                rows[i] = [a - f * b for a, b in zip(rows[i], rows[r])]
        r += 1
    out = set()
    for i in range(r):
        nz = [j for j in range(len(unk)) if rows[i][j] != 0]
        if len(nz) == 1:
            out.add(unk[nz[0]])
    return out


def publish(cells, relations, min_cell):
    """cells {name: non-negative int}; relations [(total_name, [part_names])]. Returns {name: int | SUPPRESSED} with complementary suppression."""
    _min_cell(min_cell)
    for tot, parts in relations:
        if any(n not in cells for n in [tot] + list(parts)):
            raise ValueError("relation_names_unknown_cell")
        if cells[tot] != sum(cells[p] for p in parts):
            raise ValueError("relation_does_not_hold")
    sup = {n for n, v in cells.items() if 0 < v < min_cell}
    while True:
        det = determined(cells, sup, relations)
        if not det:
            break
        # choose the smallest published positive cell sharing a relation with a determined cell; fall back to any published cell of the relation
        # hide the determined cell by also suppressing the smallest PUBLISHED positive cell of a relation that touches the suppressed set
        # (first the relations touching the determined cells, then any relation touching a suppressed cell); repeat until nothing is determined
        cand = []
        for focus in (det, sup):
            names = {n for r in relations if set([r[0]] + list(r[1])) & focus for n in [r[0]] + list(r[1])}
            cand = sorted((n for n in names if n not in sup and cells[n] > 0), key=lambda n: (cells[n], n)) or sorted((n for n in names if n not in sup), key=lambda n: (cells[n], n))
            if cand:
                break
        if not cand:
            break
        sup.add(cand[0])
    return {n: (SUPPRESSED if n in sup else v) for n, v in sorted(cells.items())}


def check_dev_only(rows, dev_presentation):
    """Every row must belong to the development presentation; the holdout presentation is refused outright."""
    for r in rows:
        if r["presentation_key"] != dev_presentation:
            raise Refused("holdout_or_foreign_rows_not_permitted_in_exploratory_analysis")


def _feature_cells(snapshot, rows, features, cells, relations):
    idx = {k: i for i, k in enumerate(snapshot["identifiers"])}
    if any(r["enrollment_key"] not in idx for r in rows):
        raise Refused("rows_not_in_snapshot")
    n = len(rows)
    for f in features:
        vals = [snapshot["features"][idx[r["enrollment_key"]]][f] for r in rows]
        unk = sum(1 for v in vals if v is None)
        hist = Counter(v for v in vals if v is not None)
        cells["f:%s:known" % f], cells["f:%s:unknown" % f] = n - unk, unk
        relations.append(("enrollments", ["f:%s:known" % f, "f:%s:unknown" % f]))
        hp = []
        for k, c in sorted(hist.items(), key=lambda x: str(x[0])):
            cells["f:%s:value:%s" % (f, k)] = c
            hp.append("f:%s:value:%s" % (f, k))
        if hp:
            relations.append(("f:%s:known" % f, hp))
        reasons = Counter(snapshot["unknown_reasons"][idx[r["enrollment_key"]]].get(f) for r in rows if snapshot["features"][idx[r["enrollment_key"]]][f] is None)
        rp = []
        for k, c in sorted(reasons.items(), key=lambda x: str(x[0])):
            cells["f:%s:reason:%s" % (f, k)] = c
            rp.append("f:%s:reason:%s" % (f, k))
        if rp:
            relations.append(("f:%s:unknown" % f, rp))


def _group(pub, prefix):
    return {k[len(prefix):]: v for k, v in pub.items() if k.startswith(prefix)}


def _state_cells(rows, cells, rel):
    states = Counter(r["state"] for r in rows)
    cells["enrollments"] = len(rows)
    for s, c in states.items():
        cells["state:" + s] = c
    rel.append(("enrollments", ["state:" + s for s in sorted(states)]))
    return states


def quality_cells(snapshot, rows, features, dev_presentation):
    """The exact cells and sum relations of the quality report (also used by the adversarial tests)."""
    check_dev_only(rows, dev_presentation)
    cells, rel = {}, []
    _state_cells(rows, cells, rel)
    _feature_cells(snapshot, rows, features, cells, rel)
    return cells, rel


def quality_inspection(snapshot, rows, features, min_cell, dev_presentation):
    """Pre-training data-quality inspection of the development rows. Label-free."""
    _min_cell(min_cell)
    cells, rel = quality_cells(snapshot, rows, features, dev_presentation)
    pub = publish(cells, rel, min_cell)
    return {"report": "quality_inspection", "min_cell": min_cell, "scope": "development_rows_only", "enrollments": pub["enrollments"],
            "states": _group(pub, "state:"),
            "features": {f: {"known": pub["f:%s:known" % f], "unknown": pub["f:%s:unknown" % f], "unknown_reasons": _group(pub, "f:%s:reason:" % f)} for f in features}}


def development_cells(snapshot, rows, features, dev_presentation, folds, label_states):
    check_dev_only(rows, dev_presentation)
    by_key = {r["enrollment_key"]: r for r in rows}
    cells, rel = {}, []
    states = _state_cells(rows, cells, rel)
    lab = [r for r in rows if r["label"] is not None]
    pos = sum(1 for r in lab if r["label"] == 1)
    cells.update({"labelled": len(lab), "positives": pos, "negatives": len(lab) - pos})
    rel.append(("labelled", ["positives", "negatives"]))
    lp = ["state:" + s for s in sorted(states) if s in label_states]
    if lp and cells["labelled"] == sum(cells[x] for x in lp):
        rel.append(("labelled", lp))
    for fid, keys in sorted(folds.items()):
        if any(k not in by_key for k in keys):
            raise Refused("fold_key_outside_development_rows")
        fl = [by_key[k] for k in keys if by_key[k]["label"] is not None]
        fp = sum(1 for r in fl if r["label"] == 1)
        cells.update({"fold:%s:labelled" % fid: len(fl), "fold:%s:positives" % fid: fp, "fold:%s:negatives" % fid: len(fl) - fp})
        rel.append(("fold:%s:labelled" % fid, ["fold:%s:positives" % fid, "fold:%s:negatives" % fid]))
    fl_names = ["fold:%s:labelled" % fid for fid in sorted(folds)]
    if fl_names and sum(cells[n] for n in fl_names) == cells["labelled"]:
        rel.append(("labelled", fl_names))
    _feature_cells(snapshot, rows, features, cells, rel)
    return cells, rel


def development_eda(snapshot, rows, features, min_cell, dev_presentation, folds, label_states):
    """Development-only exploratory analysis. `folds` = {fold: [enrollment_key]} (development keys only); labels are the rows' own."""
    _min_cell(min_cell)
    cells, rel = development_cells(snapshot, rows, features, dev_presentation, folds, label_states)
    pub = publish(cells, rel, min_cell)

    def ratio(a, b):
        return "%d/%d" % (cells[a], cells[b]) if SUPPRESSED not in (pub[a], pub[b]) else SUPPRESSED
    return {"report": "development_eda", "min_cell": min_cell, "scope": "development_rows_only", "labelled": pub["labelled"], "positives": pub["positives"],
            "negatives": pub["negatives"], "prevalence": ratio("positives", "labelled"), "states": _group(pub, "state:"),
            "folds": {fid: {"labelled": pub["fold:%s:labelled" % fid], "positives": pub["fold:%s:positives" % fid], "negatives": pub["fold:%s:negatives" % fid],
                            "prevalence": ratio("fold:%s:positives" % fid, "fold:%s:labelled" % fid)} for fid in sorted(folds)},
            "features": {f: {"distribution": _group(pub, "f:%s:value:" % f)} for f in features}}
