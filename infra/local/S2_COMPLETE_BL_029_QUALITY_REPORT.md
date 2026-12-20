# S2-COMPLETE-BL-029 Quality Report

Scoped audit chronology read (API-AU-01/02) with role-category
filtering, tenant isolation, minimal safe fields only (no values or
free text), and OrgAdmin-only hash-chain status (API-AU-04) without
content. Write methods are refused. Production binder supplies the
append-only audit source and cohort-scoped permit.
Binder mapping: resource_id maps to resource_ref, cohort is
derived from the scoped resource, outcome/reason_code are supplied
for chain verification and never projected. Chain status attests
only the chained stream (event_hash IS NOT NULL), matching the
writer's own head selection.
