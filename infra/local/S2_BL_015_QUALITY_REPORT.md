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
and command-label match, version bump by trigger only); disposable
PostgreSQL execution NOT RUN in this environment (no server
installed), in-memory store mirrors the same rules. Canonical
M01/M02 composition binding (session + policy permit) is injected;
production binder remains the deployment gate. Documented conflict:
API-F-04 lists ME among aggregate readers while the R15 policy cell
grants MEOfficer CREATE/UPDATE only; policy was not widened.
