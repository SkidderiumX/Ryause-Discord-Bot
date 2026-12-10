# Creates the virtualenv on first run, then starts the bot.
# Usage: .\run.ps1            start the bot
#        .\run.ps1 -Check     validate .env and exit
param(
    [switch]$Check
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtualenv..." -ForegroundColor Cyan
    python -m venv .venv
}

& ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($Check) {
    & ".venv\Scripts\python.exe" -m ryause_bot --check
} else {
    & ".venv\Scripts\python.exe" -m ryause_bot
}
exit $LASTEXITCODE
