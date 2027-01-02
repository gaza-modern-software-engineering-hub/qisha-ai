# S2-BL-015 quality report

## Manual feedback triage

Card 25 covers M07 manual triage and sanitized feedback through API-F-01 through API-F-04. The W04-04 R14 read path is limited to current assigned M&E authority in the response's tenant, program and cohort. The projection contains redacted feedback and the authorized classification fields. R15 aggregate readers receive the M11-cleared aggregate projection.

Each manual classification appends one decision in an approved taxonomy version. The decision is a theme from that version, `unclear` or `no_applicable_theme`. Non-response and inapplicability are separate intake states. The server sets the classifier, timestamp and manual provenance. Corrections append history. API-F-03 requires a current response version via `If-Match` and reauthorizes principal-scoped idempotent replay. W04-03 P10 requires the label, replay receipt and M12 success event to commit together. Audit failure rolls the operation back and returns a sanitized service error.

## Aggregate disclosure and R15 authority

The Product Owner's PR #37 functional decision aligns W04-04 R15 with API-F-04. MEOfficer retains scoped CREATE and UPDATE and receives scoped READ for the aggregate projection through API-F-04. Canonical M01/M02 authorization requires a current session role and an exact tenant, program and cohort-level M&E assignment. The read cell requires P-AGG, suppression and access-decision audit. Existing R14 authority and other R15 roles are preserved. The controlled amendment traces the API and OpenAPI operation `getThemeAggregates` to the R15 policy and existing acceptance criteria.

C-SUP-09 requires affirmative, history-aware M11 proof for any person-derived aggregate release. Missing, invalid or unavailable proof yields the fixed withheld projection. The proof must cover the authorized scope, the projection and its release history. Apply the applicable disclosure floor of at least five and complementary suppression to prevent reconstruction through the respondent denominator, individual themes or intake-status counts. A protected zero is a withheld count. Aggregate output excludes feedback text and participant-level data.

## Production composition and outstanding acceptance

Production routing requires canonical M01/M02 session resolution and current assignment checks, authoritative cohort-to-program scope resolution independent of feedback rows, the restricted PostgreSQL runtime path with forced tenant RLS and transaction fencing, and same-transaction M12 persistence. Aggregate release also requires the canonical M11 history-aware proof provider. Keep production HTTP exposure disabled until the applicable composition and verification are complete.

The PR #35 lineage obligations remain open for Card 23 and TP-027, including operational run authority, immutable observation-level provenance, and correction and roster successor propagation. Preserve the PR #36 aggregate and provenance safeguards. S2-COMPLETE-BL-005 remains due before BL-011 and must demonstrate the approved projection of the completeness counts and separate coverage denominators with applicable M11 proof. It does not authorize deferral of C-SUP-09.

PR #38 can consume an optional, proof-authorized theme aggregate as recommendation evidence. Without cleared evidence, the downstream flow supports `no_feedback_evidence`. Its visible projection excludes feedback-response and label identifiers. Production handoff requires current source scope and proof for the requested taxonomy version and theme.

## NLP release state

NLP is OFF. AC-247 requires HTTP 422 `field_not_permitted` and an `nlp.activation_refused` event for prohibited `label_source`, `confidence`, `model` and `suggestion` inputs from any actor, including OrgAdmin. Manual triage operates independently and retains the approved taxonomy version, provenance and human decision history.

CR-001 A continues manual triage. The conditional CR-001 B direction anticipates a separate, versioned suggestion and human review flow. A future change can link versioned suggestions and model provenance to authorized human decisions while preserving manual history and fallback. A superseding ADR, G-NLP1 through G-NLP4, independent evaluation and a recorded activation decision remain prerequisites.
