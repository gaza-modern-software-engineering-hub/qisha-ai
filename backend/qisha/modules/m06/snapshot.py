"""Bind the S1 calculation to one committed T-08 destination.

The caller supplies an authorized transaction and trusted M03/M04 snapshots.
The committed destination is the fence for the roster and definition versions.
"""
from datetime import datetime
from hashlib import sha256
from json import dumps, loads

from qisha.modules.m03.contracts import count_eligible_memberships, roster_scope_key

from .engine import compute


def compute_committed(db, batch, *, scope, roster, definitions, applicability=None):
    """Calculate a single authorized scope.

    The caller verifies independent approval and provides canonical definition
    content, version references and the first_valid policy approval timestamp. Applicability,
    when supplied, is a resolved rule/assertion set for this scope and target.
    """
    key = roster_scope_key(scope)
    if (key is None or roster.get("status") != "frozen"
            or roster_scope_key(roster.get("scope")) != key
            or tuple(definitions["scope"]) != key[:4]):
        raise PermissionError("snapshot_scope_mismatch")
    memberships = roster["memberships"]
    count_eligible_memberships(memberships)
    eligible = {}
    pseudos = {}
    for member in memberships:
        pseudo, subject = member["trainee_pseudo_id"], member["trainee_in_program_id"]
        if (not isinstance(pseudo, str) or not pseudo
                or pseudos.setdefault(subject, pseudo) != pseudo
                or eligible.setdefault(pseudo, (subject, member["eligible"]))
                != (subject, member["eligible"])):
            raise ValueError("inconsistent_roster_membership")
    eligible = {pseudo: subject for pseudo, (subject, allowed) in eligible.items() if allowed}

    rows = db.execute("""
        SELECT b.destination, b.destination_digest,
               b.validation->'snapshot'->>'destination_digest', sr.cells
        FROM "import".import_batch b
        LEFT JOIN measurement.observation o
          ON (o.tenant_id,o.batch_id)=(b.tenant_id,b.id)
         AND o.status='accepted'
         AND b.validation->'result'->'fates'->>(o.row_locator-1)='accepted'
        LEFT JOIN "import".source_record sr
          ON (sr.tenant_id,sr.batch_id,sr.row_locator)
           = (o.tenant_id,o.batch_id,o.row_locator)
        WHERE b.tenant_id=%s AND b.program_id=%s AND b.cohort_id=%s
          AND b.id=%s AND b.state='committed'
        ORDER BY o.row_locator
        """, (*key[:3], batch)).fetchall()
    if not rows or not rows[0][0]:
        raise PermissionError("committed_snapshot_unavailable")
    destination, digest, validated, _ = rows[0]
    encoded = dumps(destination, sort_keys=True, separators=(",", ":"), allow_nan=False)
    versions = definitions["versions"]
    validation = destination["validation"]
    instrument = tuple(definitions["instrument"])
    contents = definitions["content"]
    if set(contents) != set(versions) or any(
            sha256(content.encode()).hexdigest() != versions[kind]["sha256"]
            for kind, content in contents.items()):
        raise PermissionError("approved_definition_mismatch")
    instrument_spec = loads(contents["instruments"], parse_float=str)
    target_spec = loads(contents["targets"], parse_float=str)
    policy_spec = loads(contents["attempt-policies"])
    map_spec = loads(contents["skill-maps"])
    bounds = (instrument_spec["scale_l"], instrument_spec["scale_u"])
    if (any(target_spec[field] != versions[kind]["id"] for field, kind in (
            ("skill_version_id", "skills"), ("map_version_id", "skill-maps"),
            ("instrument_version_id", "instruments")))
            or any(map_spec[field] != target_spec[field]
                   for field in ("skill_version_id", "instrument_version_id"))
            or not target_spec["valid_from"] <= destination["as_of"] < target_spec["valid_until"]
            or policy_spec["instrument_version_id"] != versions["instruments"]["id"]
            or policy_spec["selection_rule"] != "first_valid"):
        raise PermissionError("incompatible_measurement_definitions")
    if (digest != validated or digest != sha256(encoded.encode()).hexdigest()
            or destination["scope"] != scope or destination["versions"] != versions
            or destination["target"] != versions["targets"]["id"]
            or destination["policy"] != versions["attempt-policies"]["id"]
            or tuple(validation["instrument"]) != instrument
            or tuple(map(str, validation["bounds"])) != tuple(map(str, bounds))
            or validation["eligible"] != eligible):
        raise PermissionError("committed_snapshot_mismatch")
    if instrument_spec["measurement_type"] not in ("knowledge", "observed_performance"):
        raise ValueError("UNSUPPORTED_MEASUREMENT_TYPE")

    # Scope and version mismatches cannot prove target applicability.
    rules = applicability if (applicability
                              and applicability.get("scope") == scope
                              and applicability.get("target") == versions["targets"]) else {}
    observations = []
    for _, _, _, cells in rows:
        if not cells or cells.get("trainee_pseudo_id") not in eligible:
            continue
        if ((cells.get("instrument_code"), cells.get("instrument_version")) != instrument
                or cells.get("grain", "total") != "total" or cells.get("item_code")
                or cells.get("assessor_ref") or cells.get("result_status") != "submitted"):
            continue
        occasion = cells.get("occasion")
        occurrence = validation["occurrences"].get(occasion)
        if not occurrence or cells.get("assessment_occurrence_id", occurrence) != occurrence:
            continue
        score = cells.get("raw_score")
        observations.append({
            "member": eligible[cells["trainee_pseudo_id"]], "occasion": occasion,
            "score": None if score == "" else score,
            "separator": validation.get("separator", "."),
            "assessed_at": datetime.fromisoformat(cells["assessment_timestamp"]),
            "attempt_seq": int(cells["attempt_seq"]),
            "status": "accepted",
        })
    compatibility = (*key[:2], tuple(sorted((kind, ref["id"], ref["sha256"])
                                            for kind, ref in versions.items())))
    return compute(
        eligible=eligible.values(), observations=observations,
        bounds=bounds, target=target_spec["value"], compatibility=compatibility,
        applicability=rules.get("members"),
        universal_applicability=rules.get("universal") is True,
        policy_approved_at=definitions["policy_approved_at"],
    )
