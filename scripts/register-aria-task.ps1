# Register ARIA Unattended Supervisor in Windows Task Scheduler.
#
# Creates a scheduled task 'ARIA Unattended Supervisor' that runs on user logon,
# ensuring ARIA's API, poller, outbox, WhatsApp bridge, and dashboard restart
# automatically after a machine reboot.
#
# Pure ASCII for Windows PowerShell 5.1 compatibility.

$ErrorActionPreference = "Continue"
$root = $PSScriptRoot

if ($root -match "scripts$") { $root = Split-Path -Parent $root }
$startScript = Join-Path $root "scripts\start-aria-unattended.ps1"
$taskName = "ARIA Unattended Supervisor"

Write-Host "Registering Windows Scheduled Task: '$taskName'..." -ForegroundColor Cyan

$command = "powershell.exe -ExecutionPolicy Bypass -WindowStyle Minimized -File `"$startScript`""

# Check if task already exists
$existing = schtasks /Query /TN $taskName 2>$null
if ($LASTEXITCODE -eq 0) {
  Write-Host "Task '$taskName' already exists. Updating..." -ForegroundColor Yellow
}

# Create / overwrite task to run ONLOGON
schtasks /Create /TN $taskName /TR $command /SC ONLOGON /RL LIMITED /F

if ($LASTEXITCODE -eq 0) {
  Write-Host "Successfully registered '$taskName'!" -ForegroundColor Green
  Write-Host "ARIA will start automatically whenever Morice logs in." -ForegroundColor Green
} else {
  Write-Host "Failed to register scheduled task. Check permissions." -ForegroundColor Red
}
