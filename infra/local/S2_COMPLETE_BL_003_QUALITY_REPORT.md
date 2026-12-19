# S2-COMPLETE-BL-003 quality report
Quarantine resolution/escalation (AC-109, API-I-12/I-13):
independent authorized decision (resolver neither uploader nor
requester, step-up required), decision accept_record/reject_all
with mandatory reason stored only as reference in audit,
competency-affecting cases require Expert escalation, append-only
decision and status-event records preserve originals, resolved
records re-enter calculation via appended accepted/rejected
status events. calc.marked_stale is recorded atomically in the resolution audit event; the binder marks dependent runs stale. PostgreSQL mirrors with append-only
quarantine_decision, COI CHECKs, transition trigger requiring a
decision record, forced RLS. P10 atomic audit with 503 rollback.

M06 read path: qisha_app holds USAGE on schema measurement and SELECT on measurement.observation under a tenant RLS policy. source_record remains tenant-readable under the pre-existing BL-025 policy; committed-only and cohort authorization are enforced at the service/binder layer, not claimed as a database restriction.
