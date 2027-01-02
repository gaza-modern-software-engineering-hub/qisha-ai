param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$PgBin,
    [switch]$Green,
    [switch]$Skills,
    [switch]$Imports,
    [switch]$Triage,
    [string]$DriverPath,
    [switch]$LinkReads,
    [switch]$ReadMigrationLast,
    [ValidateSet('off', 'original', 'post-006')][string]$IsolationProfile = 'off',
    [switch]$Roster,
    [switch]$RosterCompatibility,
    [string]$LogDir,
    [switch]$Full,
    [switch]$AuthorityFoundation,
    [switch]$Recommendations
)

$ErrorActionPreference = 'Stop'
$IsolationProfile = $IsolationProfile.ToLowerInvariant()
$PSNativeCommandUseErrorActionPreference = $false
$checkout = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if ($Recommendations) { $Triage = $true }
if ($Triage) { $Imports = $true }
if ($Imports) { $Skills = $true }
if ($Skills) {
    if ($ReadMigrationLast -or $IsolationProfile -eq 'original') {
        throw 'Skills require the canonical post-006 migration order.'
    }
    $Green = $true
    $LinkReads = $true
    $Roster = $true
    $AuthorityFoundation = $true
    $IsolationProfile = 'post-006'
}
$Python = (Resolve-Path -LiteralPath $Python).Path
$PgBin = (Resolve-Path -LiteralPath $PgBin).Path
$version = & $Python -B -c 'import platform; print(platform.python_version())'
if ($LASTEXITCODE -ne 0 -or $version -notin @('3.14.4', '3.14.10')) {
    throw 'Use Python 3.14.4 compatibility mode or the Python 3.14.10 reference runtime.'
}

if ($RosterCompatibility -and (-not $Roster -or $version -cne '3.14.4')) {
    throw 'RosterCompatibility is only for the Python 3.14.4 roster profile.'
}
if ($Roster -and (-not $Green -or -not $LinkReads -or
        ($version -cne '3.14.10' -and -not $RosterCompatibility) -or $IsolationProfile -eq 'original')) {
    throw 'Roster requires Green, LinkReads and the reference runtime or explicit compatibility mode.'
}
if ($IsolationProfile -eq 'original' -and ($Green -or $LinkReads -or $ReadMigrationLast)) {
    throw 'The original isolation profile applies only migrations 001 through 003.'
}
if ($IsolationProfile -eq 'post-006' -and (-not $Green -or -not $LinkReads)) {
    throw 'The post-006 isolation profile requires Green and LinkReads.'
}
if ($Full -and -not $Skills -and $IsolationProfile -ne 'post-006') {
    throw 'Full discovery requires the post-006 isolation profile.'
}

if ($AuthorityFoundation -and $IsolationProfile -ne 'post-006') {
    throw 'The INT-001 authority tests require the post-006 profile.'
}
if ($Roster -and -not $Skills -and ([bool]$AuthorityFoundation -ne [bool]$Full)) {
    throw 'Use both Full and AuthorityFoundation for combined roster regression, or neither for roster-only tests.'
}

if (-not $LogDir) { $LogDir = Join-Path $checkout '.qisha-local/test-logs' }
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$LogDir = (Resolve-Path -LiteralPath $LogDir).Path
$mode = if ($Green) { 'green' } else { 'red' }
$tag = if ($Recommendations) { 's2-bl-007' }
       elseif ($Triage) { 's2-bl-015' }
       elseif ($Imports) { 's1-bl-025' }
       elseif ($Skills) { 's1-bl-004-batch-2' }
       elseif ($Roster) { 's1-bl-002-roster' }
       else { 's1-bl-001-batch-2' }
$log = Join-Path $logDir ($tag + '-' + $mode + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.log')
$versionLine = & $Python -VV
"Python: $versionLine" | Tee-Object -FilePath $log
"Isolation profile: $IsolationProfile, full discovery: $Full, roster: $Roster, roster compatibility: $RosterCompatibility" | Tee-Object -FilePath $log -Append

$scratchRoot = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path
$directory = [IO.DirectoryInfo]::new($scratchRoot)
while ($null -ne $directory) {
    if (Test-Path -LiteralPath (Join-Path $directory.FullName '.git')) {
        throw 'The disposable cluster must be outside Git checkouts.'
    }
    $directory = $directory.Parent
}
$scratch = Join-Path $scratchRoot ('qisha-bl001-' + [guid]::NewGuid().ToString('N'))
$dataDir = Join-Path $scratch 'pgdata'
$initPassword = Join-Path $scratch 'init-password.txt'
$pgCtl = Join-Path $PgBin 'pg_ctl.exe'
$controlTool = Join-Path $PgBin 'pg_controldata.exe'
$psql = Join-Path $PgBin 'psql.exe'
$database = 'qisha_f05_03_test'
$upgradeDatabase = 'qisha_f05_03_upgrade'
$cluster = 'qisha_f05_03_disposable'
$systemId = $null

function Invoke-CheckedNative {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path $Exe -Leaf) exited $LASTEXITCODE." }
}

$pgVariables = @(Get-ChildItem Env: | Where-Object Name -Like 'PG*' | Select-Object -ExpandProperty Name)
$envNames = $pgVariables + @('PGPASSFILE', 'PGCONNECT_TIMEOUT', 'LC_ALL', 'PYTHONPATH', 'PYTHONIOENCODING',
    'QISHA_BL003C_PG', 'QISHA_BL008_PG', 'QISHA_BL009_PG', 'QISHA_BL010_PG', 'QISHA_BL010_UPGRADE_DB', 'QISHA_BL006_PG', 'QISHA_BL006_PG_PORT', 'QISHA_BL015_PG', 'QISHA_BL025_POSTGRES', 'QISHA_BL004_POSTGRES', 'QISHA_BL001_POSTGRES', 'QISHA_BL001_LINK_READS', 'QISHA_F05_03_PSQL', 'QISHA_F05_03_PORT',
    'QISHA_F05_03_SYSTEM_ID', 'QISHA_F05_03_TEST', 'QISHA_F05_03_PROFILE', 'QISHA_BL024_POSTGRES',
    'QISHA_INT001_POSTGRES', 'QISHA_BATCH3_POSTGRES', 'QISHA_BL002_POSTGRES', 'PSYCOPG_IMPL', 'PATH')
$previous = @{}
foreach ($name in $envNames) { $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }

Push-Location -LiteralPath $checkout
try {
    New-Item -ItemType Directory -Path $scratch | Out-Null
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($owner)
    $acl.SetAccessRuleProtection($true, $false)
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $owner, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    Set-Acl -LiteralPath $scratch -AclObject $acl

    foreach ($name in $pgVariables) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
    $env:LC_ALL = 'C'
    $env:PGCONNECT_TIMEOUT = '5'
    $env:PGPASSFILE = Join-Path $scratch 'pgpass.conf'
    $env:PYTHONPATH = Join-Path $checkout 'backend'
    $env:PYTHONIOENCODING = 'utf-8'
    if ($Green) {
        if (-not $DriverPath) { throw 'Supply the approved psycopg 3.3.10 driver directory.' }
        $DriverPath = (Resolve-Path -LiteralPath $DriverPath).Path
        foreach ($pattern in @('libssl-*.dll', 'libcrypto-*.dll')) {
            $dll = @(Get-ChildItem -LiteralPath (Join-Path $DriverPath 'psycopg_binary.libs') -Filter $pattern -File)
            if ($dll.Count -ne 1 -or $dll[0].VersionInfo.ProductVersion -cne '3.6.5') {
                throw 'The pinned binary wheel must bundle OpenSSL 3.6.5.'
            }
        }
        'Bundled OpenSSL 3.6.5' | Tee-Object -FilePath $log -Append
        $env:PYTHONPATH += [IO.Path]::PathSeparator + $DriverPath
        $env:PSYCOPG_IMPL = 'binary'
        $driverCheck = 'import sys, psycopg, psycopg_binary; from pathlib import Path; from importlib.metadata import version; assert all(Path(m.__file__).resolve().is_relative_to(Path(sys.argv[1])) for m in (psycopg, psycopg_binary)); assert psycopg.__version__ == version("psycopg-binary") == "3.3.10"; print(psycopg.__version__, psycopg.pq.__impl__, psycopg.pq.version())'
        Invoke-CheckedNative $Python @('-B', '-c', $driverCheck, $DriverPath) |
            Tee-Object -FilePath $log -Append
    }

    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    try { $port = $listener.LocalEndpoint.Port } finally { $listener.Stop() }
    if ($port -eq 5432) { throw 'Use a nondefault PostgreSQL port.' }

    $adminPassword = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
    $appPassword = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
    Set-Content -LiteralPath $initPassword -Value $adminPassword -Encoding Ascii
    Set-Content -LiteralPath $env:PGPASSFILE -Encoding Ascii -Value @(
        "127.0.0.1:${port}:postgres:postgres:$adminPassword"
        "127.0.0.1:${port}:${database}:postgres:$adminPassword"
        "127.0.0.1:${port}:${database}:qisha_app:$appPassword"
    )
    Invoke-CheckedNative (Join-Path $PgBin 'initdb.exe') @(
        '-D', $dataDir, '-U', 'postgres', '--auth=scram-sha-256', "--pwfile=$initPassword",
        '--encoding=UTF8', '--no-locale'
    ) | Out-Null
    Remove-Item -LiteralPath $initPassword
    Set-Content -LiteralPath (Join-Path $dataDir 'pg_hba.conf') -Encoding Ascii -Value (
        'host all all 127.0.0.1/32 scram-sha-256'
    )
    $control = Invoke-CheckedNative $controlTool @($dataDir)
    $idLine = $control | Select-String '^Database system identifier:\s+([0-9]+)\s*$'
    if ($null -eq $idLine) { throw 'Could not read the disposable cluster system identifier.' }
    $systemId = $idLine.Matches[0].Groups[1].Value

    $serverLog = Join-Path $scratch 'postgres.log'
    $startArgs = '-D "{0}" -l "{1}" -w -t 30 start -o "-h 127.0.0.1 -p {2} -c cluster_name={3}"' -f
        $dataDir, $serverLog, $port, $cluster
    $start = Start-Process -FilePath $pgCtl -ArgumentList $startArgs -WindowStyle Hidden -PassThru
    if (-not $start.WaitForExit(40000)) {
        $start.Kill()
        throw 'Disposable PostgreSQL launcher timed out.'
    }
    if ($start.ExitCode -ne 0) { throw 'Disposable PostgreSQL startup failed.' }

    $endpoint = @('-w', '-h', '127.0.0.1', '-p', "$port", '-U', 'postgres')
    $connection = @('-X', '-qAt', '-v', 'ON_ERROR_STOP=1') + $endpoint
    $identity = Invoke-CheckedNative $psql ($connection + @(
        '-d', 'postgres', '-c',
        "SELECT system_identifier, current_setting('cluster_name'), inet_server_addr(), inet_server_port() FROM pg_control_system();"
    ))
    if ($identity -cne "$systemId|$cluster|127.0.0.1|$port") { throw 'Unexpected PostgreSQL cluster identity.' }
    Invoke-CheckedNative (Join-Path $PgBin 'createdb.exe') ($endpoint + $database)
    $connection += @('-d', $database)
    Invoke-CheckedNative $psql ($connection + @('-c', 'SELECT version()')) | Tee-Object -FilePath $log -Append
    $schema = @('-1', '-f', 'infra/local/001_f05_03.sql', '-f', 'infra/local/002_f05_03_fixtures.sql',
                '-f', 'infra/local/003_f05_03_commit_fence.sql')
    if ($LinkReads -and -not $ReadMigrationLast) {
        $schema += @('-f', 'infra/local/005_s1_bl_024_program_read.sql')
    }
    if ($Green) {
        $schema += @('-c', 'SELECT f05_03_test.reset_fixture()', '-f', 'infra/local/006_s1_bl_001_program_create.sql')
    }
    if ($LinkReads -and $ReadMigrationLast) {
        $schema += @('-f', 'infra/local/005_s1_bl_024_program_read.sql')
    }
    if ($AuthorityFoundation -or $Roster) { $schema += @('-f', 'infra/local/007_qisha_int001_authority.sql',
        '-f', 'infra/local/008_qisha_int001_staff_commands.sql', '-f', 'infra/local/009_qisha_int001_session_commands.sql',
        '-f', 'infra/local/010_qisha_int001_governance_commands.sql', '-f', 'infra/local/011_qisha_int001_account_commands.sql',
        '-f', 'infra/local/012_qisha_int001_institutional_delegation.sql', '-f', 'infra/local/014_s08_revoke_others.sql',
        '-f', 'infra/local/015_s04_session_description.sql') }
    if ($Roster) { $schema += @('-f', 'infra/local/007_s1_bl_002_roster.sql') }
    if ($Skills) {
        $schema += @('-f', 'infra/local/013_m12_audit_event.sql',
                     '-f', 'infra/local/007_s1_bl_004_skill_definitions.sql')
    }
    if ($Imports) { $schema += @('-f', 'infra/local/008_s1_bl_025_import.sql', '-f', 'infra/local/009_s1_bl_003_quarantine.sql', '-f', 'infra/local/016_s1_bl_027_provenance.sql',
        '-f', 'infra/local/030_m06_canonical_aggregate_read.sql', '-f', 'infra/local/045_m06_aggregate_read_stale_recheck.sql',
        '-f', 'infra/local/042_m11_result_release_ledger.sql',
        '-f', 'infra/local/046_m11_report_snapshot.sql',
        '-f', 'infra/local/051_m11_report_export.sql',
        '-f', 'infra/local/047_m15_user_preference.sql') }
    if ($Imports) { $schema += @('-f', 'infra/local/048_m14_retention_schedule.sql') }
    if ($Imports) { $schema += @('-f', 'infra/local/049_m05_import_diagnostics.sql', '-f', 'infra/local/054_m05_job_attempt_bound.sql',
        '-f', 'infra/local/055_m00_job_dispatch.sql') }
    if ($Imports) { $schema += @('-f', 'infra/local/050_m10_passport_derivation.sql') }
    if ($Imports) { $schema += @('-f', 'infra/local/053_m10_competency.sql', '-f', 'infra/local/053_m10_competency_decisions.sql') }
    if ($Imports) { $schema += @('-f', 'infra/local/059_m10_passport_competency.sql') }
    if ($Imports) { $schema += @('-f', 'infra/local/062_m06_observation_lineage.sql', '-f', 'infra/local/063_m05_batch_commit_record.sql',
        '-f', 'infra/local/064_m10_passport_lineage.sql', '-f', 'infra/local/070_m14_retention_scope.sql',
        '-f', 'infra/local/071_m11_export_history.sql', '-f', 'infra/local/072_m00_job_scope.sql') }
    if ($Triage) { $schema += @('-f', 'infra/local/017_s2_bl_015_feedback_triage.sql') }
    if ($Recommendations) { $schema += @('-f', 'infra/local/018_s2_bl_006_recommendations.sql',
                                             '-f', 'infra/local/019_s2_bl_007_abstention.sql',
        '-f', 'infra/local/020_s2_bl_008_review.sql', '-f', 'infra/local/021_s2_bl_008_coordination.sql',
        '-f', 'infra/local/022_s2_complete_bl_003_quarantine.sql', '-f', 'infra/local/023_s2_bl_009_actions.sql',
        '-f', 'infra/local/024_s2_bl_010_followup.sql', '-f', 'infra/local/028_s2_complete_bl_029_audit_read.sql') }
    "Migration arguments: $($schema -join ' ')" | Tee-Object -FilePath $log -Append
    Invoke-CheckedNative $psql ($connection + $schema) | Out-Null
    if ($Recommendations) {
        # The upgrade suite populates this copy of the preceding schema before it applies the successors.
        Invoke-CheckedNative (Join-Path $PgBin 'createdb.exe') ($endpoint + @('-T', $database, $upgradeDatabase))
        $successor = @('-1', '-f', 'infra/local/025_s2_bl_010_staff_identity.sql',
                       '-f', 'infra/local/026_s2_bl_008_review_publication.sql',
                       '-f', 'infra/local/027_s2_bl_009_action_creation.sql',
                       '-f', 'infra/local/041_m09_followup_commands.sql',
                       '-f', 'infra/local/043_m08_generation_provenance.sql',
                       '-f', 'infra/local/044_m09_review_cycle_transitions.sql',
                       '-f', 'infra/local/056_m09_followup_application.sql',
                       '-f', 'infra/local/057_m09_loop_application.sql',
                       '-f', 'infra/local/058_m11_decision_loop_report.sql',
                       '-f', 'infra/local/065_m05_source_correction.sql',
                       '-f', 'infra/local/066_m09_re_review.sql',
                       '-f', 'infra/local/067_m06_run_request.sql',
                       '-f', 'infra/local/068_m10_appeals.sql',
                       '-f', 'infra/local/069_m10_staff_identity.sql',
                       '-f', 'infra/local/073_m09_review_independence.sql')
        "Migration arguments: $($successor -join ' ')" | Tee-Object -FilePath $log -Append
        Invoke-CheckedNative $psql ($connection + $successor) | Out-Null
    }
    # Send the synthetic password through stdin, outside process arguments and the run log.
    "ALTER ROLE qisha_app PASSWORD '$appPassword';" | & $psql @connection -f -
    if ($LASTEXITCODE -ne 0) { throw 'Could not configure the disposable application login.' }

    if ($AuthorityFoundation -or $Roster) {
        $m01Password = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
        "ALTER ROLE qisha_int001_m01 PASSWORD '$m01Password';" | & $psql @connection -f -
        if ($LASTEXITCODE -ne 0) { throw 'Could not configure the disposable credential login.' }
        Add-Content -LiteralPath $env:PGPASSFILE -Encoding Ascii -Value (
            "127.0.0.1:${port}:${database}:qisha_int001_m01:$m01Password"
        )
    }

    if ($IsolationProfile -ne 'off') {
        $workerPassword = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
        "ALTER ROLE qisha_worker PASSWORD '$workerPassword';" | & $psql @connection -f -
        if ($LASTEXITCODE -ne 0) { throw 'Could not configure the disposable worker login.' }
        Add-Content -LiteralPath $env:PGPASSFILE -Encoding Ascii -Value (
            "127.0.0.1:${port}:${database}:qisha_worker:$workerPassword"
        )
    }
    if ($Imports) {
        $dispatcherPassword = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
        "ALTER ROLE qisha_dispatcher PASSWORD '$dispatcherPassword';" | & $psql @connection -f -
        if ($LASTEXITCODE -ne 0) { throw 'Could not configure the disposable dispatcher login.' }
        Add-Content -LiteralPath $env:PGPASSFILE -Encoding Ascii -Value (
            "127.0.0.1:${port}:${database}:qisha_dispatcher:$dispatcherPassword"
        )
    }
    $env:QISHA_INT001_POSTGRES = if ($AuthorityFoundation) { '1' } else { '0' }
    $env:QISHA_BATCH3_POSTGRES = '0'
    $env:QISHA_BL002_POSTGRES = if ($Roster) { '1' } else { '0' }
    $env:QISHA_F05_03_TEST = if ($IsolationProfile -ne 'off') { '1' } else { '0' }
    $env:QISHA_F05_03_PROFILE = if ($Roster) { 'roster-007' } elseif ($IsolationProfile -ne 'off') { $IsolationProfile } else { $null }
    $env:QISHA_BL024_POSTGRES = if ($Full) { '1' } else { '0' }
    $pattern = if ($Full) { 'test*.py' }
               elseif ($Recommendations) { 'test_s2_bl_0[01][567]*.py' }
               elseif ($Triage) { 'test_s2_bl_015_postgres.py' }
               elseif ($Imports) { 'test_s1_bl_0[02][357]*.py' }
               elseif ($Skills) { 'test_s1_bl_004*.py' }
               elseif ($Roster) { 'test_s1_bl_002_roster*.py' }
               elseif ($AuthorityFoundation) { 'test_qisha_int001_authority.py' }
               elseif ($IsolationProfile -ne 'off') { 'test_f05_03_postgres.py' }
               else { 'test_s1_bl_001_program_create*.py' }

    foreach ($name in @('QISHA_BL003C_PG', 'QISHA_BL008_PG', 'QISHA_BL009_PG', 'QISHA_BL010_PG')) {
        [Environment]::SetEnvironmentVariable($name, $(if ($Recommendations) { '1' } else { '0' }), 'Process')
    }
    $env:QISHA_BL010_UPGRADE_DB = if ($Recommendations) { $upgradeDatabase } else { $null }
    $env:QISHA_BL006_PG = if ($Recommendations) { '1' } else { '0' }
    $env:QISHA_BL006_PG_PORT = if ($Recommendations) { "$port" } else { $null }
    $env:QISHA_BL015_PG = if ($Triage) { '1' } else { '0' }
    $env:QISHA_BL025_POSTGRES = if ($Imports) { '1' } else { '0' }
    $env:QISHA_BL004_POSTGRES = if ($Skills) { '1' } else { '0' }
    $env:QISHA_BL001_POSTGRES = '1'
    $env:QISHA_BL001_LINK_READS = if ($LinkReads) { '1' } else { '0' }
    $env:QISHA_F05_03_PSQL = $psql
    $env:QISHA_F05_03_PORT = "$port"
    $env:QISHA_F05_03_SYSTEM_ID = $systemId
    $ErrorActionPreference = 'Continue'
    & $Python -B -m unittest discover -s tests -p $pattern -v 2>&1 |
        ForEach-Object {
            # Windows PowerShell wraps native stderr, including blank lines, in ErrorRecord.
            if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message }
            else { $_.ToString() }
        } | Tee-Object -FilePath $log -Append -OutVariable testOutput
    $runExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    "unittest exit=$runExit" | Tee-Object -FilePath $log -Append
    if ($runExit -eq 0 -and ($IsolationProfile -ne 'off' -or $Roster)) {
        $expectedCounts = @{}
        if ($Recommendations) { $expectedCounts['test_s2_bl_006_postgres'] = 8 }
        if ($Recommendations) { $expectedCounts['test_s2_bl_007_postgres'] = 5 }
        if ($Recommendations) { $expectedCounts['test_s2_bl_014_corrections_postgres'] = 18 }
        if ($Recommendations) { $expectedCounts['test_s2_bl_014_re_review_postgres'] = 10 }
        if ($Recommendations) { $expectedCounts['test_s2_bl_014_run_request_postgres'] = 9 }
        if ($Recommendations) { $expectedCounts['test_s2_bl_014_appeals_postgres'] = 10 }
        if ($Triage) {
            $expectedCounts['test_s2_bl_015_postgres'] = 8
        }
        if ($Imports -and ($Full -or -not $Triage)) {
            $expectedCounts['test_s1_bl_003_statuses'] = 5
            $expectedCounts['test_s1_bl_025_postgres'] = 33
            $expectedCounts['test_s1_bl_025_dispatch_postgres'] = 29
            $expectedCounts['test_s1_bl_027_aggregate_command_postgres'] = 2
            $expectedCounts['test_s1_bl_027_passport_postgres'] = 24
            $expectedCounts['test_s1_bl_027_persisted_source_postgres'] = 14
            $expectedCounts['test_s1_bl_027_release_ledger_postgres'] = 36
            $expectedCounts['test_s1_bl_027_report_export_postgres'] = 22
            $expectedCounts['test_s1_bl_027_report_snapshot_postgres'] = 22
            $expectedCounts['test_s1_bl_027_storage_postgres'] = 2
        }
        if ($Skills -and ($Full -or -not $Imports)) {
            $expectedCounts['test_s1_bl_004_skill_definitions'] = 9
            $expectedCounts['test_s1_bl_004_skill_definitions_outages'] = 4
            $expectedCounts['test_s1_bl_004_skill_definitions_red'] = 26
            $expectedCounts['test_s1_bl_004_snapshot'] = 12
        }
        if ($Full -or (-not $AuthorityFoundation -and -not $Roster)) { $expectedCounts['test_f05_03_postgres'] = 11 }
        if ($Roster -and (-not $Skills -or $Full)) {
            $expectedCounts['test_s1_bl_002_roster_application_writers'] = 5
            $expectedCounts['test_s1_bl_002_roster_batch1'] = 20
            $expectedCounts['test_s1_bl_002_roster_canonical'] = 8
            $expectedCounts['test_s1_bl_002_roster_postgres'] = 26
        }
        if ($AuthorityFoundation -and (-not $Skills -or $Full)) {
            $expectedCounts['test_qisha_int001_authority'] = 16
        }
        if ($Full) {
            $expectedCounts['test_s1_bl_001_program_create_postgres'] = 24
            $expectedCounts['test_s1_bl_024_program_read_postgres'] = 22
            if ($Imports) { $expectedCounts['test_s2_bl_016_preferences_postgres'] = 12 }
            if ($Imports) { $expectedCounts['test_s2_complete_bl_028_retention_postgres'] = 12 }
            if ($Recommendations) {
                $expectedCounts['test_s2_complete_bl_003_postgres'] = 5
                $expectedCounts['test_s2_bl_008_postgres'] = 5
                $expectedCounts['test_s2_bl_008_coordination_postgres'] = 7
                $expectedCounts['test_s2_bl_009_postgres'] = 3
                $expectedCounts['test_s2_bl_010_postgres'] = 3
                $expectedCounts['test_s2_bl_010_action_creation_postgres'] = 7
                $expectedCounts['test_s2_bl_010_review_publication_postgres'] = 13
                $expectedCounts['test_s2_bl_010_followup_postgres'] = 16
                $expectedCounts['test_s2_bl_010_followup_http_postgres'] = 4
                $expectedCounts['test_s2_bl_010_decisions_http_postgres'] = 21
                $expectedCounts['test_s2_bl_010_loop_postgres'] = 5
                $expectedCounts['test_s2_bl_010_staff_identity_postgres'] = 13
                $expectedCounts['test_s2_bl_010_upgrade_postgres'] = 2
                $expectedCounts['test_s2_complete_bl_029_postgres'] = 7
            }
        }
        foreach ($module in $expectedCounts.Keys) {
            $pattern = '^test_\w+ \(' + [regex]::Escape($module) + '\.[\w.]+\) \.\.\. '
            $records = @($testOutput | Select-String -Pattern $pattern)
            # A test that logs during execution can emit its final "ok" on the next line.
            $completed = @($testOutput -join "`n" | Select-String -AllMatches -Pattern (
                '(?m)' + $pattern + '(?:ok$|[^\r\n]*?(?:\r?\n(?!test_)[^\r\n]*)*?\r?\nok$)'
            ))
            $count = if ($completed.Count) { $completed[0].Matches.Count } else { 0 }
            if ($records.Count -ne $expectedCounts[$module] -or $count -ne $expectedCounts[$module]) {
                "REQUIRED SUITE FAILED: $module expected=$($expectedCounts[$module]) observed=$($records.Count) passed=$count" |
                    Tee-Object -FilePath $log -Append
                $runExit = 1
            }
        }
        if ($Full -and $Recommendations) {
            $summary = @($testOutput -match '^Ran (\d+) tests? in ')
            $skips = @($testOutput -match '^OK \(skipped=(\d+)\)$')
            $minimumTests = 806 + $expectedCounts['test_s2_bl_007_postgres']
            $observedTests = if ($summary.Count -eq 1 -and $summary[0] -match '^Ran (\d+) tests? in ') { [int]$Matches[1] } else { 0 }
            $observedSkips = if ($skips.Count -eq 1 -and $skips[0] -match '^OK \(skipped=(\d+)\)$') { [int]$Matches[1] } else { 0 }
            if ($observedTests -lt $minimumTests -or $observedSkips -gt 25) {
                "REFERENCE COVERAGE FAILED: required at least $minimumTests tests and at most 25 skips; observed=$observedTests skips=$observedSkips" |
                    Tee-Object -FilePath $log -Append
                $runExit = 1
            }
        }
        "profile verification exit=$runExit" | Tee-Object -FilePath $log -Append
    }
    if ($runExit -eq 0 -and $Roster -and $Full) {
        foreach ($check in @('check_module_boundaries.py', 'check_repository_foundation.py',
                            'check_tracked_credentials.py')) {
            Invoke-CheckedNative $Python @('-B', "infra/$check") | Tee-Object -FilePath $log -Append
        }
        foreach ($profile in @('dev', 'test')) {
            Invoke-CheckedNative $Python @('-B', 'infra/check_local_l2_environment.py', '--profile', $profile) |
                Tee-Object -FilePath $log -Append
        }
        Invoke-CheckedNative 'git' @('diff', '--check')
        Invoke-CheckedNative 'git' @('diff', '--cached', '--check')
    }
} catch {
    "BLOCKED: $($_.Exception.Message)" | Tee-Object -FilePath $log -Append
    throw
} finally {
    try {
        if (Test-Path -LiteralPath $scratch -PathType Container) {
            $resolved = (Resolve-Path -LiteralPath $scratch).Path
            if ((Split-Path $resolved -Parent).TrimEnd('\') -ne $scratchRoot.TrimEnd('\') -or
                (Split-Path $resolved -Leaf) -notmatch '^qisha-bl001-[a-f0-9]{32}$' -or
                (Get-Item -LiteralPath $resolved).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
                throw 'Could not verify the scratch directory for cleanup.'
            }
            if (Test-Path -LiteralPath (Join-Path $dataDir 'postmaster.pid')) {
                $control = Invoke-CheckedNative $controlTool @($dataDir)
                if (-not $systemId -or -not ($control -match "^Database system identifier:\s+$systemId\s*$")) {
                    throw 'The disposable cluster identity changed before cleanup.'
                }
                Invoke-CheckedNative $pgCtl @('-D', $dataDir, '-m', 'fast', '-w', 'stop') | Out-Null
                if (Test-Path -LiteralPath (Join-Path $dataDir 'postmaster.pid')) {
                    throw 'The disposable cluster is still running.'
                }
            }
            Remove-Item -LiteralPath $resolved -Recurse -Force
            'Disposable PostgreSQL directory removed.' | Tee-Object -FilePath $log -Append
        }
    } finally {
        Pop-Location
        foreach ($name in $previous.Keys) {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
        Write-Host "Log: $log"
    }
}
exit $runExit
