"""PyInstaller 入口：GUI（WebView2）/ CLI / --selftest。"""

from __future__ import annotations

import ctypes
import sys
import traceback
from pathlib import Path

CLI_COMMANDS = {"transcribe", "t", "models", "doctor", "--version", "--help", "-h"}


def _crashes(text: str) -> None:
    try:
        base = Path(sys.executable).resolve().parent
        (base / "crash.log").write_text(text, encoding="utf-8")
    except OSError:
        pass


def _attach_console() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.kernel32.AttachConsole(-1)
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    except Exception:  # noqa: BLE001
        pass


def _selftest(argv: list[str]) -> int:
    try:
        index = argv.index("--selftest")
        audio = Path(argv[index + 1])
        output = Path(argv[index + 2])
    except (ValueError, IndexError):
        return 2
    try:
        from voice2json.document import build_document, write_json
        from voice2json.engine import Transcriber

        result = Transcriber().transcribe(audio)
        doc = build_document(result, audio)
        write_json(doc, output)
        return 0 if doc["text"].strip() else 3
    except Exception:  # noqa: BLE001
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.with_suffix(".error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        return 1


def main() -> int:
    argv = sys.argv[1:]
    if "--selftest" in argv:
        return _selftest(argv)
    if argv and argv[0] in CLI_COMMANDS:
        _attach_console()
        from voice2json.cli import main as cli_main

        return cli_main(argv)

    from voice2json.webui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        _crashes(traceback.format_exc())
        raise
