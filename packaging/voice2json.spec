# -*- mode: python ; coding: utf-8 -*-
"""PyWebView2 单目录打包。"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

datas, binaries, hiddenimports = collect_all("sherpa_onnx")
hiddenimports += collect_submodules("voice2json")

for package in ("pyaudiowpatch", "webview", "pythonnet", "clr_loader"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h

hiddenimports += [
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
]

datas += [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "src" / "voice2json" / "webui" / "assets"), "webui/assets"),
    (str(ROOT / "README.md"), "."),
    (str(ROOT / "LICENSE"), "."),
]

a = Analysis(
    [str(ROOT / "packaging" / "entry_gui.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6", "shiboken6", "tkinter", "matplotlib", "scipy", "pandas", "PIL"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="Voice2JSON",
    debug=False, strip=False, upx=False, console=False,
    icon=str(ROOT / "assets" / "icon.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Voice2JSON")
