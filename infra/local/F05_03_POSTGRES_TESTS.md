# F05-03 local PostgreSQL Red tests

Amal owns the backend work. The suite covers the database portion of TP-024,
TP-120 and TP-190 and the worker lease-expiry case. It uses newly authored L2
SYNTHETIC identifiers and labels. Use only a disposable PostgreSQL database on
loopback. The initial Red ran on December 11, 2026 and reported six missing-schema assertions. Green database execution status: **NOT RUN**.

## PostgreSQL and credentials

Open PowerShell in the root of the `qisha-ai-f05-03` checkout. The commands assume
port 5432. Change `$port` to the port selected in your local installer if needed.
Use the installed PostgreSQL `bin` directory when prompted, for example
`C:\Program Files\PostgreSQL\18\bin`. The suite uses the installed `psql` and
Python's standard library.

```powershell
$pgBin = Read-Host 'Full path to the installed PostgreSQL bin directory'
$port = '5432'
$psql = Join-Path $pgBin 'psql.exe'
if (-not (Test-Path -LiteralPath $psql -PathType Leaf)) { throw 'STOP: psql.exe is missing.' }
& (Join-Path $pgBin 'pg_isready.exe') -h 127.0.0.1 -p $port -U postgres -d postgres
if ($LASTEXITCODE -ne 0) { throw 'STOP: PostgreSQL is not ready.' }
& $psql -X -W -h 127.0.0.1 -p $port -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'SELECT current_database(), inet_server_addr();'
if ($LASTEXITCODE -ne 0) { throw 'STOP: check the local administrator login.' }
```

Expect `accepting connections`, then a row for `postgres` at `127.0.0.1`.
Create the dedicated empty test database once with the same local administrator.
If that name already exists, verify it is your disposable F05-03 database before
using it.

```powershell
& (Join-Path $pgBin 'createdb.exe') -W -h 127.0.0.1 -p $port -U postgres qisha_f05_03_test
if ($LASTEXITCODE -ne 0) { throw 'STOP: check creation of the dedicated test database.' }
```

For unattended test subprocesses, put the local `postgres` password in your
private `%APPDATA%\postgresql\pgpass.conf`, or point `PGPASSFILE` at a private
file outside the workspace. Use a database-specific entry in the PostgreSQL
password-file format `host:port:database:user:password`. The initial run requires
only the `postgres` entry. When the runtime roles are implemented, add individual
entries for `qisha_app` and `qisha_worker` using local passwords. Keep real
passwords out of commands, logs and repository files.

## Historical first Red run

The initial six-test run used the commands below before schema application. The authentication check
here confirms the password file works for the exact database and records no
password. Run the targeted test suite and keep the transcript in the sibling
`Logs` folder.

```powershell
& $psql -X -w -h 127.0.0.1 -p $port -U postgres -d qisha_f05_03_test -v ON_ERROR_STOP=1 -Atc 'SELECT current_database(), inet_server_addr();'
if ($LASTEXITCODE -ne 0) { throw 'STOP: check the test database and PostgreSQL password file.' }
$env:QISHA_F05_03_TEST = '1'
$env:QISHA_F05_03_PSQL = $psql
$env:QISHA_F05_03_PORT = $port
$interpreter = 'C:\Users\sa\AppData\Local\Programs\Python\Python314\python.exe'
$log = Join-Path (Resolve-Path -LiteralPath '..\Logs') ('QISHA-f05-03-red-{0:yyyyMMdd-HHmmss}.log' -f (Get-Date))
& $interpreter -B -m unittest discover -s tests -p 'test_f05_03_postgres.py' -v 2>&1 | Tee-Object -FilePath $log
$testExit = $LASTEXITCODE
"Exit code: $testExit" | Tee-Object -FilePath $log -Append
"Log: $log"
```

Expect the authentication query to print `qisha_f05_03_test|127.0.0.1`. On the
empty database the six planned test methods fail at the schema assertion with
`F05-03 RED: tenant/job schema and protected context resolver are required`.
Expect exit code 1. A `BLOCKED` error, another failure reason, or skips require
checking the log before recording Red. Use the Green procedure below for the database behavior assertions. Ordinary test discovery
skips this suite unless `QISHA_F05_03_TEST=1` is set.

## Implemented local interfaces

These signatures serve the first integration slice. Keep fixture
operations in the disposable database and connect them to the real authority
paths. The schema assertion requires `core.program`, `core.cohort`, `core.job`
and `app.current_tenant()`. The first cases use `core.cohort` columns
`tenant_id`, `id`, `program_id`, `cohort_code` and `core.job` columns `tenant_id`,
`id`, `state`, `lease_expires_at`.

- `f05_03_test.reset_fixture()` is a privileged test-only operation. Seed both
  tenants with the colliding cohort and job IDs from the test and a common
  program ID, plus `FOREIGN_PROGRAM` in B only. Give the cohorts distinct codes
  `L2-A` and `L2-B`, start both jobs in `ready` and issue two session proofs
  through the test authentication setup so `app.bind_session(text)` binds the
  verified tenant for the current transaction. An unbound read returns no rows.
- `f05_03_test.claim_worker_lease()` uses the real dispatcher to issue the test
  proof `l2-worker-lease` for A's job and the worker identity with a 12-second
  expiry. The test opens a direct worker session, calls
  `app.bind_worker_lease(text)` and stages the cohort change in its transaction.
  `app.complete_job(uuid)` completes a live job within that same transaction.
  If the proof expired, completion raises SQLSTATE `42501` so the staged effect
  rolls back. An independent connection reads the durable cohort and job rows.
  Run the expiry case without a concurrent reaper so the fixture can assert the
  job stays `leased` and the matching job in B stays `ready`.
- Neither runtime login may own the relevant tables or inherit their owner
  role, be a superuser or have `BYPASSRLS`. The runtime bindings must use verified
  opaque authority and current transaction state. The privileged fixture runner
  seeds and observes test state. Each behavior check logs in directly as the
  relevant runtime role. Connection reuse is exercised with multiple
  transactions in one physical `psql` session.

## Apply the schema and run Green

Use PowerShell in the `qisha-ai-f05-03` root. If you opened a new terminal, set
`$pgBin`, `$port` and `$psql` using the PostgreSQL check above. Run the setup once
on the empty `qisha_f05_03_test` database from Red. The scripts require an IPv4
loopback connection and use the PostgreSQL administrator for DDL. The three files
are applied in one transaction. Existing runtime role names stop the setup so
it never changes an existing role. PostgreSQL roles are cluster-wide.

```powershell
$psqlTarget = @('-X', '-w', '-h', '127.0.0.1', '-p', $port, '-U', 'postgres', '-d', 'qisha_f05_03_test', '-v', 'ON_ERROR_STOP=1')
& $psql @psqlTarget -1 -f '.\infra\local\001_f05_03.sql' -f '.\infra\local\002_f05_03_fixtures.sql' -f '.\infra\local\003_f05_03_commit_fence.sql'
if ($LASTEXITCODE -ne 0) { throw 'STOP: schema application failed; read the PostgreSQL error.' }
& $psql @psqlTarget -c '\password qisha_app'
if ($LASTEXITCODE -ne 0) { throw 'STOP: could not set the local application role password.' }
& $psql @psqlTarget -c '\password qisha_worker'
if ($LASTEXITCODE -ne 0) { throw 'STOP: could not set the local worker role password.' }
```

Expect PostgreSQL DDL status lines and then two password prompts per runtime
role. Add database-specific entries for `qisha_app` and `qisha_worker` to the
same private password file as `postgres`, then run the next block. The fixture
reset replaces the contents of the dedicated test tables during the suite.

```powershell
foreach ($role in @('postgres', 'qisha_app', 'qisha_worker')) {
    & $psql -X -w -h 127.0.0.1 -p $port -U $role -d qisha_f05_03_test -v ON_ERROR_STOP=1 -Atc 'SELECT current_user;'
    if ($LASTEXITCODE -ne 0) { throw "STOP: check the password file entry for $role." }
}
$env:QISHA_F05_03_TEST = '1'
$env:QISHA_F05_03_PSQL = $psql
$env:QISHA_F05_03_PORT = $port
$interpreter = 'C:\Users\sa\AppData\Local\Programs\Python\Python314\python.exe'
$log = Join-Path (Resolve-Path -LiteralPath '..\Logs') ('QISHA-f05-03-green-{0:yyyyMMdd-HHmmss}.log' -f (Get-Date))
$previousErrorPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    & $interpreter -B -m unittest discover -s tests -p 'test_f05_03_postgres.py' -v 2>&1 | Tee-Object -FilePath $log
    $testExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousErrorPreference
}
"Exit code: $testExit" | Tee-Object -FilePath $log -Append
"Log: $log"
```

Expect eleven tests, `OK`, and exit code `0`. Each expiry test waits roughly
12 seconds. PowerShell may format `unittest` stderr as `NativeCommandError`.
Use the test summary and recorded native exit code to determine the result.
The suite uses one physical `psql` session for the transaction reuse case.
The worker completes under a row lock. Deferred checks revalidate the lease
when the standalone COMMIT runs. Send COMMIT as its own SQL command with no
comments or other statements. Early constraint evaluation and two-phase
commit are outside the worker protocol and are rejected while effects are
pending. The check runs at the database commit boundary, before WAL flush.
Session proofs and the dispatcher fixture are local seams for the synthetic
exercise. Product login wiring, HTTP, deployment and the full W04 acceptance
matrix remain unverified.

For a database already used by the initial Green run, keep its existing roles
and password entries and apply only the additive migration, using the
`$psqlTarget` from the Green setup above:

```powershell
& $psql @psqlTarget -1 -f '.\infra\local\003_f05_03_commit_fence.sql'
if ($LASTEXITCODE -ne 0) { throw 'STOP: commit fence migration failed.' }
```
