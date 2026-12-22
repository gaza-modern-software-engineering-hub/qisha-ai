"""Resolve cross-account conflicts for an independent review."""

from qisha.modules.m02.ports import postgres_staff_person

from .review import ReviewDenied


def independent_reviewer_binding(sql, *, tenant_id, reviewer_id, party_ids):
    """Resolve current people under M01's fence and reject any historical overlap."""
    try:
        reviewer = postgres_staff_person(sql, tenant_id=tenant_id, account_id=reviewer_id)
        parties = tuple(postgres_staff_person(sql, tenant_id=tenant_id, account_id=party_id)
                        for party_id in party_ids)
    except ValueError:
        raise ReviewDenied("review_authority_unavailable") from None
    if any(not reviewer.historical_person_ids.isdisjoint(party.historical_person_ids) for party in parties):
        raise ReviewDenied("review_forbidden")
    return reviewer, parties
