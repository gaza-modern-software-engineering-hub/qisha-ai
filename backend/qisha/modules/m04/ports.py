"""M04 completion port for binder/engine consumption."""


def resolve_applicability(**kwargs):
    from .completion import resolve_applicability as _fn
    return _fn(**kwargs)


def weighted_skill_score(items, **kwargs):
    from .completion import weighted_skill_score as _fn
    return _fn(items, **kwargs)


def independent_approval(**kwargs):
    from .completion import independent_approval as _fn
    return _fn(**kwargs)


def instrument_claim(instrument):
    from .completion import instrument_claim as _fn
    return _fn(instrument)
