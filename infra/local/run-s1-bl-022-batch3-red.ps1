param(
    [string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe",
    [string]$PgBin = "$env:ProgramFiles\PostgreSQL\18\bin",
    [switch]$Green,
    [string]$DriverPath
)

$ErrorActionPreference = 'Stop'
$checkout = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$pythonVersion = & $Python -c 'import platform; print(platform.python_version())'
if ($LASTEXITCODE -ne 0 -or $pythonVersion -cne '3.14.10') { throw 'Python 3.14.10 is required.' }

$pgCtl = Join-Path $PgBin 'pg_ctl.exe'
$psql = Join-Path $PgBin 'psql.exe'
$database = 'qisha_s1_bl_022_batch3_test'
$cluster = 'qisha_s1_bl_022_batch3_disposable'
$scratchRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
# Pass Python source on stdin so Windows PowerShell preserves its quotes.
@'
from pathlib import Path
from sys import argv

root = Path(argv[1]).resolve(strict=True)
markers = (".git", ".qisha-git")
inside_git = any((directory / marker).exists()
                 for directory in (root, *root.parents) for marker in markers)
raise SystemExit(2 if inside_git else 0)
'@ | & $Python -B - $scratchRoot
if ($LASTEXITCODE -eq 2) { throw 'The PostgreSQL temporary directory must be outside Git worktrees.' }
if ($LASTEXITCODE -ne 0) { throw 'Could not verify the PostgreSQL temporary directory.' }
$scratch = Join-Path $scratchRoot ('qisha-batch3-' + [guid]::NewGuid().ToString('N'))
$dataDir = Join-Path $scratch 'pgdata'
$initPassword = Join-Path $scratch 'init-password.txt'
$logDir = Join-Path $checkout '.qisha-local/test-logs'
$mode = if ($Green) { 'green' } else { 'red' }
$log = Join-Path $logDir ("s1-bl-022-batch-3-$mode-" + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.log')

# Restore this PowerShell session's settings even when database setup fails.
$environment = @{}
$testVariables = @('PYTHONPATH', 'LC_ALL', 'QISHA_BATCH3_POSTGRES', 'QISHA_BATCH3_PSQL',
                   'QISHA_BATCH3_PGPORT', 'QISHA_BATCH3_SYSTEM_ID', 'QISHA_F05_03_TEST')
$pgVariables = @(Get-ChildItem Env: | Where-Object Name -Like 'PG*' | Select-Object -ExpandProperty Name)
foreach ($name in (($testVariables + $pgVariables + 'PGPASSFILE') | Select-Object -Unique)) {
    $environment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

function Invoke-CheckedNative {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path $Exe -Leaf) exited $LASTEXITCODE." }
}

$nativeExitPreference = Get-Variable PSNativeCommandUseErrorActionPreference -ErrorAction Ignore
if ($null -ne $nativeExitPreference) { $PSNativeCommandUseErrorActionPreference = $false }

New-Item -ItemType Directory -Path $logDir -Force | Out-Null
New-Item -ItemType Directory -Path $scratch | Out-Null
Push-Location $checkout
try {
    foreach ($name in $pgVariables) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
    $env:LC_ALL = 'C'
    $env:PYTHONPATH = Join-Path $checkout 'backend'
    Invoke-CheckedNative $Python @('-VV') | Tee-Object -FilePath $log
    if ($Green) {
        if (-not $DriverPath) { $DriverPath = Join-Path $checkout '.qisha-local/batch3-python' }
        if (Test-Path -LiteralPath $DriverPath -PathType Container) {
            $env:PYTHONPATH += [IO.Path]::PathSeparator + (Resolve-Path -LiteralPath $DriverPath).Path
        }
        $driverVersion = Invoke-CheckedNative $Python @('-B', '-c', 'import psycopg; print(psycopg.__version__)')
        if ($driverVersion -cne '3.3.4') { throw 'Green requires psycopg 3.3.4.' }
        "psycopg $driverVersion" | Tee-Object -FilePath $log -Append
    }
    $env:PGPASSFILE = Join-Path $scratch 'pgpass.conf'
    Remove-Item Env:QISHA_F05_03_TEST -ErrorAction SilentlyContinue

    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    try { $port = $listener.LocalEndpoint.Port } finally { $listener.Stop() }
    if ($port -eq 5432) { throw 'The disposable cluster requires a nondefault PostgreSQL port.' }
    $password = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
    Set-Content -LiteralPath $initPassword -Value $password -Encoding Ascii
    Set-Content -LiteralPath $env:PGPASSFILE -Encoding Ascii -Value @(
        "127.0.0.1:${port}:postgres:postgres:$password"
        "127.0.0.1:${port}:${database}:postgres:$password"
    )

    Invoke-CheckedNative $psql @('--version') | Tee-Object -FilePath $log -Append
    Invoke-CheckedNative (Join-Path $PgBin 'initdb.exe') @(
        '-D', $dataDir, '-U', 'postgres', '--auth=scram-sha-256', "--pwfile=$initPassword",
        '--encoding=UTF8', '--no-locale'
    ) | Out-Null
    Remove-Item -LiteralPath $initPassword
    $control = Invoke-CheckedNative (Join-Path $PgBin 'pg_controldata.exe') @($dataDir)
    $idLine = $control | Select-String '^Database system identifier:\s+([0-9]+)\s*$'
    if ($null -eq $idLine) { throw 'Could not read the PostgreSQL cluster system identifier.' }
    $systemId = $idLine.Matches[0].Groups[1].Value

    # Wait for pg_ctl itself. Its server must not inherit a PowerShell pipeline.
    $serverLog = Join-Path $scratch 'postgres.log'
    $startArgs = '-D "{0}" -l "{1}" -w -t 30 start -o "-h 127.0.0.1 -p {2} -c cluster_name={3}"' -f
        $dataDir, $serverLog, $port, $cluster
    $start = Start-Process -FilePath $pgCtl -ArgumentList $startArgs -WindowStyle Hidden -PassThru
    if (-not $start.WaitForExit(40000) -or $start.ExitCode -ne 0) {
        throw 'Disposable PostgreSQL startup failed.'
    }
    $connection = @('-w', '-h', '127.0.0.1', '-p', "$port", '-U', 'postgres')
    $identity = Invoke-CheckedNative $psql (@('-X', '-At', '-v', 'ON_ERROR_STOP=1') + $connection + @(
        '-d', 'postgres', '-c', "SELECT system_identifier, current_setting('cluster_name'), inet_server_addr(), inet_server_port() FROM pg_control_system();"
    ))
    if ($identity -cne "$systemId|$cluster|127.0.0.1|$port") { throw 'Unexpected PostgreSQL server identity.' }
    Invoke-CheckedNative (Join-Path $PgBin 'createdb.exe') ($connection + $database)
    Invoke-CheckedNative $psql (@('-X', '-At', '-v', 'ON_ERROR_STOP=1') + $connection + @(
        '-d', $database, '-c', 'SELECT version(), current_database();'
    )) | Tee-Object -FilePath $log -Append

    $env:QISHA_BATCH3_POSTGRES = '1'
    $env:QISHA_BATCH3_PSQL = $psql
    $env:QISHA_BATCH3_PGPORT = "$port"
    $env:QISHA_BATCH3_SYSTEM_ID = $systemId
    # unittest writes its progress to stderr. Merge it into the transcript.
    $ErrorActionPreference = 'Continue'
    $testOutput = @(& $Python -B -m unittest discover -s tests -p 'test_s1_bl_022_recovery*.py' -v 2>&1 |
        ForEach-Object { $_.ToString() } | Tee-Object -FilePath $log -Append)
    $runExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    $testOutput | Write-Output
    if ($Green -and $runExit -eq 0) {
        $postgresPasses = @($testOutput | Where-Object {
            $_ -match '\(test_s1_bl_022_recovery_postgres\.PostgresRecoveryTests\.test_\w+\) \.\.\. ok$'
        }).Count
        if (-not ($testOutput -match '^Ran 18 tests in ')) {
            throw 'Green requires all 18 recovery tests.'
        }
        if ($postgresPasses -ne 3) { throw 'Green requires all three PostgreSQL contracts to pass.' }
    }
    "unittest exit=$runExit" | Tee-Object -FilePath $log -Append
} catch {
    "BLOCKED: $($_.Exception.Message)" | Tee-Object -FilePath $log -Append
    throw
} finally {
    try {
        if (Test-Path -LiteralPath (Join-Path $dataDir 'postmaster.pid')) {
            Invoke-CheckedNative $pgCtl @('-D', $dataDir, '-m', 'fast', '-w', 'stop') | Out-Null
        }
        $resolvedScratch = (Resolve-Path -LiteralPath $scratch).Path
        if ((Split-Path $resolvedScratch -Parent).TrimEnd('\') -eq $scratchRoot.TrimEnd('\') -and
                (Split-Path $resolvedScratch -Leaf) -match '^qisha-batch3-[a-f0-9]{32}$') {
            Remove-Item -LiteralPath $resolvedScratch -Recurse -Force
        }
    } finally {
        Pop-Location
        foreach ($name in $environment.Keys) {
            [Environment]::SetEnvironmentVariable($name, $environment[$name], 'Process')
        }
        Write-Host "Log: $log"
    }
}
exit $runExit
