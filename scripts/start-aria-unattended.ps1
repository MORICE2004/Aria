# ARIA Unattended Supervisor Start Script.
#
# Starts all ARIA supervisor services to run unattended on this laptop:
#   1. Databases (Postgres + Redis via Docker Desktop)
#   2. ARIA API Server (FastAPI + trading poller + proactive scheduler + outbox)
#   3. WhatsApp Bridge Sender (Node.js Baileys linked sender)
#   4. ARIA Web Dashboard (Next.js UI on port 3000)
#   5. ARIA's own window, tray icon and voice on this PC
#
# Pure ASCII on purpose for Windows PowerShell 5.1 compatibility.

[CmdletBinding()]
param(
  [switch]$NoBrowser
)

$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
if ($root -match "scripts$") { $root = Split-Path -Parent $root }
$api = Join-Path $root "apps\api"
$web = Join-Path $root "apps\web"
$bridge = Join-Path $root "apps\wa-bridge"
. (Join-Path $root "scripts\startup-common.ps1")

Write-Host ""
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "   ARIA UNATTENDED SUPERVISOR STARTUP" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

# 1. Databases (Docker)
Write-Host "  [1/4] Checking Databases (Docker)..." -NoNewline
Push-Location $root
$engine = Start-DockerEngine
if ($engine) { docker compose up -d --wait 2>&1 | Out-Null }
if ($engine -and $LASTEXITCODE -eq 0) {
  Write-Host " RUNNING" -ForegroundColor Green
} else {
  Write-Host " FAILED - ensure Docker Desktop is started" -ForegroundColor Red
}
Pop-Location

# 2. API Server (Port 8000)
Write-Host "  [2/4] Checking API Server (Port 8000)..." -NoNewline
$apiRunning = (Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq "Listen" })
if ($apiRunning) {
  Write-Host " ALREADY RUNNING (PID: $($apiRunning.OwningProcess))" -ForegroundColor Green
} elseif (Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" | Where-Object { $_.CommandLine -like "*uvicorn src.main:app*" -and $_.ProcessId -ne $PID }) {
  # Its window is there and tries again every 10 seconds; a second one would fight it for the port.
  Write-Host " STARTING (its window is already open)" -ForegroundColor Green
} else {
  Start-Process powershell -WindowStyle Minimized -ArgumentList '-NoExit', '-Command', `
    "cd '$api'; while (`$true) { .\.venv\Scripts\python.exe -m uvicorn src.main:app --host 0.0.0.0 --port 8000; Write-Host 'API stopped; starting it again in 10 seconds'; Start-Sleep -Seconds 10 }"
  Write-Host " LAUNCHED" -ForegroundColor Green
}

# 3. WhatsApp Bridge Sender
Write-Host "  [3/4] Checking WhatsApp Sender Process..." -NoNewline
$senderProc = Get-CimInstance Win32_Process -Filter "Name = 'node.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -like "*sender.js*" }
if ($senderProc) {
  Write-Host " ALREADY RUNNING (PID: $($senderProc.ProcessId))" -ForegroundColor Green
} else {
  Start-Process powershell -WindowStyle Minimized -ArgumentList '-NoExit', '-Command', `
    "cd '$bridge'; node sender.js"
  Write-Host " LAUNCHED" -ForegroundColor Green
}

# 4. Web Dashboard (Port 3000)
Write-Host "  [4/4] Checking Dashboard (Port 3000)..." -NoNewline
$webRunning = (Get-NetTCPConnection -LocalPort 3000 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq "Listen" })
if ($webRunning) {
  Write-Host " ALREADY RUNNING (PID: $($webRunning.OwningProcess))" -ForegroundColor Green
} else {
  Start-Process powershell -WindowStyle Minimized -ArgumentList '-NoExit', '-Command', `
    "cd '$web'; $(Get-DashboardCommand $web)"
  Write-Host " LAUNCHED" -ForegroundColor Green
}

# 5. ARIA's own window (starts switched off)
Start-Companion $root

Write-Host ""
Write-Host "Waiting for services to answer..." -NoNewline
$apiReady = $false
foreach ($i in 1..60) {
  try {
    $res = Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" -TimeoutSec 2 -ErrorAction Stop
    if ($res.status -eq "ok") { $apiReady = $true; break }
  } catch { }
  Write-Host "." -NoNewline
  Start-Sleep -Seconds 1
}
Write-Host ""

if ($apiReady) {
  Write-Host "  API: http://127.0.0.1:8000/docs" -ForegroundColor Green
  Write-Host "  Trading: http://127.0.0.1:8000/trading/overview" -ForegroundColor Green
} else {
  Write-Host "  API: Still warming up..." -ForegroundColor Yellow
}

Write-Host "  Dashboard: http://localhost:3000" -ForegroundColor White
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host ""
