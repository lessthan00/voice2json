"""WebView2 应用主窗口 + 全局语音输入置顶悬浮窗入口。"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import webview

from ..paths import app_home, asset_path, webui_assets_dir
from .api import WebAPI


def _log(message: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    line = f"{stamp} {message}\n"
    candidates = [
        Path(sys.executable).resolve().parent / "startup.log",
        app_home() / "startup.log",
        Path(os.environ.get("TEMP", ".")) / "Voice2JSON-startup.log",
    ]
    for p in candidates:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fp:
                fp.write(line)
            return
        except OSError:
            continue


def _set_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Voice2JSON.App.2")
    except Exception:
        pass


def _set_window_icon() -> None:
    if sys.platform != "win32":
        return
    try:
        time.sleep(1.5)
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "语记 Voice2JSON")
        ico = asset_path("icon.ico")
        if hwnd and ico.is_file():
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.LoadImageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            ]
            hicon = user32.LoadImageW(None, str(ico), 1, 0, 0, 0x0010 | 0x0040)
            if hicon:
                user32.SendMessageW(hwnd, 0x0080, 0, hicon)
                user32.SendMessageW(hwnd, 0x0080, 1, hicon)
    except Exception:
        pass


def _show_error(message: str) -> None:
    _log(f"ERROR {message}")
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, "Voice2JSON 启动失败", 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)


def main() -> int:
    _log("webui main start")
    _set_app_id()
    debug = os.environ.get("VOICE2JSON_DEBUG", "").lower() in {"1", "true", "yes"}
    api = WebAPI()
    assets = webui_assets_dir().resolve()
    index_uri = (assets / "index.html").as_uri()
    overlay_uri = (assets / "overlay.html").as_uri()

    window = webview.create_window(
        "语记 Voice2JSON",
        url=index_uri,
        js_api=api,
        width=1240,
        height=830,
        min_size=(1020, 700),
        background_color="#F3F5FB",
        text_select=True,
        confirm_close=False,
    )
    if window is None:
        _show_error("无法创建主窗口。")
        return 1

    overlay = webview.create_window(
        "语记 · 实时语音输入",
        url=overlay_uri,
        js_api=api,
        width=560,
        height=260,
        frameless=True,
        on_top=True,
        hidden=True,
        resizable=False,
        easy_drag=False,
        background_color="#0F172A",
        text_select=True,
    )

    api.attach(window, overlay)
    window.events.loaded += api.on_loaded
    window.events.closing += api.on_closing
    threading.Thread(target=_set_window_icon, daemon=True).start()

    try:
        webview.start(gui="edgechromium", debug=debug)
        _log("webview.start returned")
        return 0
    except Exception:
        tb = traceback.format_exc()
        _log("webview.start failed: " + tb)
        _show_error(
            "无法启动 WebView2 界面。\n\n"
            "请确认已安装 Microsoft Edge WebView2 Runtime。\n"
            "下载：https://go.microsoft.com/fwlink/p/?LinkId=2124703\n\n"
            f"详细信息：{tb}"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
