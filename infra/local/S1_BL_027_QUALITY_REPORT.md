# S1-BL-027 provenance and reproduction

Card 23 and W04-06 §§5–7 cover pinned measurement inputs, deterministic
reproduction and BR-072 lifecycle transitions. The committed-input adapter
uses the same scope, frozen roster, definition approvals, applicability and
first-valid policy as the exact measurement engine. It pins committed row
references and typed values for replay. Only the eligible roster and
observation collections are canonicalized as unordered.

Reproduction verifies the stored manifest and compares the full exact
result. The internal projection requires a current, matching replay before
applying the existing cell floor. API publication also requires the existing
field-level disclosure proof. Historical results and human decisions are
preserved. A stale run blocks projection pending reconciliation. BR-072
preserves approval when exact metrics match and requires re-review when
they change.

The guarded L2 PostgreSQL profile exercises scoped immutable run records and
transactional stale events. Operational completion still requires an
authorized measurement job and run store, source version/successor linkage,
and a transaction spanning correction, stale propagation, recomputation and
dependent decisions. The correction workflow is tracked under BL-014 and
API-I-17. The frozen roster successor hook is API-R-09. These dependencies
leave AC-117 and the end-to-end lifecycle checks open.

API-M-03, API-M-06 and API-M-07 remain open under Card 23. The run context
requires M11 field-level proof, individual provenance requires scoped
R12 QUALITY/REVIEW grants and versioned lineage, and reproduction requires
R13 authority and an idempotent auditable job. AC-118, AC-261 and AC-262
have partial internal evidence. Card 31 (BL-011) consumes this work for
AC-027 and the AC-028 report loop. AC-263 requires runtime AR/EN display
evidence using the same exact values.

The pull request records executed checks and outstanding human review.
