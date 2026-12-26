# Shared by start-aria.ps1 and start-aria-unattended.ps1. Pure ASCII on purpose.

function Start-DockerEngine {
  # "docker compose up" fails at once if the engine is still booting, which is
  # what left ARIA down after a restart of this PC. Start it, then wait for it.
  docker info 2>&1 | Out-Null
  if ($LASTEXITCODE -eq 0) { return $true }
  $exe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
  if (-not (Get-Process "Docker Desktop" -ErrorAction SilentlyContinue) -and (Test-Path $exe)) {
    Start-Process $exe
  }
  Write-Host " waiting for Docker" -NoNewline
  $restarts = 0
  foreach ($i in 1..60) {
    Start-Sleep -Seconds 5
    $said = docker info 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0) { return $true }
    # Short of memory at login, Docker gives up and never tries again by itself.
    # Nothing can be running in it then, so starting it afresh harms nothing.
    if ($said -match "unable to start" -and $restarts -lt 2 -and (Test-Path $exe)) {
      $restarts++
      Write-Host " restarting Docker" -NoNewline
      # The old copy must be gone first: while it closes, a new one is refused.
      $old = Get-Process "Docker Desktop", "com.docker.backend", "com.docker.build" -ErrorAction SilentlyContinue
      $old | Stop-Process -Force -ErrorAction SilentlyContinue
      $old | Wait-Process -Timeout 60 -ErrorAction SilentlyContinue
      wsl --terminate docker-desktop 2>&1 | Out-Null
      Start-Sleep -Seconds 10
      Start-Process $exe
      Start-Sleep -Seconds 20
    }
    Write-Host "." -NoNewline
  }
  return $false
}

function Start-Companion($root) {
  # ARIA's window, tray icon and voice on this PC. She cannot touch the PC until
  # he switches her on in the panel. A second copy closes itself.
  Start-Process (Join-Path $root "start-companion.cmd") -WindowStyle Hidden
}

function Get-DashboardCommand($web) {
  # The built dashboard uses far less memory than the development server. Only
  # use a build that is newer than every source file.
  $id = Get-Item (Join-Path $web ".next\BUILD_ID") -ErrorAction SilentlyContinue
  if ($id) {
    $newer = Get-ChildItem (Join-Path $web "src") -Recurse -File |
      Where-Object { $_.LastWriteTime -gt $id.LastWriteTime } | Select-Object -First 1
    if (-not $newer) { return "npm run start -- -H 0.0.0.0 -p 3000" }
  }
  return "npm run dev -- -H 0.0.0.0 -p 3000"
}
