"""PyInstaller 入口：GUI（WebView2 双窗）/ CLI / --selftest。"""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from pathlib import Path

CLI_COMMANDS = frozenset({"transcribe", "t", "models", "doctor", "--help", "-h", "--version"})


def _prepare_frozen_runtime() -> None:
    """打包态：让 .NET（pythonnet）找到 python3XX.dll。

    PyInstaller 6 的 onedir 布局把 python312.dll 收进了 `_internal/`，而 pythonnet
    通过 LoadLibrary 的默认搜索顺序（exe 目录 + PATH）查找 Python DLL，不会搜索
    `_internal/`，于是弹出“找不到指定模块 python312.dll”（WinError 126）。

    这里显式设置 PYTHONNET_PYDLL，并把打包目录并入 PATH 兜底其他原生依赖。
    必须在导入 webview / pythonnet 之前调用。
    """
    if not getattr(sys, "frozen", False):
        return

    base = Path(getattr(sys, "_MEIPASS", "") or Path(sys.executable).parent)
    path = os.environ.get("PATH", "")
    if str(base) not in path.split(os.pathsep):
        os.environ["PATH"] = f"{base}{os.pathsep}{path}" if path else str(base)

    dll = base / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    if dll.is_file():
        os.environ.setdefault("PYTHONNET_PYDLL", str(dll))


def _crashes(text: str) -> None:
    try:
        p = Path(sys.executable).resolve().parent / "crash.log"
        p.write_text(text, encoding="utf-8")
    except OSError:
        pass


def _attach_console() -> None:
    if sys.platform != "win32":
        return
    # 若标准输出已被父进程通过管道重定向（如 PowerShell 捕获输出），直接配置编码即可，不要覆盖为 CONOUT$
    if sys.stdout is not None and hasattr(sys.stdout, "fileno"):
        try:
            if sys.stdout.fileno() >= 0:
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
                if sys.stderr is not None:
                    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
                return
        except Exception:
            pass
    try:
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
    except Exception:
        pass


def _selftest(argv: list[str]) -> int:
    try:
        idx = argv.index("--selftest")
        audio_in = Path(argv[idx + 1])
        json_out = Path(argv[idx + 2])
    except (ValueError, IndexError):
        return 2

    try:
        from voice2json.document import build_document, write_json
        from voice2json.engine import Transcriber

        tr = Transcriber()
        res = tr.transcribe(audio_in)
        doc = build_document(res, audio_in)
        write_json(doc, json_out)
        return 0 if doc.get("text", "").strip() else 3
    except Exception:
        try:
            json_out.parent.mkdir(parents=True, exist_ok=True)
            json_out.with_suffix(".error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        return 1


def main() -> int:
    _prepare_frozen_runtime()
    if len(sys.argv) > 1 and "--selftest" in sys.argv:
        return _selftest(sys.argv)
    if len(sys.argv) > 1 and sys.argv[1] in CLI_COMMANDS:
        _attach_console()
        from voice2json.cli import main as cli_main

        return cli_main(sys.argv[1:])

    from voice2json.webui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        _crashes(traceback.format_exc())
        raise
