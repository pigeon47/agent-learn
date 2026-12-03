# start.ps1 - start the web service
#
#   .\start.ps1              default port 8000, with --reload
#   .\start.ps1 -Open        open browser after start
#   .\start.ps1 -Port 8090   another port
#   .\start.ps1 -NoReload    disable hot reload
#
# It frees the port, sets the env vars, then runs uvicorn in the foreground.
# Press Ctrl+C to stop.

param(
    [int]$Port = 8000,
    [switch]$NoReload,
    [switch]$Open
)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root "env\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "[x] python not found: $py" -ForegroundColor Red
    exit 1
}

# 1) free the port
$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($conn in $listening) {
    $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
    if ($proc) {
        Write-Host ("[*] port {0} busy: {1} (PID {2}), stopping it" -f $Port, $proc.ProcessName, $proc.Id) -ForegroundColor Yellow
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 600
    }
}

# 2) env vars (keep values already set outside)
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
if (-not $env:MAX_CONCURRENCY) { $env:MAX_CONCURRENCY = "8" }
if (-not $env:QUEUE_TIMEOUT) { $env:QUEUE_TIMEOUT = "15" }

Write-Host ""
Write-Host "  page    http://127.0.0.1:$Port/" -ForegroundColor Green
Write-Host "  api     http://127.0.0.1:$Port/docs" -ForegroundColor DarkGray
Write-Host "  health  http://127.0.0.1:$Port/health" -ForegroundColor DarkGray
Write-Host ("  limits  concurrency {0} / queue {1}s" -f $env:MAX_CONCURRENCY, $env:QUEUE_TIMEOUT) -ForegroundColor DarkGray
Write-Host "  Ctrl+C to stop" -ForegroundColor DarkGray
Write-Host ""

# 3) open browser after server is up
if ($Open) {
    Start-Job -ScriptBlock {
        param($u)
        Start-Sleep -Seconds 3
        Start-Process $u
    } -ArgumentList "http://127.0.0.1:$Port/" | Out-Null
}

# 4) run in foreground
$uvArgs = @("-m", "uvicorn", "app:app", "--port", "$Port")
if (-not $NoReload) { $uvArgs += "--reload" }

Push-Location (Join-Path $root "web_service")
try {
    & $py @uvArgs
} finally {
    Pop-Location
}