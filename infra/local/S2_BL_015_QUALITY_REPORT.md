# S2-BL-015 quality report
Manual triage only (NLP OFF): redacted feedback readable only by
assigned M&E (R14, redaction_status=redacted enforced); Trainer and
other aggregate roles see suppressed theme aggregates only (R15).
Single-theme append-only labels, server-stamped label_source=manual
with classifier and time, theme from an approved taxonomy version or
unclear/no_applicable_theme; model/confidence/suggestion/label_source
inputs refused 422 field_not_permitted with nlp.activation_refused
audit. Idempotency-Key replay/conflict and If-Match version checks;
audit fires before mutation so audit failure rolls back. Aggregates
suppress cells below floor 5 with complementary suppression (a
withheld theme cell or a small unlabelled complement withholds the
respondent denominator) and keep no_response separate from
not_applicable; respondents counts every responded row in scope.
PostgreSQL schema in 014_s2_bl_015_feedback_triage.sql (forced RLS,
append-only label grants, manual-source constraint, validation
triggers for approved taxonomy/theme membership/triagable response
and command-label match, version bump by trigger only). Disposable
PostgreSQL 18.7 execution PASS (tests/test_s2_bl_015_postgres.py,
5/5 as non-owner qisha_app: RLS tenant isolation, redacted reads,
append-only labels, taxonomy/NLP refusal, idempotency conflict
rollback, concurrent version serialization; cluster cleaned). The
first real run caught and fixed a migration defect (schema creation
after SET ROLE lacked database CREATE privilege). Label and
idempotency command commit or roll back in one transaction; audit
atomicity is enforced in the service (audit before mutation). Canonical
M01/M02 composition binding (session + policy permit) is injected;
production binder remains the deployment gate. Documented conflict:
API-F-04 lists ME among aggregate readers while the R15 policy cell
grants MEOfficer CREATE/UPDATE only; policy was not widened.

M11 history-aware proof deferral basis: the plan index places
S2-COMPLETE-BL-005 (authorized completeness projection proof)
before BL-011, and BL-011 is the first consumer of aggregate
evidence; until that proof lands, aggregates here release only
floor-5 cells with complementary suppression and no history-aware
release is claimed.
