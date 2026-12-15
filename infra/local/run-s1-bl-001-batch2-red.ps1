param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$PgBin,
    [switch]$Green,
    [string]$DriverPath,
    [switch]$LinkReads,
    [switch]$ReadMigrationLast,
    [switch]$Roster,
    [switch]$Full,
    [string]$LogDir
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$checkout = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$Python = (Resolve-Path -LiteralPath $Python).Path
$PgBin = (Resolve-Path -LiteralPath $PgBin).Path
$version = & $Python -B -c 'import platform; print(platform.python_version())'
if ($LASTEXITCODE -ne 0 -or $version -notin @('3.14.4', '3.14.10')) {
    throw 'Use Python 3.14.4 compatibility mode or the Python 3.14.10 reference runtime.'
}

if ($Roster -and (-not $Green -or $version -cne '3.14.10')) {
    throw 'The roster run requires Green and Python 3.14.10.'
}
if ($Full -and -not $Roster) { throw 'Full applies to the roster run.' }
if (-not $LogDir) { $LogDir = Join-Path $checkout '.qisha-local/test-logs' }
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$mode = if ($Green) { 'green' } else { 'red' }
$tag = if ($Roster) { 'QISHA-s1-bl-002-batch-1-postgres-http' } else { 's1-bl-001-batch-2' }
$log = Join-Path $LogDir ("${tag}-${mode}-" + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.log')
$versionLine = & $Python -VV
"Python: $versionLine" | Tee-Object -FilePath $log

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
$cluster = 'qisha_f05_03_disposable'
$systemId = $null

function Invoke-CheckedNative {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path $Exe -Leaf) exited $LASTEXITCODE." }
}

$pgVariables = @(Get-ChildItem Env: | Where-Object Name -Like 'PG*' | Select-Object -ExpandProperty Name)
$envNames = $pgVariables + @('PGPASSFILE', 'PGCONNECT_TIMEOUT', 'LC_ALL', 'PYTHONPATH', 'PYTHONIOENCODING',
    'QISHA_BL001_POSTGRES', 'QISHA_BL001_LINK_READS', 'QISHA_BL002_POSTGRES', 'QISHA_F05_03_PSQL', 'QISHA_F05_03_PORT',
    'QISHA_F05_03_SYSTEM_ID', 'PSYCOPG_IMPL', 'PATH')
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
    if ($Roster) { $schema += @('-f', 'infra/local/007_s1_bl_002_roster.sql') }
    Invoke-CheckedNative $psql ($connection + $schema) | Out-Null
    # Send the synthetic password through stdin, outside process arguments and the run log.
    "ALTER ROLE qisha_app PASSWORD '$appPassword';" | & $psql @connection -f -
    if ($LASTEXITCODE -ne 0) { throw 'Could not configure the disposable application login.' }

    $env:QISHA_BL001_POSTGRES = '1'
    $env:QISHA_BL001_LINK_READS = if ($LinkReads) { '1' } else { '0' }
    $env:QISHA_F05_03_PSQL = $psql
    $env:QISHA_F05_03_PORT = "$port"
    $env:QISHA_F05_03_SYSTEM_ID = $systemId
    $env:QISHA_BL002_POSTGRES = if ($Roster) { '1' } else { '0' }
    $pattern = if ($Full) { 'test*.py' }
               elseif ($Roster) { 'test_s1_bl_002_roster*.py' }
               else { 'test_s1_bl_001_program_create*.py' }
    if ($Roster) {
        Invoke-CheckedNative 'git' @('status', '--short', '--branch') | Tee-Object -FilePath $log -Append
        Invoke-CheckedNative 'git' @('rev-parse', 'HEAD', 'origin/main') | Tee-Object -FilePath $log -Append
    }
    $ErrorActionPreference = 'Continue'
    & $Python -B -m unittest discover -s tests -p $pattern -v 2>&1 |
        ForEach-Object {
            # Windows PowerShell wraps native stderr, including blank lines, in ErrorRecord.
            if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message }
            else { $_.ToString() }
        } | Tee-Object -FilePath $log -Append
    $runExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    "unittest exit=$runExit" | Tee-Object -FilePath $log -Append
    if ($Roster -and $Full) {
        foreach ($check in @('check_module_boundaries.py', 'check_repository_foundation.py',
                            'check_tracked_credentials.py')) {
            Invoke-CheckedNative $Python @('-B', "infra/$check") | Tee-Object -FilePath $log -Append
        }
        foreach ($profile in @('dev', 'test')) {
            Invoke-CheckedNative $Python @('-B', 'infra/check_local_l2_environment.py', '--profile', $profile) |
                Tee-Object -FilePath $log -Append
        }
        Invoke-CheckedNative 'git' @('diff', '--check') | Tee-Object -FilePath $log -Append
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
