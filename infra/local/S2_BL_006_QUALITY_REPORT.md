# S2-BL-006 quality report
Rule catalog and deterministic drafts (M08, API-D-02/D-06 rules
kind, API-C-01..04): versioned rules, independent approval with
approver != drafter, immutable approved snapshot with
content_sha256, closed metric schema (no demographic fields),
causal/certification/predictive wording refused. Generation from a
current run only; unapproved rules never execute; deterministic
draft id and draft_sha256 for identical inputs; coded abstentions
for insufficient coverage, unavailable or incomplete evidence and
no match. Drafts carry evidence links, denominator, coverage,
instrument and rule versions, period, limitations and claim type.
Feedback evidence links a theme aggregate only under an affirmative
M11 history-aware proof (C-SUP-09), otherwise it is refused and
no_feedback_evidence can be recorded; response/label identifiers
never enter the visible projection. Per W04-03 P10, rule drafting,
approval, generation and evidence linking commit atomically with
their M12 events; audit failure rolls back with 503 and a failed
mutation leaves no success event. Disposable PostgreSQL 18.7
execution PASS (tests/test_s2_bl_006_postgres.py, 2/2 as non-owner
qisha_app: RLS isolation, SoD check, approved-rule immutability,
deterministic draft uniqueness, audit-failure rollback; cluster
cleaned). Canonical M01/M02 composition binding and the M11 proof
provider remain deployment gates; institutional rule content is
deferred per OD-20 and no institutional rules are assumed.
Generation references a server-loaded current run by id only
(caller-supplied metrics are refused); API-C-04 ME C:S vs R16
READ-only is a documented conflict, handled by requiring R16 READ
plus the ME actor without inventing a policy cell.
The production binder's run_loader must supply a disclosure-cleared
run at the same privacy level (FR-046/C-SUP-09); draft evidence
values inherit that clearance. API-C-02 assigned_to filtering
arrives with reviewer assignment in BL-008.
Direct app-role writes remain binder-trust defense-in-depth items
(content_sha256 recomputation and M11 proof presence are enforced
by the service/binder path, not recomputed in SQL).
