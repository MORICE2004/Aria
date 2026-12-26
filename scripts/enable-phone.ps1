# Opens ARIA's phone line: calls to your Twilio number reach her on this PC.
#
#   .\scripts\enable-phone.ps1         set it up, or change the code or number
#   .\scripts\enable-phone.ps1 -Off    close the line
#
# This puts ONE small program on the public internet (port 8010, through Tailscale
# Funnel). The dashboard and the API are not behind it. See docs/ARIA_CALLS_AND_WHATSAPP.md.
param([switch]$Off)
$ErrorActionPreference = 'Stop'
$envFile = Join-Path (Split-Path $PSScriptRoot -Parent) '.env'

function Set-EnvValue($name, $value) {
  $lines = @([IO.File]::ReadAllLines($envFile) | Where-Object { $_ -notmatch "^$name=" }) + "$name=$value"
  [IO.File]::WriteAllLines($envFile, $lines)      # UTF-8 without a mark at the start
}

function Read-Secret($question) {
  $typed = Read-Host $question -AsSecureString
  [Net.NetworkCredential]::new('', $typed).Password.Trim()
}

function Restart-Api {
  # Its window starts it again by itself, with the new settings.
  Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -like '*uvicorn src.main:app*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if (-not (Get-Command tailscale -ErrorAction SilentlyContinue)) {
  Write-Host 'Tailscale is not installed on this PC.' -ForegroundColor Red; exit 1
}
if ($Off) {
  tailscale funnel --https=443 off
  Set-EnvValue 'PHONE_PUBLIC_URL' ''
  Set-EnvValue 'PHONE_CALLERS' ''
  Set-EnvValue 'PHONE_CODE' ''
  Set-EnvValue 'TWILIO_AUTH_TOKEN' ''
  Restart-Api
  Write-Host 'The phone line is closed. The number itself still costs money until you release it in Twilio.' -ForegroundColor Green
  exit 0
}

$status = tailscale status --json | ConvertFrom-Json
if ($status.BackendState -ne 'Running') {
  Write-Host 'Tailscale is not connected. Open it and sign in first.' -ForegroundColor Red; exit 1
}
# Whatever is on 443 becomes public, so it must be the phone line or nothing.
$served = (tailscale serve status --json | ConvertFrom-Json).Web
if ($served) {
  $on443 = $served.PSObject.Properties | Where-Object { $_.Name -like '*:443' }
  if ($on443 -and (($on443.Value | ConvertTo-Json -Depth 8) -notlike '*127.0.0.1:8010*')) {
    Write-Host 'Something else already uses port 443 in Tailscale. Nothing was changed.' -ForegroundColor Red; exit 1
  }
}

$token = Read-Secret 'Twilio Auth Token (hidden while you paste)'
if ($token -notmatch '^[0-9a-fA-F]{32}$') { Write-Host 'That is not an Auth Token: it has 32 letters and digits.' -ForegroundColor Red; exit 1 }
$callers = (Read-Host 'Your own phone number with country code, such as +49170...') -replace '[^\d+,]', ''
if ($callers -notmatch '^\+\d{8,15}(,\+\d{8,15})*$') { Write-Host 'Write it with + and the country code.' -ForegroundColor Red; exit 1 }
$code = Read-Secret 'A code of 6 to 12 digits that you will type when you call (hidden)'
if ($code -notmatch '^\d{6,12}$' -or @($code.ToCharArray() | Select-Object -Unique).Count -lt 3) {
  Write-Host 'Use 6 to 12 digits, and not nearly all the same.' -ForegroundColor Red; exit 1
}

$address = "https://$($status.Self.DNSName.TrimEnd('.'))"
tailscale funnel --bg --https=443 http://127.0.0.1:8010
if ($LASTEXITCODE -ne 0) { Write-Host 'Tailscale did not open the line. Its reason is above.' -ForegroundColor Red; exit 1 }

Set-EnvValue 'TWILIO_AUTH_TOKEN' $token
Set-EnvValue 'PHONE_CALLERS' $callers
Set-EnvValue 'PHONE_CODE' $code
Set-EnvValue 'PHONE_PUBLIC_URL' $address
Restart-Api

Write-Host ''
Write-Host '  The line is open. In Twilio: your number > Voice > A call comes in > Webhook, HTTP POST:' -ForegroundColor Green
Write-Host "      $address/incoming" -ForegroundColor Cyan
Write-Host '  Then call the number. ARIA takes about 20 seconds to restart first.'
