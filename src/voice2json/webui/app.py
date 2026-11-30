"""WebView2 入口。"""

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
    line = f"{time.strftime('%H:%M:%S')} {message}\n"
    candidates = [Path(sys.executable).resolve().parent / "startup.log",
                  app_home() / "startup.log",
                  Path(os.environ.get("TEMP", ".")) / "Voice2JSON-startup.log"]
    for path in candidates:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line)
            return
        except OSError:
            continue


def _set_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Voice2JSON.App.1")
    except Exception:  # noqa: BLE001
        pass


def _set_window_icon() -> None:
    if sys.platform != "win32":
        return
    time.sleep(2.0)
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
        hwnd = user32.FindWindowW(None, "语记 Voice2JSON")
        if not hwnd:
            return
        hicon = user32.LoadImageW(None, str(asset_path("icon.ico")), 1, 0, 0, 0x10 | 0x40)
        if hicon:
            user32.SendMessageW(hwnd, 0x0080, 0, hicon)
            user32.SendMessageW(hwnd, 0x0080, 1, hicon)
    except Exception:  # noqa: BLE001
        pass


def _show_error(message: str) -> None:
    _log("ERROR " + message)
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, "Voice2JSON 启动失败", 0x10)
            return
        except Exception:  # noqa: BLE001
            pass
    print(message, file=sys.stderr)


def main() -> int:
    _log("webui main start")
    _set_app_id()
    debug = os.environ.get("VOICE2JSON_DEBUG", "") in {"1", "true", "yes"}
    api = WebAPI()
    window = webview.create_window(
        "语记 Voice2JSON",
        url=(webui_assets_dir() / "index.html").resolve().as_uri(),
        js_api=api,
        width=1180,
        height=790,
        min_size=(980, 680),
        background_color="#F5F6FB",
        text_select=True,
        confirm_close=False,
    )
    if window is None:
        _show_error("无法创建窗口。")
        return 1
    api.attach(window)
    window.events.loaded += api.on_loaded
    window.events.closing += api.on_closing
    threading.Thread(target=_set_window_icon, daemon=True).start()
    try:
        webview.start(gui="edgechromium", debug=debug)
        _log("webview.start returned")
    except Exception as exc:  # noqa: BLE001
        _log("webview.start failed: " + traceback.format_exc())
        _show_error(
            "无法启动 WebView2 界面。\n\n"
            "请确认已安装 Microsoft Edge WebView2 Runtime。\n"
            "下载：https://go.microsoft.com/fwlink/p/?LinkId=2124703\n\n"
            f"详细信息：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
