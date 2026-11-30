param(
    [string]$Exe = "dist\Voice2JSON\Voice2JSON.exe",
    [string]$Out = "docs\screens\exe.png"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$env:VOICE2JSON_HOME = $Root

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class V2JDpi {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[V2JDpi]::SetProcessDPIAware() | Out-Null
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class V2JWin32 {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@

$proc = Start-Process -FilePath (Join-Path $Root $Exe) -PassThru
$handle = [IntPtr]::Zero
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    $proc.Refresh()
    if ($proc.HasExited) { throw "Voice2JSON exited early with code $($proc.ExitCode)" }
    if ($proc.MainWindowHandle -ne 0) { $handle = $proc.MainWindowHandle; break }
}
if ($handle -eq [IntPtr]::Zero) { throw "Main window not found" }

[V2JWin32]::SetForegroundWindow($handle) | Out-Null
Start-Sleep -Seconds 1

$rect = New-Object V2JWin32+RECT
[V2JWin32]::GetWindowRect($handle, [ref]$rect) | Out-Null
$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top

$bitmap = New-Object System.Drawing.Bitmap($width, $height)
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$graphics.CopyFromScreen($rect.Left, $rect.Top, 0, 0, $bitmap.Size)
$outPath = Join-Path $Root $Out
$bitmap.Save($outPath, [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose()
$bitmap.Dispose()

$version = (Get-Item (Join-Path $Root $Exe)).VersionInfo
Write-Output ("window={0}x{1} file_version={2} product={3}" -f $width, $height, $version.FileVersion, $version.ProductName)
Write-Output ("screenshot=" + $outPath)
Stop-Process -Id $proc.Id -Force
