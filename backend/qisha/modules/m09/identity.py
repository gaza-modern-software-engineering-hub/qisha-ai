"""Resolve cross-account conflicts for an independent review."""

from qisha.modules.m02.ports import postgres_staff_party, postgres_staff_person

from .review import ReviewDenied


def review_party_accounts(sql, scope, *, drafter_id, requester_id):
    """Return the drafter, the requester and the cohort trainers of the evidence period.

    The caller has locked the run. Its evidence period is the cohort period
    that M11 publishes with the result, in UTC. A revocation ends a duty when it
    is recorded and does not undo teaching before that moment. Trainers who are
    assigned now remain parties as well (SOD-05).
    """
    cohort = (scope.tenant_id, scope.program_id, scope.cohort_id)
    period = sql.execute("""
        SELECT tstzrange(lower(period)::timestamp AT TIME ZONE 'UTC', upper(period)::timestamp AT TIME ZONE 'UTC')
        FROM core.cohort
        WHERE (tenant_id, program_id, id) = (%s, %s, %s)
          AND isfinite(lower(period)) AND isfinite(upper(period))
        FOR SHARE
        """, cohort).fetchone()
    if period is None:
        raise ReviewDenied("review_authority_unavailable")
    trainers = sql.execute("""
        SELECT DISTINCT user_id::text FROM core.staff_assignment
        WHERE (tenant_id, program_id, cohort_id, duty) = (%s, %s, %s, 'trainer')
          AND ((validity && %s
                AND (revoked_at IS NULL OR revoked_at > greatest(lower(validity), lower(%s))))
               OR (validity @> clock_timestamp() AND revoked_at IS NULL))
        """, (*cohort, *period, *period)).fetchall()
    return (drafter_id, requester_id, *(account for account, in trainers))


def independent_reviewer_binding(sql, *, tenant_id, reviewer_id, party_ids):
    """Resolve people under M01's fence and reject any historical overlap.

    Only the acting reviewer needs a current binding. A departed party keeps
    the person that was verified for it, and an unknown party is refused.
    """
    try:
        reviewer = postgres_staff_person(sql, tenant_id=tenant_id, account_id=reviewer_id)
        parties = tuple(postgres_staff_party(sql, tenant_id=tenant_id, account_id=party_id)
                        for party_id in party_ids)
    except ValueError:
        raise ReviewDenied("review_authority_unavailable") from None
    if any(not reviewer.historical_person_ids.isdisjoint(party.historical_person_ids) for party in parties):
        raise ReviewDenied("review_forbidden", reason="separation_of_duties")
    return reviewer, parties
