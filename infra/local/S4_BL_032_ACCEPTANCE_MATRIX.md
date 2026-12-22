# S4-BL-032 acceptance matrix and owner gate

Evidence review for S1–S3 plus BL-030 blockers. Actual results are
separated from historical reference; no historical item is live
evidence. No pilot, deployment, performance value, or S5 work is
authorized by this card; Ahmed owns the decision gate.

## Card evidence

| Stage | Item | Status |
| --- | --- | --- |
| S1 | BL-022..BL-029 foundations | Windows-verified in chain |
| S2 | BL-015..BL-014, BL-016, BL-031 | Windows-verified |
| S2 | Checkpoints BL-003/004/005/026/028/029 | Windows-verified |
| S3 | BL-018 + BL-019 Group 3 `38081ba` | Windows 12/12 |
| S3 | BL-020 aggregate export remote `147f1c0` (local chain head `d5f8de5`, same content squashed on push) | Windows 22/22 on remote head |
| S4 | BL-030 readiness local L2 | Verified local |
| S4 | BL-030 restore/performance/hosting | BLOCKED institutional |
| S5 | BL-021 descriptive factors | Owner decision required |

Merge state: Ahmed merged through PR #43 on main (`a3d03e4` at
audit); the remaining stacked PRs merge in his order. This branch
is based on the BL-020 chain head and is not claimed directly
mergeable into main; composition and migration renumbering are
resolved during his sequential merge, preserving his changes.

## Open gate items

| Item | Status | Basis |
| --- | --- | --- |
| Production binder | BLOCKED | Session/permit/CSRF, same-transaction audit+persistence, M11 history proof |
| Restore drill | BLOCKED | TP-170 staging, deletion-ledger replay, RPO/RTO TUA |
| Performance targets | BLOCKED | NFR-032/033/034 TUA, no SLA |
| Hosting / pilot | BLOCKED | OD-03/15, GOV-07, PD-09, institutional data |
| Owner decisions | Decision required | I-09/R10, API-F-04/R15, API-C-04/R16, OD-17/20, PD-06 |
| Human review / merge | Decision required | Two qualified reviewers incl. module owner; Ahmed merge |
| Retention durations | BLOCKED | NFR-025/031 durations TUA, no automatic deletion |
| Manual accessibility | NOT RUN | Keyboard/screen-reader/grayscale/zoom (Ahmed) |
| Historical reference | Not live | 19 offline historical AC references |

## NFR-001..036 disposition

Per-NFR disposition after evidence reconciliation: only
NFR-026 verified_local; NFR-021/027 partial_local (gaps below);
card-suite success is not per-NFR proof for the rest. Blocked or not run:
L3 encryption evidence (NFR-020), restore/deletion replay
(NFR-028/029), retention durations (NFR-025/031), performance,
capacity and availability targets (NFR-032/033/034), and manual
accessibility journeys (NFR-009/013/014/015). The full 368-row RTM
and 180-AC source matrix are design records; this file records the
engineering disposition without altering them to mean PASS.

## Owner decision requested

Whether to schedule the shared integration work (profile mounting,
production binder, PostgreSQL repositories, M11 proof provider,
audit-chain unification) with Ahmed, and the timing of BL-021.
Until that decision: no pilot, no deployment, no S5.

## Detailed RTM/AC verification

`verify_rtm()` enforces the official shape exactly: 368 rows
(120 FR + 36 NFR + 180 AC + 32 BL), unique ids, per-AC status with
per-AC evidence for verified and partial (partial also needs a
remaining-gap reason; card-suite success alone refused), and a
reason for blocked/not-run/owner_decision/frontend/institutional.
Remaining blocked AC is AC-231 (L3 gate, previously not_run);
owner_decision is AC-042/141/255 (AC-277 performance targets
reclassified owner_decision to institutional). AC-029 verified evidence:
tests/test_s3_bl_020_export.py aggregate CSV parity and grant
refusals, detailed matrix outside Git. The 19 OFFLINE HISTORICAL
REFERENCE criteria are a subset of the 180 AC (161 APPLICATION
SPECIFIED/NOT RUN + 19 historical), must carry
historical_reference status, and are never counted as current
evidence; a permanent source-shaped regression pins this.

Caveat: verify_rtm checks shape only (source_bound: False);
official id set, trace links, crosswalk, and evidence
authenticity are not verified by the code, and shape_ok is not
source-verified. The external verification run was performed
against the approved private
sources held outside Git (never uploaded): 368 unique ids,
backlog requirement ids match the FR/NFR rows, crosswalk covers
32 tasks and all 180 AC. Evidence reconciliation (2026-12-22) matched every AC to
specific test files/cases in the actual code, then reclassified
against the official AC texts (FR-linked interfaces are not
mandatory per AC unless the AC or contract says so):
42 VERIFIED, 71 TEST_EVIDENCE_MISSING, 16 INTEGRATION_PENDING,
6 IMPLEMENTATION_MISSING (AC-005, AC-036, AC-210, AC-228,
AC-248, AC-274), 45 OUTSIDE_BACKEND_OR_BLOCKED including the
19 historical_reference criteria. Detailed matrix is retained
outside Git.

Batch 1 follow-up (2026-12-22): AC-036 is implemented as a
trainee-visible in-app outcome notification created with the appeal
decision (handler by role only, rejection reason included, no
external channel), moving the interim count to 43 VERIFIED and
5 IMPLEMENTATION_MISSING. Evidence:
tests/test_s4_ac036_notification.py actual HTTP
accept/reject/audit-failure/commit-failure cases, and
tests/test_s4_ac036_postgres.py on disposable PostgreSQL 18.7
as non-owner qisha_app (migration 031 backfill of a pre-existing
decided row, coherence constraints, app-role read) 1/1 PASS,
cluster cleaned up. AC-005 remains BLOCKED on an unresolved
official contract conflict, not implemented by invention: the
available approved material specifies API-R-09 approval with a
required If-Match, but no approved reviewer retrieval of the
current roster-change-request ETag (the prior Batch 2 QG-13
blocker), and the detailed API-R-08/API-R-10 request/rejection
contracts are not in the supplied sources. Implementing it needs
the contract owner to supply those contracts or decide the
reviewer ETag retrieval flow; substituting the roster-version
ETag or inventing a route would break the sealed contract.
Batch 2 verify-first follow-up: AC-210 TR-001 collision returns
only the scoped institution on trainees/records prefix surfaces
(no new search endpoint), proved on disposable PostgreSQL 18.7
as qisha_app through real Store.trainees SQL/RLS with
L2-PSEUDO-TR-001 (roster schema prefix) 1/1 PASS; AC-228
identity-bearing feedback without verified external-redaction
evidence is rejected before the body is read, zero writes,
original absent from response/write ports/policy events; AC-248
machine-tag file and API-F-03 provenance keys rejected, no label
created, no tag-import function added; AC-274 secret-shaped
report projection and export label fail closed at the m11
report/export boundary, no matched value in error/denial audit.
Interim count after Batch 2: 47 VERIFIED, 1 IMPLEMENTATION_MISSING
(AC-005 only). Evidence: tests/test_s4_batch2_verification.py.
NFR-001..036: 2 verified_local (NFR-021, NFR-026), 1
partial_local (NFR-027), 8 blocked_institutional, 25 not_run.

Batch 3 evidence follow-up: 59 of the 71 B criteria are closed
by backend-local evidence tests (tests/test_s4_batch3_*.py),
including AC-002 (cohort period/declared versions and wrong-cohort
measurement refusal; updateCohort interface absence is a separate
contract-review item, not an AC-002 blocker), AC-108/AC-305
(disposable PostgreSQL 18.7 as qisha_app: duplicate reimport
collapses, same file in distinct institution scopes authorized
separately), and AC-244 (Batch 1 notification now in-tree).
10 B criteria remain partial: AC-201/AC-260 (OD-05), AC-011
(internal AUD-01 calculation proved and external withholding
tested independently; display conflict documented, withholding
kept without exception), and frontend/institutional remainders
AC-040/230/232/247/249/256/265. AC-107 closed by preserving the
original uploaded header order (migration 032, permitted header
names only) so diagnostics report actual uploaded column
positions including duplicates, proved on disposable
PostgreSQL 18.7 as qisha_app. AC-246 closed for all nine
section 9.2 backend points (A-14, C-06, C-10, C-11, D-06, I-12,
I-17, PP-03, PP-09): automated/system/self/no-step-up/timeout
bypass attempts cause no transition and no decision event; the
session-to-principal binder remainder is shared integration.
Final classification: 108 VERIFIED,
10 TEST_EVIDENCE_PARTIAL, 16 INTEGRATION_PENDING,
1 IMPLEMENTATION_MISSING (AC-005, contract-blocked),
45 OUTSIDE_BACKEND_OR_BLOCKED including 19 historical_reference.
Detailed updated matrix is retained outside Git.

Evidence: BL-032 focused 7/7 preliminary Python 3.12.3.
