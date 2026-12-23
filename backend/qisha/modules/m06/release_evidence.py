"""Per-person evidence for release decisions, and the matching public shape.

Membership is derived by running the run's own pinned engine once per person.
The per-person results must add up to the stored result, otherwise nothing is
released. This module decides no suppression: M11 does.
"""
import hashlib
import json
from fractions import Fraction

from .projection import CATALOGUE, COUNT_KEYS, _display
from .provenance import CalculationRun, _ENGINE_HANDLERS, _INPUTS, _decode

_ARABIC_DIGITS = str.maketrans("0123456789.", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669\u066b")
_SUMS = ("E", "K", "V", "A", "sum_delta", "sum_post", "sum_gap")
# Metrics that are exact statistics over a population, not a ratio of two cells.
_STATISTICS = {"improvement_pp": "delta", "improvement_raw": "delta",
               "mean_post_pct": "post", "mean_gap_pp": "gap"}


def member_evidence(request, row):
    identifier, snapshot_payload, result_payload, digest = row[:4]
    run = CalculationRun.from_storage(
        str(identifier), snapshot_payload=snapshot_payload,
        result_payload=result_payload, manifest_sha256=digest)
    if run.scope != {k: v for k, v in request.items() if k != "run_id"}:
        raise ValueError("release_evidence_scope")
    snapshot = _decode(json.loads(snapshot_payload))
    inputs = {key: snapshot[key] for key in snapshot.keys() & _INPUTS}
    compute = _ENGINE_HANDLERS[snapshot["engine_version"]]
    observations = list(inputs["observations"])
    eligible = sorted(set(inputs["eligible"]))
    # The engine judges policy approval against the first result of the whole
    # scope, so that judgement is made once and reused for every person.
    approved = inputs.get("policy_approved_at")
    first = [o["assessed_at"] for o in observations
             if o.get("member") in eligible and o.get("status") == "accepted"
             and o.get("occasion") in ("pre", "post") and o.get("score") is not None
             and o.get("assessed_at") is not None]
    if not first or (approved is not None and approved >= min(first)):
        approved = None

    stored = run.result
    cells = {key: [] for key in COUNT_KEYS}
    contributions = {"delta": {}, "post": {}, "gap": {}}
    totals = dict.fromkeys(_SUMS, 0)
    for member in eligible:
        one = compute(**dict(
            inputs, eligible=[member], policy_approved_at=approved,
            observations=[o for o in observations if o.get("member") == member]))
        for key in _SUMS:
            totals[key] += one[key]
        for key in COUNT_KEYS:
            if one[key]:
                cells[key].append(member)
        if one["K"]:
            contributions["delta"][member] = str(one["sum_delta"])
        if one["V"]:
            contributions["post"][member] = str(one["sum_post"])
            contributions["gap"][member] = str(one["sum_gap"])
    if any(totals[key] != stored[key] for key in _SUMS):
        raise ValueError("release_evidence_mismatch")
    basis = hashlib.sha256(json.dumps(
        run.versions, sort_keys=True, default=str).encode()).hexdigest()
    return {"manifest": digest, "basis": basis, "cells": cells,
            "contributions": contributions}


def _exact(value, unit, language):
    value = Fraction(value)
    display = _display(value)
    text = display.translate(_ARABIC_DIGITS) if language == "ar" else display
    if unit == "pct":
        text += "\u066a" if language == "ar" else "%"
    return {"state": "available", "exact": str(value), "unit": unit,
            "display": display, "display_text": text}


def release_projection(result, released, statistics, *, language="en"):
    released, statistics = set(released), set(statistics)
    if not released:
        return {"state": "withheld"}
    withheld = {"state": "withheld"}
    denominators = {
        key: {"state": "available", "n": result[key]} if key in released
        else dict(withheld)
        for key in COUNT_KEYS}
    metrics = {}
    for key, (unit, numerator, denominator) in CATALOGUE.items():
        needed = {cell for cell in (numerator, denominator) if cell}
        statistic = _STATISTICS.get(key)
        if not needed <= released or (statistic and statistic not in statistics):
            metrics[key] = dict(withheld)
        elif result.get(key) is not None:
            # A metric that does not apply to this measurement has no slot.
            metrics[key] = _exact(result[key], unit, language)
    if result.get("missing_or_insufficient") is not None:
        metrics["missing_or_insufficient"] = (
            _exact(result["E"] - result["V"], "count", language)
            if {"E", "V"} <= released else dict(withheld))
        if "exact" in metrics["missing_or_insufficient"]:
            count = str(result["E"] - result["V"])
            metrics["missing_or_insufficient"].update(
                display=count, display_text=count.translate(_ARABIC_DIGITS)
                if language == "ar" else count)
    return {"state": "available", "denominators": denominators,
            "metrics": metrics}
