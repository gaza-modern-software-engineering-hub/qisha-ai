# S1-BL-026 quality report (S1 thin cut)
Scope: deterministic exact improvement/gap core (M06 engine) over committed
snapshots; K distinct from V; missing never zero; no float; exact threshold
comparison (79.995 < 80, display 80.00 via M15); unavailable vs withheld kept
distinct (functional states from engine, withheld only via M11 projection);
aggregation sums counts/numerators, never averages rates; overlap refused.
Committed values: BL-025 observation rows are linkage-only; permitted values
are read from committed source_record cells joined to linkage (snapshot.py).
Persisting values on observation and full run/metrics HTTP (M-01/M-03/M-04/
M-08/M-10 with M11 proof) remain follow-up; S2 coverages/attainment detail,
raw-only completion and compatibility aggregation deferred per checkpoint.
QG-001: 01 forward integration over BL-003 head; 02 atomic n/a pure core;
03 rollback n/a read-only; 04 authorization at caller/M11 boundary (not
widened); 05 M06 owns engine, M15 display, M11 withheld; 06-08 n/a no grants;
09 state vocabulary OK/NO_APPROVED_TARGET/RAW_UNITS_ONLY; 10 replay pure
deterministic; 11 concurrency n/a pure; 12 tenant isolation via committed
batch scope in adapter; 13 contracts exact fractions; 14 no audit write in
core; 15 regression below.
Evidence: engine EX tests 10/10; disposable PostgreSQL 18.7 suite incl.
committed-snapshot engine test OK, scratch cleaned; full regression and repo
checks in PR description. Python 3.12.3 preliminary; 3.14.10 NOT RUN.
