# S2-BL-012 Quality Report

Private program-scoped Passport with seven independent dimensions.
Attendance and completion are always `unassessed` until an approved
source exists (CR-04/OD-16); institutional certification is external
and never issued by QISHA. No download, share, public link, or
certificate route. Own view derives trainee/program from the principal;
institutional view requires role grant (R20), OrgAdmin never, and a
non-owner audit event before release. Migration 022 stores derived
dimension records under forced tenant RLS with state checks and a
`passport_dimension_v` view.

Binder obligations: frozen scoped source, current-session/R20 permit
with grant verification, same-transaction non-owner audit, pseudonym
derivation. Windows Python 3.14.10 and human review outstanding.
