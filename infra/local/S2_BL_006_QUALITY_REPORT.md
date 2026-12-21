# S2-BL-006 recommendation foundation

This change integrates Card 26 on current main. Migration 018 follows the accepted sequence through PR37.

## Reference behavior

The standalone synthetic reference validates closed metric conditions and checks restricted wording at drafting, approval, and generation. Approval requires an independent actor and the step-up condition in the authorization callback. Generation checks the loaded run's tenant, program, cohort, current status, L2 classification, and M06 manifest identity. It uses the latest approved version for each rule code, verifies its snapshot hash, and records descriptive evidence or a coded abstention. Scoped reads and replay checks use the same lock as mutation and receipt publication. An audit failure in the reference removes the draft and receipt.

API-C-04 is closed while R16 grants scoped read. The synthetic reference reports `no_feedback_evidence`. PR37's withheld response supplies no affirmative M11 evidence. OD-20 institutional content remains deferred and AC-247 keeps NLP off.

## Activation and acceptance

- API-C-04 needs an explicit Product Owner decision about scoped MEOfficer creation within the recommendation's exact program and cohort, subject to current scope, M11 projection proof, If-Match, and P10.
- Production routing requires canonical M01/M02 scope, step-up and conflict-of-interest binding, disclosure-cleared M06 provenance, history-aware M11 proof, and durable recommendation mutation and replay in the same transaction as canonical M12 audit. Migration 018 reserves the schema and withholds application-role access until that binding exists.
- The standalone transport uses reference envelopes. Seal-compatible request and response shapes, including the generation JobRef, remain activation work. Reviewer assignment filtering depends on BL-008.
- Card 26's AC-013/014/015/018 and applicable S2 checkpoints remain subject to their official acceptance gates, including independent human review by two qualified reviewers, one the module owner.
