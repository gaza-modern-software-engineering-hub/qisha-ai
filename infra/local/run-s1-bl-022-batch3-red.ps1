param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$PgBin,
    [switch]$Reference,
    [switch]$Full,
    [switch]$Green,
    [string]$DriverPath
)

$ErrorActionPreference = 'Stop'
$checkout = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$pythonVersion = & $Python -c 'import platform; print(platform.python_version())'
if ($LASTEXITCODE -ne 0 -or $pythonVersion -notmatch '^3\.14\.\d+$') { throw 'Python 3.14 is required.' }
if ($Reference -and $pythonVersion -cne '3.14.10') { throw 'Reference mode requires Python 3.14.10.' }
$PgBin = (Resolve-Path -LiteralPath $PgBin).Path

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
# Reference mode reproduces the original Python and PostgreSQL versions with the patched driver.
$mode = if ($Reference) { 'reference-platform with patched driver' } else { 'compatibility' }
$log = Join-Path $logDir ("s1-bl-022-batch-3-$mode-" + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.log')

# Restore this PowerShell session's settings even when database setup fails.
$environment = @{}
$testVariables = @('PYTHONPATH', 'LC_ALL', 'QISHA_BATCH3_POSTGRES', 'QISHA_BATCH3_PSQL',
                   'QISHA_BATCH3_PGPORT', 'QISHA_BATCH3_SYSTEM_ID', 'QISHA_F05_03_TEST', 'PSYCOPG_IMPL')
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
    "Mode: $mode" | Tee-Object -FilePath $log
    Invoke-CheckedNative $Python @('-VV') | Tee-Object -FilePath $log -Append
    if (-not $DriverPath) { $DriverPath = Join-Path $checkout '.qisha-local/batch3-python-3.3.10' }
    $DriverPath = (Resolve-Path -LiteralPath $DriverPath).Path
    $libraryPath = Join-Path $DriverPath 'psycopg_binary.libs'
    foreach ($pattern in @('libssl-*.dll', 'libcrypto-*.dll')) {
        $dll = @(Get-ChildItem -LiteralPath $libraryPath -Filter $pattern -File)
        if ($dll.Count -ne 1 -or $dll[0].VersionInfo.ProductVersion -cne '3.6.5') {
            throw 'The pinned binary wheel must bundle OpenSSL 3.6.5.'
        }
    }
    'Bundled OpenSSL 3.6.5' | Tee-Object -FilePath $log -Append
    $env:PYTHONPATH += [IO.Path]::PathSeparator + $DriverPath
    $env:PSYCOPG_IMPL = 'binary'
    @'
from importlib.metadata import version
from pathlib import Path
import sys
import psycopg
import psycopg_binary

expected = Path(sys.argv[1]).resolve()
if not all(Path(module.__file__).resolve().is_relative_to(expected) for module in (psycopg, psycopg_binary)):
    raise SystemExit('Driver must load from the isolated directory')
if (psycopg.__version__, version('psycopg-binary'), psycopg.pq.__impl__) != ('3.3.10', '3.3.10', 'binary'):
    raise SystemExit('The pinned binary driver is required')
if psycopg.pq.version() != 180004:
    raise SystemExit('The pinned binary wheel must load libpq 18.4')
print(f'psycopg {psycopg.__version__}, psycopg-binary {version("psycopg-binary")}, libpq {psycopg.pq.version()}')
'@ | & $Python -B - $DriverPath | Tee-Object -FilePath $log -Append
    if ($LASTEXITCODE -ne 0) { throw 'Driver provenance or version check failed.' }
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl.SetOwner($owner)
    $acl.SetAccessRuleProtection($true, $false)
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $owner, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    Set-Acl -LiteralPath $scratch -AclObject $acl
    $applied = Get-Acl -LiteralPath $scratch
    $rules = @($applied.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    if (-not $applied.AreAccessRulesProtected -or $rules.Count -ne 1 -or $rules[0].IdentityReference -ne $owner) {
        throw 'Could not verify disposable scratch ACL.'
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
    Set-Content -LiteralPath (Join-Path $dataDir 'pg_hba.conf') -Encoding Ascii `
        -Value 'host all all 127.0.0.1/32 scram-sha-256'
    $control = Invoke-CheckedNative (Join-Path $PgBin 'pg_controldata.exe') @($dataDir)
    $idLine = $control | Select-String '^Database system identifier:\s+([0-9]+)\s*$'
    if ($null -eq $idLine) { throw 'Could not read the PostgreSQL cluster system identifier.' }
    $systemId = $idLine.Matches[0].Groups[1].Value

    # Wait for pg_ctl itself. Its server must not inherit a PowerShell pipeline.
    $serverLog = Join-Path $scratch 'postgres.log'
    $startArgs = '-D "{0}" -l "{1}" -w -t 30 start -o "-h 127.0.0.1 -p {2} -c cluster_name={3}"' -f
        $dataDir, $serverLog, $port, $cluster
    $start = Start-Process -FilePath $pgCtl -ArgumentList $startArgs -WindowStyle Hidden -PassThru
    if (-not $start.WaitForExit(40000)) {
        $start.Kill()
        $start.WaitForExit()
        throw 'Disposable PostgreSQL launcher timed out.'
    }
    if ($start.ExitCode -ne 0) {
        throw 'Disposable PostgreSQL startup failed.'
    }
    $connection = @('-w', '-h', '127.0.0.1', '-p', "$port", '-U', 'postgres')
    $identity = Invoke-CheckedNative $psql (@('-X', '-At', '-v', 'ON_ERROR_STOP=1') + $connection + @(
        '-d', 'postgres', '-c', "SELECT system_identifier, current_setting('cluster_name'), inet_server_addr(), inet_server_port() FROM pg_control_system();"
    ))
    if ($identity -cne "$systemId|$cluster|127.0.0.1|$port") { throw 'Unexpected PostgreSQL server identity.' }
    Invoke-CheckedNative (Join-Path $PgBin 'createdb.exe') ($connection + $database)
    $databaseIdentity = Invoke-CheckedNative $psql (@('-X', '-At', '-v', 'ON_ERROR_STOP=1') + $connection + @(
        '-d', $database, '-c', "SELECT current_database(), current_setting('server_version'), current_setting('listen_addresses'), current_setting('password_encryption'), (SELECT count(*) FROM pg_hba_file_rules WHERE auth_method = 'scram-sha-256' AND address = '127.0.0.1' AND error IS NULL);"
    ))
    $databaseFields = $databaseIdentity.Split('|')
    if ($databaseFields.Length -ne 5 -or $databaseFields[0] -cne $database -or
            ($databaseFields[2..4] -join '|') -cne '127.0.0.1|scram-sha-256|1') {
        throw 'Unexpected disposable database or auth configuration.'
    }
    if ($Reference -and $databaseFields[1] -notmatch '^18\.7(\s|$)') { throw 'Reference mode requires PostgreSQL 18.7.' }
    "Verified disposable cluster $systemId | $cluster | 127.0.0.1:$port | $databaseIdentity" |
        Tee-Object -FilePath $log -Append

    $env:QISHA_BATCH3_POSTGRES = '1'
    $env:QISHA_BATCH3_PSQL = $psql
    $env:QISHA_BATCH3_PGPORT = "$port"
    $env:QISHA_BATCH3_SYSTEM_ID = $systemId
    $ErrorActionPreference = 'Continue'
    @'
import sys
sys.path.insert(0, "tests")
from test_s1_bl_022_recovery_postgres import run_verified_suite
raise SystemExit(run_verified_suite(full=sys.argv[1] == "True"))
'@ | & $Python -B - "$($Full.IsPresent)" 2>$null | Tee-Object -FilePath $log -Append
    $runExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    "unittest exit=$runExit" | Tee-Object -FilePath $log -Append
} catch {
    "BLOCKED: $($_.Exception.Message)" | Tee-Object -FilePath $log -Append
    throw
} finally {
    try {
        $resolvedScratch = (Resolve-Path -LiteralPath $scratch).Path
        if ((Split-Path $resolvedScratch -Parent).TrimEnd('\') -ne $scratchRoot.TrimEnd('\') -or
                (Split-Path $resolvedScratch -Leaf) -notmatch '^qisha-batch3-[a-f0-9]{32}$' -or
                (Get-Item -LiteralPath $resolvedScratch).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
            throw 'Disposable path identity could not be verified for cleanup.'
        }
        try {
            if (Test-Path -LiteralPath (Join-Path $dataDir 'postmaster.pid')) {
                $stopControl = Invoke-CheckedNative (Join-Path $PgBin 'pg_controldata.exe') @($dataDir)
                if (-not $systemId -or -not ($stopControl -match "^Database system identifier:\s+$systemId\s*$")) {
                    throw 'Disposable system identifier changed before cleanup.'
                }
                Invoke-CheckedNative $pgCtl @('-D', $dataDir, '-m', 'fast', '-w', 'stop') | Out-Null
                if (Test-Path -LiteralPath (Join-Path $dataDir 'postmaster.pid')) { throw 'Disposable server is still running.' }
                'Disposable PostgreSQL stopped.' | Tee-Object -FilePath $log -Append
            }
        } finally {
            foreach ($credential in @($initPassword, (Join-Path $resolvedScratch 'pgpass.conf'))) {
                if (Test-Path -LiteralPath $credential -PathType Leaf) { Remove-Item -LiteralPath $credential -Force }
            }
            'Disposable credentials removed.' | Tee-Object -FilePath $log -Append
        }
        Remove-Item -LiteralPath $resolvedScratch -Recurse -Force
        if (Test-Path -LiteralPath $resolvedScratch) { throw 'Disposable directory remains after cleanup.' }
        'Disposable directory removed.' | Tee-Object -FilePath $log -Append
    } finally {
        Pop-Location
        foreach ($name in $environment.Keys) {
            [Environment]::SetEnvironmentVariable($name, $environment[$name], 'Process')
        }
        Write-Host "Log: $log"
    }
}
exit $runExit
