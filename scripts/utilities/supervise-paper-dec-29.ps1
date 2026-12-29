$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location -LiteralPath $root
$operations = Join-Path $root 'output/paper-ops-2026-12-29'
New-Item -ItemType Directory -Force -Path $operations | Out-Null
$log = Join-Path $operations 'supervisor.log'
function Write-ProgressLog([string]$message) {
    Add-Content -LiteralPath $log -Value ("{0:o} {1}" -f [DateTimeOffset]::Now, $message)
}
try {
    $launch = [DateTimeOffset]::Parse('2026-12-29T09:10:00+05:30')
    $opening = [DateTimeOffset]::Parse('2026-12-29T09:15:00+05:30')
    Write-ProgressLog "Supervisor started. PID=$PID. Launch target $launch."
    $heartbeat = [DateTimeOffset]::Now
    while ([DateTimeOffset]::Now -lt $launch) {
        if ([DateTimeOffset]::Now -ge $heartbeat) {
            Write-ProgressLog 'Waiting for the scheduled start.'
            $heartbeat = [DateTimeOffset]::Now.AddMinutes(15)
        }
        $seconds = ($launch - [DateTimeOffset]::Now).TotalSeconds
        Start-Sleep -Seconds ([Math]::Max(1, [Math]::Min(60, [Math]::Ceiling($seconds))))
    }
    if ([DateTimeOffset]::Now -ge $opening) { throw 'Opening deadline passed.' }
    $dashboard = Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue
    if ($dashboard) {
        $session = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/session' -TimeoutSec 5
        if ($session.state -in @('running','starting','stopping') -or $session.system_health.worker_active) {
            throw 'Existing dashboard PAPER worker is active.'
        }
        if (-not $session.state) { throw 'Could not determine dashboard PAPER worker state.' }
    }
    Get-ChildItem Env:NIGHT_TRADER_* | Remove-Item
    $env:PYTHONUTF8 = '1'
    $env:NEO_LOG_FILE_ENABLED = 'false'
    $python = (Resolve-Path '../india_night_trader/.venv/Scripts/python.exe').Path
    Write-ProgressLog 'Running isolated PAPER readiness checks.'
    & $python -B -m scripts.utilities.check_paper_readiness --config config.paper-full-day-2026-12-29.json *>> (Join-Path $operations 'readiness.log')
    if ($LASTEXITCODE -ne 0) { throw 'Offline readiness failed.' }
    Write-ProgressLog 'Invoking dated PAPER launcher.'
    $arguments = @('-B', 'run_paper_full_day.py', '--config',
        'config.paper-full-day-2026-12-29.json', '--credential-file',
        '../india_night_trader/.env', '--baseline-report',
        '../india_night_trader/output/paper-full-day-2026-12-28/report.json')
    $worker = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru -Wait -RedirectStandardOutput (Join-Path $operations 'launcher.stdout.log') -RedirectStandardError (Join-Path $operations 'launcher.stderr.log')
    if ($worker.ExitCode -ne 0) { throw "PAPER launcher exited with code $($worker.ExitCode)." }
    Write-ProgressLog 'PAPER launcher completed.'
} catch {
    Write-ProgressLog ("Stopped. " + $_.Exception.Message)
    exit 1
}
