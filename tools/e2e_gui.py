"""GUI 端到端自测：添加文件 → 开始 → 等完成 → 截图退出。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice2json.gui.main_window import MainWindow  # noqa: E402
from voice2json.gui.theme import apply_theme  # noqa: E402

app = QApplication([])
apply_theme(app)
window = MainWindow()
window.resize(1180, 820)
window.show()

window.output_edit.setText(str(ROOT / "outputs" / "gui-test"))
window._add_paths([ROOT / "tests" / "fixtures" / "zh.wav"])


def finish() -> None:
    out = ROOT / "docs" / "screens" / "done.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    window.grab().save(str(out))
    print("status:", window.status_label.text())
    print("json:", window.row_outputs[0] if window.row_outputs else "")
    print("exists:", Path(window.row_outputs[0]).exists() if window.row_outputs else False)
    app.quit()


def on_finished(ok: int, failed: int, seconds: float) -> None:
    print(f"batch finished ok={ok} failed={failed} {seconds:.2f}s")
    QTimer.singleShot(400, finish)


QTimer.singleShot(200, window._start)
# _start 内会创建 worker；等它出现后再连信号（只连一次）
poll = QTimer()
poll.setInterval(100)
state = {"connected": False}


def check_worker() -> None:
    if window.worker and not state["connected"]:
        window.worker.batch_finished.connect(on_finished)
        state["connected"] = True
        poll.stop()


poll.timeout.connect(check_worker)
poll.start()

QTimer.singleShot(120_000, app.quit)
raise SystemExit(app.exec())
