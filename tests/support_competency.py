"""Synthetic competency rubric fixtures for engineering verification only.

Neither fixture is an institutional standard, a seed or a default.
"""

from copy import deepcopy
from uuid import UUID, uuid4


def _labelled(code, **fields):
    return {"code": code, "label_en": code, "label_ar": "عنصر " + code, **fields}


def _document(skill, instrument, **fields):
    return {
        "schema": "qisha.rubric/1", "provenance": "synthetic",
        "title_en": "Synthetic rubric", "title_ar": "معيار اصطناعي",
        "skill_version_id": skill or str(uuid4()),
        "instrument_version_id": instrument or str(uuid4()),
        **fields,
    }


def fixture_a(skill=None, instrument=None):
    """Weighted programming competency."""
    return _document(
        skill, instrument,
        scales=[{"code": "n04", "type": "numeric", "min": "0", "max": "4", "step": "1"}],
        indicators=[
            _labelled("correctness", scale="n04", mandatory=True, evidence_required=True,
                      weight="40", **{"pass": {"at_least": "3"}}),
            _labelled("problem_solving", scale="n04", mandatory=False, evidence_required=True, weight="35"),
            _labelled("quality", scale="n04", mandatory=False, evidence_required=True, weight="25"),
        ],
        aggregate={"method": "weighted", "indicators": ["correctness", "problem_solving", "quality"],
                   "threshold_percent": "80"},
        assessors={"required": 2, "exclude_cohort_trainer": True},
        agreement={"method": "per_scale", "numeric": "1"},
        resolution={"method": "additional_assessor"},
    )


SAFETY_MANDATORY = ("protective_equipment", "hazard_identification", "emergency_procedure")


def fixture_b(skill=None, instrument=None):
    """Mandatory occupational safety competency."""
    levels = [_labelled(name) | {"code": code} for code, name in
              enumerate(("not_demonstrated", "partially_demonstrated", "demonstrated"))]
    return _document(
        skill, instrument,
        scales=[{"code": "shown", "type": "categorical", "levels": levels}],
        indicators=[
            _labelled(code, scale="shown", mandatory=True, evidence_required=True,
                      **{"pass": {"one_of": ["2"]}})
            for code in SAFETY_MANDATORY
        ] + [_labelled("workplace_organization", scale="shown", mandatory=False, evidence_required=False)],
        aggregate={"method": "none"},
        assessors={"required": 2, "exclude_cohort_trainer": True},
        agreement={"method": "per_scale", "categorical": "exact"},
        resolution={"method": "additional_assessor"},
    )


def fixture_c(skill=None, instrument=None):
    """Independently configured binary checklist, three assessors."""
    levels = [_labelled("no") | {"code": 0}, _labelled("yes") | {"code": 1}]
    return _document(
        skill, instrument,
        scales=[{"code": "yn", "type": "binary", "levels": levels}],
        indicators=[_labelled(code, scale="yn", mandatory=True, evidence_required=True,
                              **{"pass": {"one_of": ["1"]}}) for code in ("isolated", "verified")],
        aggregate={"method": "none"},
        assessors={"required": 3, "exclude_cohort_trainer": True},
        agreement={"method": "per_scale", "binary": "exact"},
        resolution={"method": "additional_assessor"},
    )


def fixture_offset(skill=None, instrument=None):
    """Numeric scale that does not start at zero, unweighted."""
    return _document(
        skill, instrument,
        scales=[{"code": "n15", "type": "numeric", "min": "1", "max": "5", "step": "0.5"}],
        indicators=[_labelled(code, scale="n15", mandatory=False, evidence_required=True)
                    for code in ("accuracy", "pace", "care")],
        aggregate={"method": "unweighted", "indicators": ["accuracy", "pace", "care"], "threshold_percent": "62.5"},
        assessors={"required": 1, "exclude_cohort_trainer": True},
        agreement={"method": "single_rating"},
        resolution={"method": "none"},
    )


def changed(document, change):
    result = deepcopy(document)
    change(result)
    return result


def _set(*path, value):
    def change(document):
        for key in path[:-1]:
            document = document[key]
        document[path[-1]] = value
    return change


def _drop(*path):
    def change(document):
        for key in path[:-1]:
            document = document[key]
        del document[path[-1]]
    return change


def _no_criterion(document):
    for indicator in document["indicators"]:
        indicator["mandatory"] = False
        indicator.pop("pass", None)


def _single(document):
    document["assessors"]["required"] = 1
    document["agreement"] = {"method": "single_rating"}
    document["resolution"] = {"method": "none"}


def _three(document):
    document["assessors"]["required"] = 3
    document["resolution"] = {"method": "none"}


def _ordinal(document):
    """Fixture B judged on an ordered scale with a one-step tolerance."""
    document["scales"][0]["type"] = "ordinal"
    for indicator in document["indicators"][:3]:
        indicator["pass"] = {"at_least": "1"}
    document["agreement"] = {"method": "per_scale", "ordinal": 1}


def ordinal_document():
    return changed(fixture_b(), _ordinal)


def valid_documents():
    return {
        "a": fixture_a(),
        "b": fixture_b(),
        "single": changed(fixture_a(), _single),
        "three": changed(fixture_a(), _three),
        "unweighted": changed(fixture_a(), lambda d: (
            d["aggregate"].update(method="unweighted"), [i.pop("weight") for i in d["indicators"]])),
        "ordinal": ordinal_document(),
        "institutional": changed(fixture_b(), _set("provenance", value="institutional")),
    }


def _sole_trainer(document):
    document.update(assessors={"required": 1, "exclude_cohort_trainer": False},
                    agreement={"method": "single_rating"}, resolution={"method": "none"})


def invalid_documents():
    a, b = fixture_a(), fixture_b()
    cases = {
        "unknown key": (a, _set("expression", value="1+1")),
        "missing key": (a, _drop("resolution")),
        "schema": (a, _set("schema", value="qisha.rubric/2")),
        "provenance": (a, _set("provenance", value="approved")),
        "no effective criterion": (b, _no_criterion),
        "cohort trainer as sole assessor": (a, _sole_trainer),
        "zero threshold": (a, _set("aggregate", "threshold_percent", value="0")),
        "threshold above 100": (a, _set("aggregate", "threshold_percent", value="100.5")),
        "threshold number": (a, _set("aggregate", "threshold_percent", value=80)),
        "pass accepts the minimum": (a, _set("indicators", 0, "pass", value={"at_least": "0"})),
        "pass outside scale": (a, _set("indicators", 0, "pass", value={"at_least": "5"})),
        "pass accepts every level": (b, _set("indicators", 0, "pass", value={"one_of": ["0", "1", "2"]})),
        "pass on optional": (b, _set("indicators", 3, "pass", value={"one_of": ["2"]})),
        "mandatory without pass": (b, _drop("indicators", 0, "pass")),
        "mandatory without evidence": (b, _set("indicators", 0, "evidence_required", value=False)),
        "categorical at_least": (b, _set("indicators", 0, "pass", value={"at_least": "2"})),
        "categorical weight": (b, _set("indicators", 0, "weight", value="100")),
        "categorical aggregate": (b, _set("aggregate", value={
            "method": "unweighted", "indicators": ["protective_equipment"], "threshold_percent": "50"})),
        "categorical tolerance": (b, _set("agreement", "categorical", value="1")),
        "numeric one_of": (a, _set("indicators", 0, "pass", value={"one_of": ["3", "4"]})),
        "numeric exact rule": (a, _set("agreement", value={"method": "per_scale", "numeric": "exact"})),
        "agreement for unused type": (a, _set("agreement", "categorical", value="exact")),
        "agreement missing type": (a, _set("agreement", value={"method": "per_scale"})),
        "vacuous tolerance": (a, _set("agreement", "numeric", value="4")),
        "weights below 100": (a, _set("indicators", 0, "weight", value="39")),
        "weight missing": (a, _drop("indicators", 0, "weight")),
        "weight without weighting": (a, _set("aggregate", "method", value="unweighted")),
        "aggregate member without evidence": (a, _set("indicators", 1, "evidence_required", value=False)),
        "duplicate indicator": (a, _set("indicators", 1, "code", value="correctness")),
        "unknown scale": (a, _set("indicators", 1, "scale", value="other")),
        "uneven step": (a, _set("scales", 0, "step", value="3")),
        "expression as number": (a, _set("scales", 0, "max", value="2*2")),
        "exponent number": (a, _set("scales", 0, "max", value="4e0")),
        "one level": (b, _set("scales", 0, "levels", value=b["scales"][0]["levels"][:1])),
        "no assessors": (a, _set("assessors", "required", value=0)),
        "six assessors": (a, _set("assessors", "required", value=6)),
        "boolean count": (a, _set("assessors", "required", value=True)),
        "resolution for one": (changed(a, _single), _set("resolution", "method", value="additional_assessor")),
        "tolerance for one": (changed(a, _single), _set("agreement", value={"method": "per_scale", "numeric": "1"})),
        "no plan for one": (changed(a, _single), _drop("agreement")),
    }
    o = ordinal_document()
    cases.update({
        "ordinal tolerance spans the scale": (o, _set("agreement", "ordinal", value=2)),
        "ordinal tolerance as text": (o, _set("agreement", "ordinal", value="1")),
        "ordinal pass at lowest level": (o, _set("indicators", 0, "pass", value={"at_least": "0"})),
        "binary with three levels": (b, _set("scales", 0, "type", value="binary")),
        "level codes out of order": (o, _set("scales", 0, "levels", value=list(reversed(o["scales"][0]["levels"])))),
    })
    return {name: changed(document, change) for name, (document, change) in cases.items()}


def rating(assessor, values, *, additional=False):
    return {"assessor": assessor, "additional": additional, "values": dict(values)}


def code_ratings(*triples, third=None):
    """Fixture A ratings as (correctness, problem solving, quality)."""
    names = ("correctness", "problem_solving", "quality")
    rows = [rating(f"a{index}", zip(names, map(str, values))) for index, values in enumerate(triples, 1)]
    if third is not None:
        rows.append(rating("a9", zip(names, map(str, third)), additional=True))
    return rows


def safety_ratings(*overrides, third=None):
    """Fixture B ratings; each override replaces values of one assessor (None removes)."""
    def values(override):
        row = {code: "2" for code in SAFETY_MANDATORY} | {"workplace_organization": "2"} | override
        return {code: value for code, value in row.items() if value is not None}

    rows = [rating(f"a{index}", values(override)) for index, override in enumerate(overrides, 1)]
    if third is not None:
        rows.append(rating("a9", values(third), additional=True))
    return rows


class StaffRegistry:
    """Binds accounts to people through the governed two-person command of the identity registry."""

    def __init__(self, connect, tenant):
        self.connect, self.tenant, self.seeded = connect, tenant, None

    def _registry(self):
        if self.seeded is None:
            import test_s2_bl_006_postgres as baseline
            import test_s2_bl_010_staff_identity_postgres as identity

            owner = baseline.Bl006PostgresTests()
            owner.tenant, owner.owner_proofs = UUID(str(self.tenant)), {}
            owner.add_proof(owner.tenant, "postgres")
            registry = identity.StaffIdentityPostgresTests()
            registry.seed_registry(owner)
            self.seeded = owner, registry
        return self.seeded

    def bind(self, account, person=None, operation=None):
        known, person = person is not None, str(person or uuid4())
        owner, registry = self._registry()
        with self.connect() as sql:
            owner.bind(sql)
            prior = sql.execute("""SELECT id FROM int001_private.identity_staff_binding_event
                WHERE account_id = %s ORDER BY revision DESC LIMIT 1""", (account,)).fetchone()
            registry.change(sql, UUID(str(account)), UUID(person), operation or ("bind" if known else "provision"),
                            prior[0] if prior else None)
        return person
