# Lets your phone call ARIA from anywhere, over your own private Tailscale network.
#
#   .\scripts\enable-calls.ps1         turn it on
#   .\scripts\enable-calls.ps1 -Off    turn it off
#
# A phone only opens its microphone for a secure (https) address, so Tailscale
# puts one in front of ARIA. Only devices signed in to YOUR Tailscale account can
# open it, and ARIA still asks for your password. Nothing is on the public internet,
# but the NAME of this PC on Tailscale is written in the public list of web
# certificates, as it is for every https address.
param([switch]$Off)
$ErrorActionPreference = 'Stop'

if (-not (Get-Command tailscale -ErrorAction SilentlyContinue)) {
  Write-Host 'Tailscale is not installed on this PC.' -ForegroundColor Red; exit 1
}
$status = tailscale status --json | ConvertFrom-Json
if ($status.BackendState -ne 'Running') {
  Write-Host 'Tailscale is not connected. Open it and sign in first.' -ForegroundColor Red; exit 1
}

# 8444 is the dashboard and 8443 is the API behind it (see apps/web/src/lib/api.ts).
# Never 443: enable-phone.ps1 opens that one to the public internet for the phone line.
foreach ($pair in @(@(8444, 3000), @(8443, 8000))) {
  $port, $local = $pair
  if ($Off) { tailscale serve --https=$port off }
  else { tailscale serve --bg --https=$port "http://127.0.0.1:$local" | Out-Null }
  if ($LASTEXITCODE -ne 0) { Write-Host "Tailscale refused port $port. Its reason is above." -ForegroundColor Red; exit 1 }
}
if ($Off) { Write-Host 'Calls from your phone are off.' -ForegroundColor Green; exit 0 }

$address = "https://$($status.Self.DNSName.TrimEnd('.')):8444/call"
Write-Host ''
Write-Host '  Calls are on. On your phone:' -ForegroundColor Green
Write-Host '   1. Install Tailscale and sign in with the same account as this PC.'
Write-Host '   2. Open this address (or scan it at http://localhost:3000/connect):'
Write-Host "      $address" -ForegroundColor Cyan
