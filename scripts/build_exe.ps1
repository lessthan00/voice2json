param(
    [switch]$SkipTests,
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Python venv not found: $Python. Run 'uv venv --python 3.12 .venv' first."
}

Write-Host "==> [1/4] Unit tests" -ForegroundColor Cyan
if (-not $SkipTests) {
    & $Python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Tests failed" }
}

Write-Host "==> [2/4] PyInstaller (WebView2 UI)" -ForegroundColor Cyan
& $Python -c "import shutil; [shutil.rmtree(p, ignore_errors=True) for p in ('build', 'dist')]"
& $Python -m PyInstaller --noconfirm --clean (Join-Path $Root "packaging\voice2json.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "==> [3/4] Bundle docs" -ForegroundColor Cyan
$Dist = Join-Path $Root "dist\Voice2JSON"
Copy-Item (Join-Path $Root "README.md") $Dist -Force
Copy-Item (Join-Path $Root "LICENSE") $Dist -Force
Copy-Item (Join-Path $Root "docs") $Dist -Recurse -Force
Copy-Item (Join-Path $Root "schema") $Dist -Recurse -Force
$Guide = Join-Path $Root "docs\USER_GUIDE.txt"
if (Test-Path $Guide) { Copy-Item $Guide $Dist -Force }
Copy-Item (Join-Path $Root "packaging\Voice2JSON.exe.config") $Dist -Force

$PyVersion = & $Python -c "import platform; print(platform.python_version())"
$BuildInfo = @(
    "Voice2JSON 2.1.0",
    "Build time : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "Python     : $PyVersion",
    "Layout     : onedir + WebView2 Dual-Window UI + WASAPI Realtime ASR + Speaker A/B/C/D"
) -join "`r`n"
Set-Content -Path (Join-Path $Dist "BUILD_INFO.txt") -Value $BuildInfo -Encoding UTF8

$SizeMb = ((Get-ChildItem $Dist -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
Write-Host ("==> [4/4] Done: {0} ({1:N0} MB)" -f $Dist, $SizeMb) -ForegroundColor Green

if (-not $NoZip) {
    $ZipOut = Join-Path $Root "dist\Voice2JSON-2.1.0-win64.zip"
    Write-Host "Zipping release..."
    & $Python (Join-Path $Root "tools\make_zip.py") $Dist $ZipOut
    if ($LASTEXITCODE -ne 0) { throw "Zip failed" }
}
