# S2-BL-008 quality report
Independent review, COI, escalation and re-review (M09/M02/M12,
API-C-02/C-05..C-09): reviewer assignment refuses parties (rule
drafter, generation requester, cohort trainer) by person identity
across roles; no eligible reviewer yields pending_reviewer plus a
recorded escalation and no timeout transition exists. Decisions
accept/modify/reject require the assigned reviewer, mandatory
reason, step-up and the exact draft_sha256 reviewed; audit stores
only a reason reference hash, never free text. Escalations are
idempotent, listable by Expert/OrgAdmin, and assignable only to a
non-party alternate. Material evidence correction marks
needs_re_review while preserving the prior human decision. No AI
approval and no self-approval through multiple roles. Per W04-03
P10 every mutation commits atomically with its M12 event; audit
failure rolls back with 503. PostgreSQL mirrors COI with row
CHECKs on decision.review and forced RLS; decision transitions require a
matching human review row in the database trigger; direct
app-role approval without one is refused. Actual expert grants
remain pending per OD-17; the binder supplies eligible reviewers.
