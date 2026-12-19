# S1-BL-003 Quality Report (S1 thin cut)

Scope delivered: trainee/record status separation and scoped reads only.
Quarantine resolution and escalation writes remain S2 work (after BL-008);
no resolve/escalate endpoint exists in this slice, and AC-109 stays tracked
separately. This slice does not claim full BL-003 closure.

## Implemented
- Five record states stay distinct (`accepted`, `rejected`,
  `quarantined_conflict`, `missing_incomplete`, `corrected`), each with a
  reason code and provenance on `import.record_status_event`.
  `duplicate_collapsed` remains a diagnostic fate, not a sixth state.
- Missing is never zero: a missing pre-measurement with a valid post leaves
  the trainee `incomplete` and preserves the post record; quarantined
  records never enter measurement linkage at commit.
- Validation opens one `import.quarantine_case` per conflicting conceptual
  key (hash only, no values), linked to the involved records; commit keeps
  the case open. Pre-commit revalidation replaces initial events/cases;
  committed history is append-only.
- Scoped reads: API-I-10 quarantine cases of a batch, API-I-11 single case,
  API-P-15 pseudonymous trainees with separated status summary
  (pseudo-ID prefix >= 3, no name search).

## Documented contract check: R11 vs API-I-12
API-I-12 assigns resolution to ME with APPROVE in scope, independent of the
uploader/requester, with step-up. Canonical R11 grants MEOfficer
READ/UPDATE/CREATE/APPROVE and ExpertApprover APPROVE, with person-based
separation of duties and step-up already enforced by policy tests. No
permission was widened in S1; when S2 implements resolution it must bind
I-12 to R11 APPROVE (not CREATE/UPDATE) and keep the competency-impact
escalation to Expert. Recorded for the module owner; not silently changed.

## QG-001
- QG-01 PASS: stacked on S1-BL-025 head; prior corrections preserved.
- QG-02/03 PASS: status events and cases share the worker transaction;
  rollback leaves no partial events (regression test updated to assert
  commit-provenance events specifically).
- QG-04/06 PASS: reads bind the current session/scope per request through
  the existing authority port; denial audit reused.
- QG-05 PASS: M05 owns quarantine/status; M03 roster read only; M06
  boundary unchanged (quarantined rows excluded from ingest).
- QG-07/08 NOT APPLICABLE in S1 (no resolution write); R11 SoD/step-up
  verified at policy level for S2.
- QG-09 PASS: five-state separation, missing-never-zero, conflict-only
  quarantine.
- QG-10 PASS: reads are safe/idempotent; no new write commands.
- QG-11 PASS: worker lease fence triggers cover case/event writes.
- QG-12 PASS: tenant RLS on new tables; hash-only conceptual key; no
  values in diagnostics or case reads.
- QG-13 PASS: I-10/I-11/P-15 shapes follow the contract; prefix rule.
- QG-14 PASS: chained import audit unchanged; denial audit on reads.
- QG-15: see PR evidence (disposable PostgreSQL + full regression,
  preliminary Python 3.12.3; reference 3.14.10 outstanding).

## Documented deferrals
- Pre-commit quarantine cases are ephemeral: revalidation replaces initial
  events/cases (case IDs from before revalidation no longer resolve);
  committed history is append-only.
- The trainees read joins M03 roster tables in SQL (existing SQL-level
  boundary debt, as in BL-025); an M03 port is follow-up work.
- Trainee status reflects the most recent validated/committed batch in
  scope and the latest frozen roster version.

## Remaining gates
S2 resolution/escalation after BL-008 (AC-109), Python 3.14.10 reference
verification, human review (two qualified reviewers, one module owner).
