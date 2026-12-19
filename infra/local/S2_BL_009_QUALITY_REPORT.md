# S2-BL-009 Quality Report

Corrective actions are created only from accept/modify reviews, with
owner, due date, indicator versions and a follow-up window. Overdue
is derived, never stored or settable. Status transitions are
open -> in_progress -> done; archive is logical. PostgreSQL mirrors
the accept/modify requirement, initial open state, transition
whitelist, version increment and archived immutability under forced
tenant RLS. Audit failure rolls back creation/update/archive (P10).
Production binder supplies cohort-scoped R18 permit and CSRF checker.
