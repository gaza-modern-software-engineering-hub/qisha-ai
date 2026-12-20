"""S1 synthetic measurement definitions and immutable snapshot references."""
from datetime import date
from decimal import Decimal
from json import loads
from re import fullmatch

from .skill_definition import Rejected, canonical, fingerprint, identifier, token


def require(condition):
    if not condition:
        raise Rejected("validation_failed", [{"pointer": "/content", "code": "invalid_value"}])


def number(value):
    require(type(value) in (int, float))
    result = Decimal(str(value))
    require(result.is_finite() and abs(result) <= 10**12)
    return result


def validate(kind, content):
    require(type(content) is dict)
    keys = content.keys()
    if kind == "instruments":
        require(keys in ({"measurement_type", "items", "scale_l", "scale_u"},
                         {"measurement_type", "items", "raw_unit"}))
        require(content["measurement_type"] in (
            "knowledge", "observed_performance", "self_report", "satisfaction", "unclassified",
        ))
        if "raw_unit" in content:
            require(token(content["raw_unit"], 40))
        else:
            require(number(content["scale_l"]) < number(content["scale_u"]))
    elif kind == "skill-maps":
        require(keys == {"instrument_version_id", "skill_version_id", "items", "coverage_threshold"})
        require(0 <= number(content["coverage_threshold"]) <= 100)
    elif kind == "targets":
        require(keys == {"map_version_id", "skill_version_id", "instrument_version_id",
                         "value", "valid_from", "valid_until"})
        require(0 <= number(content["value"]) <= 100)
        for key in ("valid_from", "valid_until"):
            try:
                require(date.fromisoformat(content[key]).isoformat() == content[key])
            except (TypeError, ValueError):
                require(False)
        require(content["valid_from"] < content["valid_until"])
    elif kind == "attempt-policies":
        require(keys == {"instrument_version_id", "selection_rule"})
        require(content["selection_rule"] == "first_valid")
    else:
        require(False)
    for key in keys:
        if key.endswith("_id"):
            require(identifier(content[key]))
    if "items" in keys:
        items = content["items"]
        require(type(items) is list and 1 <= len(items) <= 500)
        seen = set()
        for item in items:
            require(type(item) is dict and identifier(item.get("item_version_id")))
            item_id = item["item_version_id"]
            require(item_id not in seen)
            seen.add(item_id)
            if kind == "instruments":
                require(item.keys() == {"item_version_id", "def_version"})
                require(token(item["def_version"], 20))
            else:
                require(item.keys() == {"item_version_id", "weight"})
                weight = item["weight"]
                require(type(weight) is str and len(weight) <= 40
                        and fullmatch(r"[0-9]+(?:\.[0-9]+)?", weight))
                require(0 < Decimal(weight) <= 10**12)
    return canonical(content).decode()


def check_links(row, get):
    if row.kind == "skills":
        return
    content = loads(row.content)

    def approved(field, kind):
        source = get(row.tenant_id, content[field])
        require(source and source.status == "approved" and source.kind == kind
                and source.scope == row.scope and fingerprint(source.content) == source.content_sha256)
        return loads(source.content)

    if row.kind == "instruments":
        return
    instrument = approved("instrument_version_id", "instruments")
    if row.kind == "attempt-policies":
        return
    approved("skill_version_id", "skills")
    require(instrument["measurement_type"] in ("knowledge", "observed_performance"))
    require("scale_l" in instrument)
    if row.kind == "skill-maps":
        require({i["item_version_id"] for i in content["items"]}
                <= {i["item_version_id"] for i in instrument["items"]})
    else:
        mapping = approved("map_version_id", "skill-maps")
        require(all(mapping[k] == content[k] for k in ("skill_version_id", "instrument_version_id")))


def overlaps(row, rows):
    if row.kind != "targets":
        return False
    target = loads(row.content)
    for other in rows:
        if other.status != "approved" or other.scope != row.scope or other.id == row.id:
            continue
        previous = loads(other.content)
        if (previous["skill_version_id"] == target["skill_version_id"]
                and previous["valid_from"] < target["valid_until"]
                and target["valid_from"] < previous["valid_until"]):
            return True
    return False


def snapshot(target_id, policy_id, as_of, get):
    """Resolve authorized rows in a single read transaction for S1 import."""
    require(type(as_of) is date)
    target = get(target_id)
    require(target.kind == "targets")
    c = loads(target.content)
    require(date.fromisoformat(c["valid_from"]) <= as_of < date.fromisoformat(c["valid_until"]))
    rows = {
        "targets": target, "attempt-policies": get(policy_id),
        "skills": get(c["skill_version_id"]), "instruments": get(c["instrument_version_id"]),
        "skill-maps": get(c["map_version_id"]),
    }
    require(rows["attempt-policies"].kind == "attempt-policies")
    require(loads(rows["attempt-policies"].content)["instrument_version_id"] == c["instrument_version_id"])
    for kind, row in rows.items():
        require(row.kind == kind and row.tenant_id == target.tenant_id and row.scope == target.scope)
        require(row.status == "approved" and fingerprint(row.content) == row.content_sha256)
        check_links(row, lambda tenant, key: get(key))
    return {kind: {"id": row.id, "sha256": row.content_sha256} for kind, row in rows.items()}
