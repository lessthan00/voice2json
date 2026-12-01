param(
    [switch]$SkipTests,
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# 版本号唯一来源：pyproject.toml（避免 zip/安装包/BUILD_INFO 各处手写漂移）
$VersionLine = Select-String -Path (Join-Path $Root "pyproject.toml") -Pattern '^version = "([0-9]+\.[0-9]+\.[0-9]+)"' | Select-Object -First 1
if (-not $VersionLine) { throw "pyproject.toml 中找不到 version" }
$Version = $VersionLine.Matches[0].Groups[1].Value
Write-Host "==> Version: $Version" -ForegroundColor Cyan

# 同步生成 exe 版本资源，保证文件属性与安装包版本一致
$Parts = @($Version.Split('.')) + @('0', '0', '0')
$VerTuple = "({0}, {1}, {2}, {3})" -f [int]$Parts[0], [int]$Parts[1], [int]$Parts[2], [int]$Parts[3]
$VersionInfo = @"
# -*- coding: utf-8 -*-
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=$VerTuple,
    prodvers=$VerTuple,
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [
          StringStruct('CompanyName', 'wsy'),
          StringStruct('FileDescription', 'Voice2JSON 本地中文实时语音转文字'),
          StringStruct('FileVersion', '$Version.0'),
          StringStruct('InternalName', 'Voice2JSON'),
          StringStruct('LegalCopyright', 'MIT License'),
          StringStruct('OriginalFilename', 'Voice2JSON.exe'),
          StringStruct('ProductName', 'Voice2JSON'),
          StringStruct('ProductVersion', '$Version.0')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [0x0804, 1200])])
  ]
)
"@
Set-Content -Path (Join-Path $Root "packaging\version_info.txt") -Value $VersionInfo -Encoding UTF8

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
    "Voice2JSON $Version",
    "Build time : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "Python     : $PyVersion",
    "Layout     : onedir + WebView2 Dual-Window UI + WASAPI Realtime ASR + Speaker A/B/C/D + Multi-ONNX Models"
) -join "`r`n"
Set-Content -Path (Join-Path $Dist "BUILD_INFO.txt") -Value $BuildInfo -Encoding UTF8

$SizeMb = ((Get-ChildItem $Dist -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
Write-Host ("==> [4/4] Done: {0} ({1:N0} MB)" -f $Dist, $SizeMb) -ForegroundColor Green

if (-not $NoZip) {
    $ZipOut = Join-Path $Root "dist\Voice2JSON-$Version-win64.zip"
    Write-Host "Zipping release..."
    & $Python (Join-Path $Root "tools\make_zip.py") $Dist $ZipOut
    if ($LASTEXITCODE -ne 0) { throw "Zip failed" }
}
