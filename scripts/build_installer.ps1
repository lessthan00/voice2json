param(
    [string]$Makensis = "C:\Program Files (x86)\NSIS\makensis.exe"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# 版本号唯一来源：pyproject.toml
$VersionLine = Select-String -Path (Join-Path $Root "pyproject.toml") -Pattern '^version = "([0-9]+\.[0-9]+\.[0-9]+)"' | Select-Object -First 1
if (-not $VersionLine) { throw "pyproject.toml 中找不到 version" }
$Version = $VersionLine.Matches[0].Groups[1].Value

if (-not (Test-Path $Makensis)) {
    throw "NSIS not found: $Makensis. Install NSIS 3.x first."
}
if (-not (Test-Path (Join-Path $Root "dist\Voice2JSON\Voice2JSON.exe"))) {
    throw "dist\Voice2JSON not found. Run scripts\build_exe.ps1 first."
}

Write-Host "==> Building installer (NSIS) $Version..." -ForegroundColor Cyan
& $Makensis /V2 "/DAPP_VERSION=$Version" (Join-Path $Root "installer\voice2json.nsi")
if ($LASTEXITCODE -ne 0) { throw "makensis failed" }

$Setup = Join-Path $Root "dist\Voice2JSON-$Version-Setup.exe"
if (-not (Test-Path $Setup)) { throw "Setup.exe not produced: $Setup" }
$SizeMb = (Get-Item $Setup).Length / 1MB
Write-Host ("==> Done: {0} ({1:N1} MB)" -f $Setup, $SizeMb) -ForegroundColor Green
