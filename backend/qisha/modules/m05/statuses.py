"""S1-BL-003 trainee status separation (S1 thin cut, read side).

The five record states stay distinct end to end. A missing measurement is
``missing_incomplete`` and is never converted to zero, and a valid record
for another occasion is preserved. Quarantine resolution and escalation
writes belong to S2 (after BL-008); this module only classifies.
"""

RECORD_STATES = ("accepted", "rejected", "quarantined_conflict",
                 "missing_incomplete", "corrected")


def trainee_view(records):
    """Summarize one trainee's record states without collapsing them.

    ``records`` items carry ``occasion``, ``status`` and ``reason_code``.
    Precedence: quarantined > incomplete > accepted. Rejected and corrected
    records are counted separately and never masquerade as missing.
    """
    counts = {state: 0 for state in RECORD_STATES}
    occasions = {}
    for record in records:
        status = record.get("status")
        if status not in counts:
            raise ValueError("unknown record state")
        counts[status] += 1
        occasion = record.get("occasion")
        if occasion:
            current = occasions.get(occasion)
            rank = {state: i for i, state in enumerate(
                ("rejected", "corrected", "accepted", "missing_incomplete",
                 "quarantined_conflict"))}
            if current is None or rank[status] > rank[current]:
                occasions[occasion] = status
    if counts["quarantined_conflict"]:
        status = "quarantined"
    elif counts["missing_incomplete"]:
        status = "incomplete"
    elif counts["accepted"]:
        status = "accepted"
    elif counts["corrected"]:
        status = "corrected"
    elif counts["rejected"]:
        status = "rejected"
    else:
        status = "no_records"
    return {"status": status, "counts": counts, "occasions": occasions}
