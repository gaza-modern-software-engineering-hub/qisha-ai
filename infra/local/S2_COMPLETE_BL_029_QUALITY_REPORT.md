# S2-COMPLETE-BL-029 audit-read implementation

API-AU-01 and API-AU-02 read persisted audit metadata through current M01
session authority, canonical M02 R24 decisions and current M03 assignments.
R25 retains its existing rights-registry purpose. AU-03 remains separate.

Migration 028 adds an indexed, bounded, tenant-scoped audit projection function.
It grants the application role function execution without broadening underlying
table privileges or RLS. Exact producer-backed joins classify import,
quarantine escalation, review coordination and manual triage events. Events
without authoritative scope or a supported producer contract remain concealed.
The accepted main baseline has no active C-06/C-11/follow-up or Expert decision
producer. Their future events require corresponding authoritative scope joins.

Projection includes only approved minimal event metadata. It excludes values,
free text, participant and actor identifiers, tenant/cohort identifiers, hashes
and protected evidence references. Triage and review resource handles remain
suppressed. M11 aggregate-cell disclosure does not authorize this metadata
channel and no aggregate evidence is fabricated.

Strict date filters require explicit timezones. List reads use deterministic
keyset pagination and signed cursors bound to session, role, current assignments
and filters. SQL applies scope and category predicates before paging.
Unknown and inaccessible detail identifiers receive the same concealed result.
Canonical access decisions are persisted without enabling the proposed
audit.queried event or recursively exposing audit-access records.
Bilingual errors and all responses use no-store.

API-AU-04 is restricted to current institutional OrgAdmin authority. It verifies
the canonical PostgreSQL import-writer hash serialization over one statement
snapshot, streamed with bounded client memory. It includes expected chained
events with absent/malformed links, accepts legitimate sequence gaps, and returns
only the approved status fields. An intact result describes internal linked
import-stream consistency. It does not prove complete audit history or external
anchoring. Empty or unsupported streams return not_run; external anchoring
remains not_configured. Fields excluded by the writer receive no hash guarantee.

Composition exposes create_postgres_audit_profile and create_app(audit_app=...).
The existing trusted limiter hook can be supplied for chronology/detail without
inventing a quota. The profile enforces the established non-owner guarded
Windows PostgreSQL binding and L2 SYNTHETIC configuration. Broader deployment
requires the corresponding approved runtime composition.

Acceptance coverage includes positive persisted reads, current-authority
denials, tenant isolation, exact classification, protected projections,
pagination, canonical denial recording and current-writer chain integrity.
Exact final Windows and CI evidence is recorded against the delivered commit.
Independent agent source review supplements required qualified human reviews.
External anchoring and the two qualified human reviews remain separate gates.

Migrations 001–024 are preserved. PR55 and its reserved migrations 025–027 are
unchanged. NLP remains OFF.
