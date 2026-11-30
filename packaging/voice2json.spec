# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：单目录、GUI + CLI 一体的 Voice2JSON.exe。

构建：
    .venv\\Scripts\\python.exe -m PyInstaller --noconfirm --clean packaging\\voice2json.spec
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

datas, binaries, hiddenimports = collect_all("sherpa_onnx")
hiddenimports += collect_submodules("voice2json")

datas += [(str(ROOT / "assets"), "assets")]
datas += [(str(ROOT / "README.md"), "."), (str(ROOT / "LICENSE"), ".")]

ffmpeg = ROOT / "vendor" / "ffmpeg.exe"
if not ffmpeg.exists():
    raise SystemExit(
        "缺少 vendor/ffmpeg.exe，请先运行 scripts/build_exe.ps1 自动下载精简版 FFmpeg。")
binaries += [(str(ffmpeg), ".")]

a = Analysis(
    [str(ROOT / "packaging" / "entry_gui.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "scipy",
        "pandas",
        "PIL",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQuick3D",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtDesigner",
        "PySide6.QtTest",
        "PySide6.QtBluetooth",
        "PySide6.QtNetworkAuth",
        "PySide6.QtSerialPort",
        "PySide6.QtSql",
        "PySide6.QtHelp",
        "PySide6.QtRemoteObjects",
        "PySide6.QtSensors",
        "PySide6.QtSpatialAudio",
        "PySide6.QtStateMachine",
        "PySide6.QtTextToSpeech",
        "PySide6.QtWebChannel",
        "PySide6.QtWebSockets",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Voice2JSON",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "icon.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Voice2JSON",
)
