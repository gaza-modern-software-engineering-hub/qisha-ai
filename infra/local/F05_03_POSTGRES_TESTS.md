# F05-03 local PostgreSQL verification

This BL-024 exercise uses newly authored L2 SYNTHETIC fixtures and Python's
standard library. Run it serially against a fresh, disposable PostgreSQL
cluster reachable only on IPv4 loopback. Fixture resets truncate the exercise
tables. Create a new cluster for each verification session and keep its data,
credentials and logs outside the checkout.

## Prepare an isolated cluster

Open a fresh PowerShell session at the repository root. Select the absolute paths
to the Python executable and the PostgreSQL binary directory. Use already
authorized binaries and a new private scratch directory outside the checkout.
Pick an unused port other than 5432. Use a foreground terminal to run these setup
commands. The server runs as a temporary process owned by the current user.

```powershell
$python = Read-Host 'Absolute path to the Python executable'
$pgBin = Read-Host 'Absolute path to the PostgreSQL bin directory'
$port = Read-Host 'Unused loopback port other than 5432'
if ($port -notmatch '^[1-9][0-9]{0,4}$' -or [int]$port -gt 65535 -or $port -eq '5432') {
    throw 'Choose an unused nondefault port.'
}
$runDir = [IO.Path]::GetFullPath((Join-Path ([IO.Path]::GetTempPath()) ('qisha-f05-03-' + [guid]::NewGuid())))
$checkoutPrefix = (Get-Location).Path.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
if ($runDir.StartsWith($checkoutPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Choose a private temporary directory outside the checkout.'
}
New-Item -ItemType Directory -Path $runDir -ErrorAction Stop | Out-Null
$dataDir = Join-Path $runDir 'pgdata'
$initPassword = Join-Path $runDir 'init-password.txt'
$psql = Join-Path $pgBin 'psql.exe'
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'
Get-ChildItem Env: | Where-Object Name -Like 'PG*' | ForEach-Object { Remove-Item "Env:$($_.Name)" }
$env:PGPASSFILE = Join-Path $runDir 'pgpass.conf'
$env:PGCONNECT_TIMEOUT = '5'
$env:LC_ALL = 'C'
& $python -VV
& $psql --version
```

Use a private editor to create `$initPassword` containing one new disposable
administrator password and `$env:PGPASSFILE` in libpq password-file format.
Add exact entries for host `127.0.0.1`, the chosen port, user `postgres`, and
databases `postgres` and `qisha_f05_03_test`. Use the same fresh password in
both entries. Keep those files private and avoid printing passwords in commands
or transcripts.

```powershell
& (Join-Path $pgBin 'initdb.exe') -D $dataDir -U postgres --auth=scram-sha-256 "--pwfile=$initPassword" --encoding=UTF8 --no-locale
if ($LASTEXITCODE -ne 0) { throw 'Cluster initialization failed.' }
Remove-Item -LiteralPath $initPassword
$control = & (Join-Path $pgBin 'pg_controldata.exe') $dataDir
if ($LASTEXITCODE -ne 0) { throw 'Could not read the new cluster identity.' }
$systemIdLine = $control | Select-String '^Database system identifier:\s+([0-9]+)\s*$'
if ($null -eq $systemIdLine) { throw 'Could not find the new cluster system identifier.' }
$systemId = $systemIdLine.Matches[0].Groups[1].Value
& $pgCtl -D $dataDir -l (Join-Path $runDir 'postgres.log') -w start -o "-h 127.0.0.1 -p $port -c cluster_name=qisha_f05_03_disposable"
if ($LASTEXITCODE -ne 0) { throw 'Disposable cluster startup failed.' }

$connection = @('-X', '-w', '-h', '127.0.0.1', '-p', $port, '-U', 'postgres', '-v', 'ON_ERROR_STOP=1')
$identity = & $psql @connection -d postgres -Atc "SELECT system_identifier, current_setting('cluster_name'), inet_server_addr(), inet_server_port() FROM pg_control_system();"
if ($LASTEXITCODE -ne 0 -or $identity -cne "$systemId|qisha_f05_03_disposable|127.0.0.1|$port") {
    throw 'Disposable cluster identity did not match. Stop setup.'
}
& (Join-Path $pgBin 'createdb.exe') -w -h 127.0.0.1 -p $port -U postgres qisha_f05_03_test
if ($LASTEXITCODE -ne 0) { throw 'Disposable database creation failed.' }
& $psql @connection -d qisha_f05_03_test -Atc 'SELECT version();'
if ($LASTEXITCODE -ne 0) { throw 'Could not record the server version.' }
& $psql @connection -d qisha_f05_03_test -1 -f infra/local/001_f05_03.sql -f infra/local/002_f05_03_fixtures.sql -f infra/local/003_f05_03_commit_fence.sql
if ($LASTEXITCODE -ne 0) { throw 'Disposable schema setup failed.' }
foreach ($role in @('qisha_app', 'qisha_worker')) {
    & $psql @connection -d qisha_f05_03_test -c "\password $role"
    if ($LASTEXITCODE -ne 0) { throw "Could not set the disposable password for $role." }
}
```

Add exact `qisha_f05_03_test` entries for `qisha_app` and `qisha_worker` to the
same private password file using the newly chosen passwords. SQL setup requires
the dedicated cluster name, database name and IPv4 loopback. Each SQL file
checks that boundary, and the suite checks the system identifier obtained from
the new data directory before any fixture reset. Runtime roles are cluster-wide.
Use the atomic setup above only on a freshly initialized cluster reserved
entirely for this exercise.

## Verification and cleanup

Run from the same terminal. Keep any transcript in the private run directory.
Capture each native exit code immediately. Ordinary discovery leaves the 11
database tests skipped unless the opt-in is set.

```powershell
$env:QISHA_F05_03_TEST = '1'
$env:QISHA_F05_03_PROFILE = 'original'
$env:QISHA_F05_03_PSQL = $psql
$env:QISHA_F05_03_PORT = $port
$env:QISHA_F05_03_SYSTEM_ID = $systemId

& $python -B -m unittest discover -s tests -p 'test_f05_03_postgres.py' -v
"Targeted exit: $LASTEXITCODE"
& $python -B -m unittest discover -s tests -v
"Regression exit: $LASTEXITCODE"
```

The suite includes two lease-expiry waits of roughly 12 seconds. Run module
boundary checks after the regression suite because a regression temporarily
writes a boundary probe. The foundation and credential guards inspect the index.
Local preflight expects a clean worktree for a passing delivery check.

```powershell
& $python -B infra/check_module_boundaries.py
& $python -B infra/check_repository_foundation.py
& $python -B infra/check_tracked_credentials.py
& $python -B infra/check_repository_foundation.py --local-preflight
git diff --check
git diff --cached --check
git diff --check origin/main...HEAD
```

After verification, including on failure, stop only the process associated with
the freshly created data directory. Confirm shutdown before removing the
scratch database and private password file. If startup failed, verify the status
of that directory before cleanup. Retain only the local sanitized evidence
needed for review. Close the disposable terminal to clear its environment.

```powershell
& $pgCtl -D $dataDir -m fast -w stop
if ($LASTEXITCODE -ne 0) { throw 'Verify that the run-owned server is stopped before deleting files.' }
```

## Transaction and acceptance coverage

The privileged synthetic fixture issues proofs through the local claim function
and observes durable state from separate connections. Direct runtime logins
exercise FORCE RLS and restricted role privileges. The application binding is
scoped to the physical backend, login and transaction. The worker effect and
completion share one SQL transaction. The worker completes under a row lock,
and deferred checks validate its lease during standalone `COMMIT`. Send
`COMMIT` as its own SQL command without comments. The check uses the current
client query text at deferred-trigger evaluation, before WAL flush. Early
constraint evaluation with pending checks is rejected by the exercised protocol.

| Evidence | Local exercise | Deferred product verification |
|---|---|---|
| TP-024 / BL-024 | Two synthetic tenants with colliding IDs. Scoped cohort reads and updates, denied foreign tenant/program writes, and independently observed worker job/effect isolation. | Full authorization and data path coverage across modules and derived artifacts. |
| TP-120 | The SQL isolation cases exercise parts of ISO-01/02/06. Same-connection commit/rollback reuse (ISO-07), worker job scope (ISO-08), and unbound SQL plus pre-bind revoked proof denial (ISO-11) are narrow local cases. | Real pool and application integration, HTTP error equivalence, search, aggregates, export, storage and audit. |
| TP-190 | Application to a fresh empty database, a tenant-scoped foreign-key rejection, and representative FORCE RLS / non-owner / non-BYPASSRLS assertions on program, cohort and job. | Snapshot upgrade and rollback rehearsal, all-table coverage and remaining schema invariants. |

AC-208 has limited SQL write-denial evidence. Colliding cohort IDs are database
proxies for the isolation aspects of AC-209, AC-210 and AC-216. Import
diagnostics, uniform responses, trainee search and opaque identifier generation
remain deferred. The composite program FK covers tenant consistency. It does
not establish the application grants required by AC-301. AC-211, AC-212–215,
AC-217–219, AC-259, AC-300 and AC-301 retain their existing execution status.
AC-135 has separate historical synthetic measurement evidence. The worker
rollback checks do not close import atomicity under TP-133 or AC-275. This review
changes no product acceptance status.

The local tests cover live completion, lease expiry before completion and before
commit, failure to complete, rejection of early deferred checks, a superseded
proof after serial reclaim, and pre-bind session revocation. Generic forged and
expired application proofs, already-bound revocation, worker withdrawal and
concurrent reclaim remain unverified. Qualified review must assess driver and
pool compatibility with the standalone commit protocol, transaction timeouts
and lock ordering, and real proof transport and log visibility. The privileged
fixture claim and job RLS policy are local seams. Production capability routing,
actor and policy reauthorization, audit, heartbeat, reaping, retry and
idempotent recovery require separate integration. The qualified independent
human review and applicable two-person rule, including the module owner, remain
pending.

## Verification evidence

- Historical initial Red: author-reported December 11, 2026 run with six
  missing-schema failures. The historical run is separate from this procedure.
- Author-reported Green: PostgreSQL 18.7 and Python 3.14.10. The original Green
  transcript, exact commands and test counts were unavailable to this review.
- Independent reference reproduction: **BLOCKED**. The exact PostgreSQL and
  Python binaries were unavailable locally. Docker CLI was present, with no
  accessible daemon. No software installation or service changes were made.

### Independent PostgreSQL 17 compatibility run

On 2026-12-11, the review ran against the five-file correction to
`a7a9eb27a4d4b6f49dab7886ba8a1c3fc873d974` on Windows x64. Python was
3.14.4 (`C:\Python314\python.exe`) and both psql and the disposable server
reported PostgreSQL 17.10. The server reported `x86_64-windows`, built with
`msvc-19.44.35226`. The server used port 4979 and a fresh SCRAM-authenticated
`initdb` cluster. Setup verified the system identifier before creating the
database. All three files applied with `ON_ERROR_STOP=1` and `-1`, exit 0.

| Command | Result |
|---|---|
| `C:\Python314\python.exe -B -m unittest discover -s tests -p test_f05_03_postgres.py -v` | Exit 0. 11 passed, 0 failed, 0 skipped in 28.580 s. |
| `C:\Python314\python.exe -B -m unittest discover -s tests -v` | Exit 0. 141 methods in 35.957 s. 133 passed, 0 failed, 8 methods affected by 9 skip reports. Includes all 11 PostgreSQL tests. |

The 9 regression skip reports were 7 for unavailable Windows symlink support
or privilege (including two profile subtests of one method), one for FIFO
creation and one for a character device. These skips belong to F05-09.
The branch regression excludes the separately merged PR #7 changes.
The temporary server stopped with `pg_ctl -m fast -w stop`, exit 0. Its data
directory and generated credential files were removed. PostgreSQL 17.10 results
are compatibility evidence for this local slice. The 18.7 / 3.14.10 reference
run remains blocked.

## Migration-aware regression profiles

Use the guarded `run-s1-bl-001-batch2-red.ps1` runner with the approved Python
and PostgreSQL paths. Select `-IsolationProfile original` for 001 through 003 or
`-Green -LinkReads -IsolationProfile post-006` with the approved binary
driver for 001 through 003, 005 and 006. Add `-ReadMigrationLast` to exercise the
reverse order for 005 and 006. With `-Full`, the post-006 profile includes
backend discovery, the F05-03 suite, and affected BL-001 and BL-024 suites.

The isolation suite verifies migration markers and effective application
cohort privileges when enabled. The original profile keeps the positive
cohort UPDATE assertions. The post-006 profile expects application UPDATE
denial and exercises the foreign key separately using the disposable
fixture administrator. `roster-007` is reserved for a separate disposable
runner containing the roster migration. Historical recovery requires its
dedicated cluster and runner.
