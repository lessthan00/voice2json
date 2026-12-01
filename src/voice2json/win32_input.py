"""Windows 全局热键监听、剪贴板操作与原焦点窗口光标文字注入（纯 Win32 ctypes，零第三方钩子依赖）。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
import time
from typing import Callable

IS_WIN = sys.platform == "win32"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_USER_RELOAD = 0x0400 + 101
WM_USER_STOP = 0x0400 + 102

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_RETURN = 0x0D
VK_V = 0x56
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_VK_MAP: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PGUP": 0x21,
    "PGDN": 0x22,
    "`": 0xC0,
    "~": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}
for _i in range(1, 13):
    _VK_MAP[f"F{_i}"] = 0x70 + _i - 1
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
    _VK_MAP[_ch] = ord(_ch)


def parse_hotkey(spec: str) -> tuple[int, int, str]:
    """解析热键字符串（如 'Alt+Q', 'F8', 'Ctrl+Shift+Space'）返回 (modifiers, vk, normalized_str)。"""
    raw = (spec or "").strip()
    if not raw:
        raise ValueError("快捷键不能为空")
    parts = [p.strip() for p in raw.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("无效的快捷键格式")

    mods = 0
    norm_mods: list[str] = []
    key_token = ""

    for token in parts:
        up = token.upper()
        if up in {"CTRL", "CONTROL"}:
            mods |= MOD_CONTROL
            if "Ctrl" not in norm_mods:
                norm_mods.append("Ctrl")
        elif up == "ALT":
            mods |= MOD_ALT
            if "Alt" not in norm_mods:
                norm_mods.append("Alt")
        elif up == "SHIFT":
            mods |= MOD_SHIFT
            if "Shift" not in norm_mods:
                norm_mods.append("Shift")
        elif up in {"WIN", "SUPER", "META"}:
            mods |= MOD_WIN
            if "Win" not in norm_mods:
                norm_mods.append("Win")
        else:
            key_token = up

    if not key_token or key_token not in _VK_MAP:
        raise ValueError(f"不支持的主按键: {key_token or raw}")

    vk = _VK_MAP[key_token]
    # 单字母/数字要求至少带一个修饰键，避免影响日常正常打字；F1-F12 允许单独使用
    if mods == 0 and not key_token.startswith("F"):
        raise ValueError("普通字母或空格需搭配 Alt / Ctrl / Shift 组合使用（或直接使用 F8 / F9 等功能键）")

    pretty_key = "Space" if key_token == "SPACE" else key_token
    normalized = "+".join([*norm_mods, pretty_key])
    return mods | MOD_NOREPEAT, vk, normalized


if IS_WIN:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("ki", KEYBDINPUT),
            ("mi", MOUSEINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("union", _INPUT_UNION),
        ]

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE


def get_foreground_window_info() -> tuple[int, str, int]:
    """返回当前前台窗口 (hwnd, title, pid)。"""
    if not IS_WIN:
        return 0, "", 0
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return 0, "", 0
    length = int(user32.GetWindowTextLengthW(hwnd) or 0)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, buf.value, int(pid.value)


def get_work_area() -> tuple[int, int, int, int]:
    """获取主屏幕除任务栏外的工作区 (left, top, right, bottom)。"""
    if not IS_WIN:
        return (0, 0, 1920, 1040)
    rect = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (rect.left, rect.top, rect.right, rect.bottom)
    return (0, 0, 1920, 1040)


def set_clipboard_text(text: str) -> bool:
    """将文本写入 Windows 系统剪贴板。"""
    if not IS_WIN:
        return False
    data = (text or "").encode("utf-16-le") + b"\x00\x00"
    for _ in range(5):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not hmem:
                    return False
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    return False
                try:
                    ctypes.memmove(ptr, data, len(data))
                finally:
                    kernel32.GlobalUnlock(hmem)
                user32.SetClipboardData(CF_UNICODETEXT, hmem)
                return True
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return False


def restore_window_focus(hwnd: int) -> bool:
    """把输入焦点切回触发热键时的目标软件窗口（Word / 微信 / 浏览器等）。"""
    if not IS_WIN or not hwnd or not user32.IsWindow(hwnd):
        return False
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        cur_tid = kernel32.GetCurrentThreadId()
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(0.07)
        return int(user32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


def _release_modifiers() -> None:
    if not IS_WIN:
        return
    ups: list[INPUT] = []
    for vk in (VK_MENU, VK_CONTROL, VK_SHIFT):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            ups.append(inp)
    if ups:
        arr = (INPUT * len(ups))(*ups)
        user32.SendInput(len(ups), arr, ctypes.sizeof(INPUT))
        time.sleep(0.02)


def send_unicode_text(text: str, target_hwnd: int = 0, also_copy: bool = True) -> bool:
    """将文字直接输入到原焦点窗口光标处（不破坏图片剪贴板；多行换行用 Shift+Enter 安全换行）。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if also_copy:
        set_clipboard_text(cleaned)
    if not IS_WIN:
        return False

    if target_hwnd:
        restore_window_focus(target_hwnd)
    _release_modifiers()

    inputs: list[INPUT] = []
    utf16_units = cleaned.replace("\r\n", "\n").encode("utf-16-le")
    for idx in range(0, len(utf16_units), 2):
        code = int.from_bytes(utf16_units[idx : idx + 2], "little")
        if code == 0x000A:  # \n -> Shift+Enter 防止在微信/IM 中误触发送消息
            for vk, flag in ((VK_SHIFT, 0), (VK_RETURN, 0), (VK_RETURN, KEYEVENTF_KEYUP), (VK_SHIFT, KEYEVENTF_KEYUP)):
                item = INPUT(type=INPUT_KEYBOARD)
                item.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flag, time=0, dwExtraInfo=0)
                inputs.append(item)
            continue
        down = INPUT(type=INPUT_KEYBOARD)
        down.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
        up = INPUT(type=INPUT_KEYBOARD)
        up.union.ki = KEYBDINPUT(
            wVk=0,
            wScan=code,
            dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
            time=0,
            dwExtraInfo=0,
        )
        inputs.append(down)
        inputs.append(up)

    # 分批发送避免单次缓冲溢出
    batch_size = 120
    sent_total = 0
    for start in range(0, len(inputs), batch_size):
        part = inputs[start : start + batch_size]
        arr = (INPUT * len(part))(*part)
        sent = int(user32.SendInput(len(part), arr, ctypes.sizeof(INPUT)))
        sent_total += sent
        if start + batch_size < len(inputs):
            time.sleep(0.01)
    return sent_total > 0


class GlobalHotkeyManager:
    """后台 Win32 RegisterHotKey 消息线程，支持运行中动态修改或启停快捷键。"""

    HOTKEY_ID = 0x5632

    def __init__(self, on_trigger: Callable[[int, str], None]) -> None:
        self._on_trigger = on_trigger
        self._lock = threading.Lock()
        self._enabled = False
        self._hotkey_str = "Alt+Q"
        self._last_error = ""
        self._registered = False
        self._thread: threading.Thread | None = None
        self._tid: int = 0
        self._ready = threading.Event()

    @property
    def status_dict(self) -> dict[str, object]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "hotkey": self._hotkey_str,
                "registered": self._registered,
                "error": self._last_error,
            }

    def configure(self, enabled: bool, hotkey_str: str) -> dict[str, object]:
        if not IS_WIN:
            return {"enabled": False, "hotkey": hotkey_str, "registered": False, "error": "仅支持 Windows"}
        _, _, normalized = parse_hotkey(hotkey_str)
        with self._lock:
            self._enabled = bool(enabled)
            self._hotkey_str = normalized

        if self._thread is None or not self._thread.is_alive():
            self._ready.clear()
            self._thread = threading.Thread(target=self._loop, name="v2j-hotkey", daemon=True)
            self._thread.start()
            self._ready.wait(timeout=1.5)
        else:
            self._ready.clear()
            user32.PostThreadMessageW(self._tid, WM_USER_RELOAD, 0, 0)
            self._ready.wait(timeout=1.5)
        return self.status_dict

    def stop(self) -> None:
        if IS_WIN and self._tid and self._thread and self._thread.is_alive():
            user32.PostThreadMessageW(self._tid, WM_USER_STOP, 0, 0)
            self._thread.join(timeout=1.0)
        self._thread = None
        self._tid = 0

    def _apply_registration(self) -> None:
        if self._registered:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
            self._registered = False
        with self._lock:
            want_enable = self._enabled
            hk = self._hotkey_str
        if not want_enable:
            with self._lock:
                self._last_error = ""
            return
        try:
            mods, vk, norm = parse_hotkey(hk)
            ok = bool(user32.RegisterHotKey(None, self.HOTKEY_ID, mods, vk))
            with self._lock:
                self._hotkey_str = norm
                self._registered = ok
                self._last_error = "" if ok else f"快捷键 {norm} 已被其他软件占用，请更换组合（如 F8 或 Alt+Space）"
        except Exception as exc:
            with self._lock:
                self._registered = False
                self._last_error = str(exc)

    def _loop(self) -> None:
        self._tid = int(kernel32.GetCurrentThreadId())
        msg = wintypes.MSG()
        # 强制初始化线程消息队列
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._apply_registration()
        self._ready.set()

        last_fire = 0.0
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == WM_USER_STOP:
                break
            if msg.message == WM_USER_RELOAD:
                self._apply_registration()
                self._ready.set()
                continue
            if msg.message == WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                now = time.monotonic()
                if now - last_fire < 0.28:
                    continue
                last_fire = now
                hwnd, title, pid = get_foreground_window_info()
                threading.Thread(
                    target=self._safe_fire,
                    args=(hwnd, title, pid),
                    daemon=True,
                ).start()

        if self._registered:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
            self._registered = False

    def _safe_fire(self, hwnd: int, title: str, pid: int) -> None:
        import os

        # 若当前焦点不是本进程窗口，则传入外部目标句柄；否则传 0 由上层保留上一次的外部目标句柄
        ext_hwnd = hwnd if (hwnd and pid != os.getpid()) else 0
        try:
            self._on_trigger(ext_hwnd, title if ext_hwnd else "")
        except Exception:
            pass
