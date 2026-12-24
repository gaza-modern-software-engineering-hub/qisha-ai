"""v1.20: canonical multi-domain data contract. Standard library only.

One record is one fact with its own event time and its own availability time (when the institution could have known it). Nothing is stored as an implicit zero:
a missing observation is represented by `coverage_status`, never by a value. Every record carries its tenant, source version, dataset provenance and data-rights context."""
import hashlib
import json
import math
import re

SCHEMA_VERSION = "qisha-canonical/1"
ID_RE = re.compile(r"\A[A-Za-z0-9_.:-]{1,64}\Z")
DOMAINS = ("UNIVERSITY", "VOCATIONAL", "FACE_TO_FACE", "ONLINE", "HYBRID")
COVERAGE = ("OBSERVED", "UNOBSERVED", "UNAVAILABLE", "INVALID")
RIGHTS = ("SYNTHETIC_ONLY", "PUBLIC_RESEARCH_LICENSE", "INSTITUTION_PERMITTED")
MODALITY = ("PHYSICAL", "ONLINE_SYNC", "ONLINE_ASYNC")
ATTENDANCE = ("PRESENT", "ABSENT", "LATE", "EXCUSED")
ENGAGEMENT_KIND = ("LMS_ACTIVITY", "VIDEO_VIEW", "FORUM_POST", "OTHER_DIGITAL")
ASSESSMENT_KIND = ("ACADEMIC", "PRACTICAL", "COMPETENCY")
DELIVERY = ("ONLINE", "IN_PERSON")
OCCASION = ("PRE", "POST", "OTHER")
OUTCOME_TYPE = ("WITHDRAWAL", "COMPLETION", "PROGRESSION")
MATURITY = ("MATURE", "PENDING")
ENGAGEMENT_COVERAGE = ("OBSERVED", "UNOBSERVED", "UNAVAILABLE")

ENVELOPE = {"tenant_id": "id", "source_id": "id", "source_version": "str", "provenance": "dict", "rights_context": ("enum", RIGHTS), "coverage_status": ("enum", COVERAGE)}
# a field name ending in "?" is optional

ENTITIES = {
    "institution": {"institution_id": "id", "domains": ("list_enum", DOMAINS)},
    "learner": {"learner_id": "id"},
    "program": {"program_id": "id", "institution_id": "id"},
    "course": {"course_id": "id", "program_id?": "id"},
    "cohort": {"cohort_id": "id", "course_id": "id", "start_time?": "time"},
    "enrollment": {"learner_id": "id", "course_id": "id", "cohort_id?": "id", "enrolled_at": "time", "engagement_coverage": ("enum", ENGAGEMENT_COVERAGE), "event_time": "time", "availability_time": "time"},
    "training_session": {"session_id": "id", "course_id": "id", "modality": ("enum", MODALITY), "scheduled_at": "time", "event_time": "time", "availability_time": "time"},
    "attendance_event": {"learner_id": "id", "session_id": "id", "status": ("enum", ATTENDANCE), "event_time": "time", "availability_time": "time"},
    "engagement_event": {"learner_id": "id", "course_id": "id", "kind": ("enum", ENGAGEMENT_KIND), "count": "count", "event_time": "time", "availability_time": "time"},
    "assessment": {"assessment_id": "id", "course_id": "id", "kind": ("enum", ASSESSMENT_KIND), "delivery": ("enum", DELIVERY), "due_at": "time", "max_score?": "pos",
                   "event_time": "time", "availability_time": "time"},
    "assessment_submission": {"learner_id": "id", "assessment_id": "id", "submitted_at": "time", "score?": "num", "passed?": "bool", "event_time": "time", "availability_time": "time"},
    "skill_assessment": {"learner_id": "id", "skill_id": "id", "instrument_id": "id", "instrument_version": "str", "occasion": ("enum", OCCASION), "score": "num", "scale_min": "num",
                         "scale_max?": "num", "assessor_basis": "str", "event_time": "time", "availability_time": "time"},
    "outcome_event": {"learner_id": "id", "course_id": "id", "outcome_type": ("enum", OUTCOME_TYPE), "value": "bool", "outcome_version": "posint", "maturity": ("enum", MATURITY),
                      "event_time": "time", "availability_time": "time"},
    "feature_snapshot": {"snapshot_id": "id", "learner_id": "id", "course_id": "id", "as_of": "time", "profile": "str", "dictionary_version": "str", "features": "dict", "content_sha256": "str"},
}
NATURAL_KEY = {
    "institution": ("institution_id",), "learner": ("learner_id",), "program": ("program_id",), "course": ("course_id",), "cohort": ("cohort_id",),
    "enrollment": ("learner_id", "course_id"), "training_session": ("session_id",), "attendance_event": ("learner_id", "session_id"),
    "engagement_event": ("learner_id", "course_id", "kind", "event_time", "source_id"), "assessment": ("assessment_id",), "assessment_submission": ("learner_id", "assessment_id"),
    "skill_assessment": ("learner_id", "skill_id", "instrument_id", "instrument_version", "occasion"), "outcome_event": ("learner_id", "course_id", "outcome_type", "outcome_version"),
    "feature_snapshot": ("snapshot_id",),
}


class SchemaError(ValueError):
    def __init__(self, entity, errors):
        super().__init__("%s:%s" % (entity, ",".join(errors)))
        self.entity, self.errors = entity, errors


MAX_EVENT_COUNT = 100_000  # activity of ONE event record; unbounded values let a single row decide a sum feature (audit of 2026-12-24)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check(kind, v):
    if kind == "id":
        return isinstance(v, str) and bool(ID_RE.match(v))
    if kind == "str":
        return isinstance(v, str) and 0 < len(v) <= 200
    if kind == "dict":
        return isinstance(v, dict)
    if kind == "bool":
        return isinstance(v, bool)
    if kind == "time":
        return _is_num(v) and v >= 0  # a timestamp is a non-negative number on the institution's own clock; negative or non-finite values are invalid
    if kind == "num":
        return _is_num(v)
    if kind == "nonneg":
        return _is_num(v) and v >= 0
    if kind == "count":
        return _is_num(v) and 0 <= v <= MAX_EVENT_COUNT
    if kind == "pos":
        return _is_num(v) and v > 0
    if kind == "posint":
        return isinstance(v, int) and not isinstance(v, bool) and v >= 1
    if isinstance(kind, tuple) and kind[0] == "enum":
        return v in kind[1]
    if isinstance(kind, tuple) and kind[0] == "list_enum":
        return isinstance(v, list) and bool(v) and all(x in kind[1] for x in v)
    return False


def validate(entity, record):
    """Returns a sorted list of error codes (empty = valid). Unknown fields, missing required fields, wrong types, bad enums and impossible time order are all errors."""
    if entity not in ENTITIES:
        return ["unknown_entity"]
    if not isinstance(record, dict):
        return ["not_a_record"]
    errors = []
    spec = dict(ENVELOPE)
    spec.update(ENTITIES[entity])
    allowed = set()
    for name, kind in spec.items():
        optional = name.endswith("?")
        key = name[:-1] if optional else name
        allowed.add(key)
        if key not in record:
            if not optional:
                errors.append("missing:" + key)
            continue
        if record[key] is None and optional:
            continue
        if not _check(kind, record[key]):
            errors.append("invalid:" + key)
    for k in record:
        if k not in allowed:
            errors.append("unknown_field:" + k)
    et, at = record.get("event_time"), record.get("availability_time")
    if _is_num(et) and _is_num(at) and at < et:
        errors.append("availability_before_event")
    if entity == "assessment_submission" and _is_num(record.get("submitted_at")) and _is_num(et) and record["submitted_at"] != et:
        errors.append("event_time_must_equal_submitted_at")
    if entity == "skill_assessment":
        lo, hi, sc = record.get("scale_min"), record.get("scale_max"), record.get("score")
        if _is_num(lo) and _is_num(hi) and hi <= lo:
            errors.append("invalid_scale")
        if _is_num(sc) and _is_num(lo) and (sc < lo or (_is_num(hi) and sc > hi)):
            errors.append("score_outside_scale")
    if record.get("coverage_status") == "INVALID":
        errors.append("invalid_records_are_quarantined_not_stored")
    return sorted(set(errors))


def require(entity, record):
    errors = validate(entity, record)
    if errors:
        raise SchemaError(entity, errors)
    return record


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def content_sha(record):
    return hashlib.sha256(canonical_json(record).encode("utf-8")).hexdigest()


def ingest_key(entity, record):
    return hashlib.sha256(canonical_json([record["tenant_id"], entity] + [record.get(k) for k in NATURAL_KEY[entity]]).encode("utf-8")).hexdigest()


def _kind_schema(kind):
    if kind == "id":
        return {"type": "string", "pattern": ID_RE.pattern}
    if kind == "str":
        return {"type": "string", "maxLength": 200}
    if kind == "dict":
        return {"type": "object"}
    if kind == "bool":
        return {"type": "boolean"}
    if kind in ("time", "nonneg"):
        return {"type": "number", "minimum": 0}
    if kind == "count":
        return {"type": "number", "minimum": 0, "maximum": MAX_EVENT_COUNT}
    if kind == "pos":
        return {"type": "number", "exclusiveMinimum": 0}
    if kind == "posint":
        return {"type": "integer", "minimum": 1}
    if kind == "num":
        return {"type": "number"}
    if kind[0] == "enum":
        return {"enum": list(kind[1])}
    return {"type": "array", "minItems": 1, "items": {"enum": list(kind[1])}}


def json_schema():
    """A JSON-Schema-like description of every entity for the integration handover, generated from the same table the validator uses."""
    out = {"schema_version": SCHEMA_VERSION, "entities": {}}
    for entity, fields in ENTITIES.items():
        spec = dict(ENVELOPE)
        spec.update(fields)
        props, required = {}, []
        for name, kind in spec.items():
            key = name.rstrip("?")
            props[key] = _kind_schema(kind)
            if not name.endswith("?"):
                required.append(key)
        out["entities"][entity] = {"type": "object", "properties": props, "required": sorted(required), "additionalProperties": False, "natural_key": list(NATURAL_KEY[entity])}
    return out
