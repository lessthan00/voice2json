param(
    [string]$Makensis = "C:\Program Files (x86)\NSIS\makensis.exe"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path $Makensis)) {
    throw "NSIS not found: $Makensis. Install NSIS 3.x first."
}
if (-not (Test-Path (Join-Path $Root "dist\Voice2JSON\Voice2JSON.exe"))) {
    throw "dist\Voice2JSON not found. Run scripts\build_exe.ps1 first."
}

Write-Host "==> Building installer (NSIS)..." -ForegroundColor Cyan
& $Makensis /V2 (Join-Path $Root "installer\voice2json.nsi")
if ($LASTEXITCODE -ne 0) { throw "makensis failed" }

$Setup = Join-Path $Root "dist\Voice2JSON-1.3.4-Setup.exe"
if (-not (Test-Path $Setup)) { throw "Setup.exe not produced" }
$SizeMb = (Get-Item $Setup).Length / 1MB
Write-Host ("==> Done: {0} ({1:N1} MB)" -f $Setup, $SizeMb) -ForegroundColor Green
