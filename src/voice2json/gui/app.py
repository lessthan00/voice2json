"""图形界面入口（python -m voice2json.gui.app / voice2json-gui）。"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from ..paths import asset_path
from .main_window import MainWindow
from .theme import apply_theme


def main() -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Voice2JSON.App.1")
        except Exception:  # noqa: BLE001
            pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Voice2JSON")
    app.setOrganizationName("Voice2JSON")
    app.setApplicationDisplayName("语记 Voice2JSON")
    app.setFont(QFont("Microsoft YaHei UI", 10))

    icon = QIcon(str(asset_path("icon.ico")))
    if not icon.isNull():
        app.setWindowIcon(icon)

    apply_theme(app)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
