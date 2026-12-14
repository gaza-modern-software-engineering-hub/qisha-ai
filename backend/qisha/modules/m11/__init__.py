"""Disclosure control for aggregate projections."""


def project_aggregate(cells, *, additive_groups=None, prior_releases=None, threshold=5, locale="en"):
    """Project a scoped synthetic L2 model using its complete observable fixture history.

    Slot proofs, approved slice identifiers, and the active threshold come from
    the fixture caller. Pass an empty sequence only for a known first release.
    Omitted or unavailable history holds all proven slots. Returned payloads
    contain only the observable cells and their F05-08 wire fields.
    """
    from .disclosure import project

    return project(cells, additive_groups, prior_releases, threshold, locale)
