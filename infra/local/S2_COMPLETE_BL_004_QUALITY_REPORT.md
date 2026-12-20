# S2-COMPLETE-BL-004 Quality Report

Applicability resolution (individual assertion wins over universal rule),
exact weighted skill score and coverage, independent Expert approval with
step-up, and unclassified/self-report/satisfaction instrument claim blocking.
Migration 023 applicability assertions with forced tenant RLS, SELECT-only
app role. Production binder must route applicability, weighted-score, approval,
and instrument-claim decisions through `m04.ports`, supplying approved
definition snapshots and Expert grant verification. Windows Python 3.14.10 verification NOT RUN locally.
