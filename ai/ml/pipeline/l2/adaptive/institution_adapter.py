"""QALE institutional data adapter and versioned feature-compatibility registry (QALE-003 / QALE-004), SYNTHETIC SCOPE (v1.10). Standard library only.

Institutions export differently named fields with their own units. A source field is mapped to a canonical feature ONLY when its declared definition is
exactly the canonical definition and its unit converts by an explicitly registered exact factor. Anything else is recorded as UNMAPPED with a reason and the
canonical feature stays UNKNOWN (None) for that institution: equivalence is never invented. A field that is not available at prediction time (a leakage
risk) makes the whole mapping refused. Source fields that are not mapped are dropped (data minimisation) and never stored."""
import hashlib
import json

REGISTRY_VERSION = 1
CANONICAL = {
    "F-T01-ACT-DAYS": {"definition": "ACTIVE_DAYS_BEFORE_PREDICTION", "unit": "days", "registry_version": 1},
    "F-T01-SUBMITTED": {"definition": "ASSESSMENTS_SUBMITTED_BEFORE_PREDICTION", "unit": "count", "registry_version": 1},
}
UNIT_FACTORS = {("days", "days"): 1, ("count", "count"): 1, ("weeks", "days"): 7}  # exact conversions only
MAP_KEYS = {"schema_id", "schema_version", "id_field", "period_field", "features_as_of_field", "label_field", "label_observed_field", "label_mature_field", "label_source", "fields"}
FIELD_KEYS = {"canonical", "definition", "unit", "available_at_prediction"}
# v1.12 A-01: a source field whose NAME says it is a label, a final result, a maturity flag, an outcome or a post-prediction value can never feed a feature
LEAK_TOKENS = ("label", "target", "outcome", "result", "final", "grade", "score", "withdraw", "dropout", "drop", "pass", "fail", "mature", "maturity", "confirmed", "known",
               "future", "after", "post", "next", "end", "completion", "completed", "left", "churn", "retained", "retention", "attrition", "observed")


class MappingRefused(ValueError):
    pass


def _sha(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def _name(x):
    return isinstance(x, str) and 0 < len(x) <= 64 and x.replace("_", "").replace("-", "").isalnum()


def _tokens(name):
    import re
    return [t for t in re.split(r"[_\-]+|(?<=[a-z])(?=[A-Z])", str(name)) if t]


def leak_reason(name):
    """Reason code if a source field name suggests label / outcome / future information, else None."""
    low = [t.lower() for t in _tokens(name)]
    for t in LEAK_TOKENS:
        if t in low:
            return t
    for w in low:  # inflected forms (withdrawn, withdrawal, dropped, passed, failed ...) share a stem with a listed token
        for t in ("withdraw", "dropout", "drop", "graduat", "complet", "outcome", "result"):
            if w.startswith(t):
                return t
    return None


def validate_mapping(m):
    """Returns {"mapped": {source_field: {"canonical", "factor"}}, "unmapped": [...], "mapping_sha256", "registry_version"} or raises MappingRefused."""
    if not isinstance(m, dict) or set(m) != MAP_KEYS:
        raise MappingRefused("mapping_fields")
    if not _name(m["schema_id"]) or not isinstance(m["schema_version"], int) or isinstance(m["schema_version"], bool) or m["schema_version"] < 1:
        raise MappingRefused("schema_identity")
    for k in ("id_field", "period_field", "features_as_of_field", "label_field", "label_observed_field", "label_mature_field"):
        if not _name(m[k]):
            raise MappingRefused("field_name_invalid:" + k)
    if m["label_source"] != "observed_outcome":
        raise MappingRefused("label_source_must_be_observed_outcome")  # a model prediction can never be declared a label
    if not isinstance(m["fields"], dict) or not m["fields"]:
        raise MappingRefused("fields_empty")
    roles = [m[k] for k in ("id_field", "period_field", "features_as_of_field", "label_field", "label_observed_field", "label_mature_field")]
    if len(set(roles)) != len(roles):
        raise MappingRefused("structural_fields_must_be_distinct")
    mapped, unmapped, targets = {}, [], set()
    for src in sorted(m["fields"]):
        f = m["fields"][src]
        if not _name(src) or not isinstance(f, dict) or set(f) != FIELD_KEYS:
            raise MappingRefused("field_malformed:" + str(src))
        if src in roles:
            raise MappingRefused("feature_field_is_a_structural_or_label_field:" + src)  # the label/outcome/maturity/timestamp columns can never be features
        why = leak_reason(src)
        if why is not None:
            raise MappingRefused("feature_field_suggests_outcome_or_future_information:%s:%s" % (src, why))
        if f["canonical"] not in CANONICAL:
            raise MappingRefused("unknown_canonical_feature:" + str(f["canonical"]))
        if f["available_at_prediction"] is not True:
            raise MappingRefused("field_not_available_at_prediction:" + src)  # leakage guard
        c = CANONICAL[f["canonical"]]
        if f["definition"] != c["definition"]:
            unmapped.append({"source_field": src, "canonical": f["canonical"], "reason": "incompatible_definition"})
            continue
        factor = UNIT_FACTORS.get((f["unit"], c["unit"]))
        if factor is None:
            unmapped.append({"source_field": src, "canonical": f["canonical"], "reason": "incompatible_unit"})
            continue
        if f["canonical"] in targets:
            raise MappingRefused("canonical_feature_mapped_twice:" + f["canonical"])
        targets.add(f["canonical"])
        mapped[src] = {"canonical": f["canonical"], "factor": factor}
    return {"mapped": mapped, "unmapped": unmapped, "mapping_sha256": _sha(m), "registry_version": REGISTRY_VERSION}


def pseudonym(tenant_id, salt, ident):
    """Pseudonymous, tenant-scoped learner key: HMAC-style SHA-256 over (salt, tenant, id); the institution's own id never leaves the adapter."""
    return hashlib.sha256(("learner|%s|%s|%s" % (salt, tenant_id, ident)).encode("utf-8")).hexdigest()[:24]


def map_rows(tenant_id, mapping, rows, salt=None):
    """Source rows -> canonical QALE records. Returns (records, rejected_counts). Values are converted only by an exact registered factor;
    unmapped canonical features are None (unknown), never zero. Row validation beyond shape is done by the platform at ingestion."""
    v = validate_mapping(mapping)
    src = {"schema_id": mapping["schema_id"], "schema_version": mapping["schema_version"], "mapping_sha256": v["mapping_sha256"]}
    by_canon = {x["canonical"]: (s, x["factor"]) for s, x in v["mapped"].items()}
    records, rejected = [], {}
    for row in rows:
        ok = isinstance(row, dict)
        ident = row.get(mapping["id_field"]) if ok else None
        period = row.get(mapping["period_field"]) if ok else None
        asof = row.get(mapping["features_as_of_field"]) if ok else None
        if not ok or ident is None or isinstance(ident, bool) or not isinstance(ident, (str, int)) or not isinstance(period, int) or isinstance(period, bool):
            rejected["source_row_invalid"] = rejected.get("source_row_invalid", 0) + 1
            continue
        feats = {}
        for c in CANONICAL:
            if c in by_canon:
                s, factor = by_canon[c]
                x = row.get(s)
                feats[c] = x * factor if isinstance(x, int) and not isinstance(x, bool) else x
            else:
                feats[c] = None
        label = row.get(mapping["label_field"])
        key = ident if salt is None else pseudonym(tenant_id, salt, ident)
        records.append({"tenant_id": tenant_id, "record_id": "%s-%s-%s-%s" % (tenant_id, mapping["schema_id"], key, period), "learner_key": "%s-%s" % (tenant_id, key),
                        "period": period, "features_as_of": asof, "label_observed_tick": row.get(mapping["label_observed_field"]), "features": feats, "label": label,
                        "label_source": None if label is None else mapping["label_source"], "label_mature": row.get(mapping["label_mature_field"]) if label is not None else None,
                        "source": dict(src)})
    return records, rejected
