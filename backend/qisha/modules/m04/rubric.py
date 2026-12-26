"""Declarative competency rubric and assessment occurrence content (qisha.rubric/1).

Closed schema, decimal strings, enumerated methods: nothing here is evaluated as code.
Migration 053 repeats these rules so that content cannot bypass them.
"""

from datetime import datetime
from decimal import Decimal
from re import fullmatch

from .skill_definition import Rejected, identifier, token

_DECIMAL = r"-?(0|[1-9][0-9]{0,6})([.][0-9]{1,4})?"
_LEVEL_TYPES = ("ordinal", "categorical", "binary")


def require(condition):
    if not condition:
        raise Rejected("validation_failed", [{"pointer": "/content", "code": "invalid_value"}])


def _object(value, required, optional=()):
    require(type(value) is dict and set(required) <= value.keys() <= {*required, *optional})


def _decimal(value):
    require(type(value) is str and fullmatch(_DECIMAL, value))
    result = Decimal(value)
    require(abs(result) <= 10**6)
    return result


def _text(value):
    require(type(value) is str and value.strip() and len(value) <= 200
            and not any(ord(char) < 32 or 127 <= ord(char) < 160 for char in value))


def _coded(rows, limit):
    require(type(rows) is list and 1 <= len(rows) <= limit)
    result = {}
    for row in rows:
        require(type(row) is dict and token(row.get("code"), 60) and row["code"] not in result)
        result[row["code"]] = row
    return result


def permitted(scale, value):
    if type(value) is not str:
        return False
    if scale["type"] != "numeric":
        return any(value == str(level["code"]) for level in scale["levels"])
    if not fullmatch(_DECIMAL, value):
        return False
    number, low = Decimal(value), Decimal(scale["min"])
    return low <= number <= Decimal(scale["max"]) and (number - low) % Decimal(scale["step"]) == 0


def _scale(scale):
    if scale.get("type") == "numeric":
        _object(scale, ("code", "type", "min", "max", "step"))
        low, high, step = (_decimal(scale[key]) for key in ("min", "max", "step"))
        require(low < high and step > 0)
        require((high - low) % step == 0 and (high - low) / step <= 10000)
        return
    _object(scale, ("code", "type", "levels"))
    require(scale["type"] in _LEVEL_TYPES)
    levels = scale["levels"]
    require(type(levels) is list and 2 <= len(levels) <= (2 if scale["type"] == "binary" else 20))
    previous = -1
    for level in levels:
        _object(level, ("code", "label_en", "label_ar"))
        require(type(level["code"]) is int and previous < level["code"] <= 999)
        previous = level["code"]
        _text(level["label_en"])
        _text(level["label_ar"])


def _pass_rule(rule, scale):
    """A pass rule must reject at least one permitted value."""
    kind = scale["type"]
    if type(rule) is dict and set(rule) == {"at_least"}:
        require(kind in ("numeric", "ordinal") and permitted(scale, rule["at_least"]))
        lowest = Decimal(scale["min"]) if kind == "numeric" else scale["levels"][0]["code"]
        require(Decimal(rule["at_least"]) > lowest)
        return
    _object(rule, ("one_of",))
    accepted = rule["one_of"]
    require(kind != "numeric" and type(accepted) is list and 0 < len(accepted) < len(scale["levels"]))
    require(all(permitted(scale, value) for value in accepted) and len(set(accepted)) == len(accepted))


def validate_rubric(content):
    _object(content, ("schema", "provenance", "title_en", "title_ar", "skill_version_id", "instrument_version_id",
                      "scales", "indicators", "aggregate", "assessors", "agreement", "resolution"))
    require(content["schema"] == "qisha.rubric/1" and content["provenance"] in ("synthetic", "institutional"))
    require(identifier(content["skill_version_id"]) and identifier(content["instrument_version_id"]))
    _text(content["title_en"])
    _text(content["title_ar"])
    scales = _coded(content["scales"], 20)
    for scale in scales.values():
        _scale(scale)
    indicators = _coded(content["indicators"], 100)

    aggregate = content["aggregate"]
    require(type(aggregate) is dict)
    method, members = aggregate.get("method"), []
    if method == "none":
        _object(aggregate, ("method",))
    else:
        require(method in ("weighted", "unweighted"))
        _object(aggregate, ("method", "indicators", "threshold_percent"))
        members = aggregate["indicators"]
        require(type(members) is list and 0 < len(members) <= 100 and all(type(code) is str for code in members))
        require(len(set(members)) == len(members) and set(members) <= indicators.keys())
        require(0 < _decimal(aggregate["threshold_percent"]) <= 100)

    used, member_scales, total = set(), set(), Decimal(0)
    for code, item in indicators.items():
        _object(item, ("code", "label_en", "label_ar", "scale", "mandatory", "evidence_required"),
                ("pass", "weight"))
        require(item["scale"] in scales if type(item["scale"]) is str else False)
        require(type(item["mandatory"]) is bool and type(item["evidence_required"]) is bool)
        require(item["mandatory"] == ("pass" in item))
        _text(item["label_en"])
        _text(item["label_ar"])
        scale = scales[item["scale"]]
        used.add(item["scale"])
        if item["mandatory"]:
            require(item["evidence_required"])
            _pass_rule(item["pass"], scale)
        if code in members:
            require(scale["type"] == "numeric" and item["evidence_required"])
            member_scales.add(item["scale"])
        if method == "weighted" and code in members:
            require("weight" in item)
            weight = _decimal(item["weight"])
            require(weight > 0)
            total += weight
        else:
            require("weight" not in item)
    require(used == scales.keys() and len(member_scales) <= 1)
    require(method != "weighted" or total == 100)
    require(method != "none" or any(item["mandatory"] for item in indicators.values()))

    assessors = content["assessors"]
    _object(assessors, ("required", "exclude_cohort_trainer"))
    count = assessors["required"]
    require(type(count) is int and 1 <= count <= 5 and type(assessors["exclude_cohort_trainer"]) is bool)
    require(count > 1 or assessors["exclude_cohort_trainer"])
    agreement = content["agreement"]
    if count == 1:
        require(agreement == {"method": "single_rating"})
    else:
        types = {scales[code]["type"] for code in used}
        _object(agreement, ("method", *types))
        require(agreement["method"] == "per_scale")
        for kind in types:
            rule = agreement[kind]
            of_kind = [scale for scale in scales.values() if scale["type"] == kind]
            if kind == "numeric":
                difference = _decimal(rule)
                require(difference >= 0 and all(
                    difference < Decimal(s["max"]) - Decimal(s["min"]) for s in of_kind))
            elif kind == "ordinal":
                require(type(rule) is int and 0 <= rule and all(rule < len(s["levels"]) - 1 for s in of_kind))
            else:
                require(rule == "exact")
    resolution = content["resolution"]
    require(resolution == {"method": "none"}
            or (count >= 2 and resolution == {"method": "additional_assessor"}))


def validate_occurrence(content):
    _object(content, ("instrument_version_id", "rubric_version_id", "occasion", "opens_at", "closes_at"),
            ("additional_assessor_id",))
    require(all(identifier(value) for key, value in content.items() if key.endswith("_id")))
    require(token(content["occasion"], 60))
    for key in ("opens_at", "closes_at"):
        require(type(content[key]) is str
                and fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", content[key]))
        try:
            datetime.fromisoformat(content[key])
        except ValueError:
            require(False)
    require(content["opens_at"] < content["closes_at"])
