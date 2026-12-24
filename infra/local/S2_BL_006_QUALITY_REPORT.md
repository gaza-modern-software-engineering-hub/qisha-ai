# S2-BL-006 recommendation foundation

This change integrates Card 26 on current main. Migration 018 follows the accepted sequence through PR37.

## Reference behavior

The standalone synthetic reference validates closed metric conditions and checks restricted wording at drafting, approval, and generation. Approval requires an independent actor and the step-up condition in the authorization callback. Generation checks the loaded run's tenant, program, cohort, current status, L2 classification, and M06 manifest identity. It uses the latest approved version for each rule code, verifies its snapshot hash, and records descriptive evidence or a coded abstention. Scoped reads and replay checks use the same lock as mutation and receipt publication. An audit failure in the reference removes the draft and receipt.

The Product Owner decision `PR38-PO-functional-approval` authorizes scoped MEOfficer CREATE through API-C-04 only. The private controlled overlay aligns the R16 matrix, API-C-04, OpenAPI, and AC-018. Formal successor publication remains pending. R16 READ is preserved.

The durable evidence command checks the current M01/M02 actor, CSRF proof, and exact M03 assignment inside its transaction. The command loads the recommendation and approved M07 taxonomy from storage, then requires an affirmative M11 attestation for the exact manual release and current history. PR37's withheld response supplies no proof. A proven link, or an explicit `no_feedback_evidence` marker, is stored separately from the immutable draft. The command requires a numeric If-Match and principal-scoped Idempotency-Key, then commits the link, receipt and M12 event together. OD-20 institutional content remains deferred and AC-247 keeps NLP off.

## Activation and acceptance

- Production routing still requires an approved tenant-bound transaction provider, authoritative history-aware M11 proof and a recommendation read projection using the same evidence version. Full-generation composition still needs canonical session and approval authority, disclosure-cleared M06 provenance, and durable generation/replay with canonical M12. Migration 018 keeps direct application-role access closed.
- The standalone transport uses reference envelopes. Seal-compatible request and response shapes, including the generation JobRef, remain activation work. Reviewer assignment filtering depends on BL-008.
- Card 26's AC-013/014/015/018 and applicable S2 checkpoints remain subject to their official acceptance gates, including independent human review by two qualified reviewers, one the module owner.
