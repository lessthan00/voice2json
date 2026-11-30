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

Write-Host "==> [1/5] Unit tests" -ForegroundColor Cyan
if (-not $SkipTests) {
    & $Python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Tests failed" }
}

Write-Host "==> [2/5] Prepare FFmpeg" -ForegroundColor Cyan
$Ffmpeg = Join-Path $Root "vendor\ffmpeg.exe"
if (-not (Test-Path $Ffmpeg)) {
    & $Python (Join-Path $Root "tools\fetch_ffmpeg.py")
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Ffmpeg)) { throw "FFmpeg download failed" }
}
Write-Host ("   ffmpeg: {0:N1} MB" -f ((Get-Item $Ffmpeg).Length / 1MB))

Write-Host "==> [3/5] PyInstaller" -ForegroundColor Cyan
& $Python -c "import shutil; [shutil.rmtree(p, ignore_errors=True) for p in ('build', 'dist')]"
& $Python -m PyInstaller --noconfirm --clean (Join-Path $Root "packaging\voice2json.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "==> [4/5] Bundle docs" -ForegroundColor Cyan
$Dist = Join-Path $Root "dist\Voice2JSON"
Copy-Item (Join-Path $Root "README.md") $Dist -Force
Copy-Item (Join-Path $Root "LICENSE") $Dist -Force
$Migration = Join-Path $Root "docs\MIGRATION.md"
if (Test-Path $Migration) { Copy-Item $Migration $Dist -Force }
Get-ChildItem (Join-Path $Root "docs") -Filter "*.txt" -ErrorAction SilentlyContinue |
    ForEach-Object { Copy-Item $_.FullName $Dist -Force }

$PyVersion = & $Python -c "import platform; print(platform.python_version())"
$BuildInfo = @(
    "Voice2JSON 1.0.0",
    "Build time : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "Python     : $PyVersion",
    "Layout     : onedir, bundled ffmpeg"
) -join "`r`n"
Set-Content -Path (Join-Path $Dist "BUILD_INFO.txt") -Value $BuildInfo -Encoding UTF8

$SizeMb = ((Get-ChildItem $Dist -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
Write-Host ("==> [5/5] Done: {0} ({1:N0} MB)" -f $Dist, $SizeMb) -ForegroundColor Green

if (-not $NoZip) {
    $ZipOut = Join-Path $Root "dist\Voice2JSON-1.0.0-win64.zip"
    Write-Host "Zipping release..."
    & $Python (Join-Path $Root "tools\make_zip.py") $Dist $ZipOut
    if ($LASTEXITCODE -ne 0) { throw "Zip failed" }
}
