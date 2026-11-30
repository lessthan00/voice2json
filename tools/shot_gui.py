import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voice2json.gui.main_window import MainWindow
from voice2json.gui.theme import apply_theme

app = QApplication([])
apply_theme(app)
w = MainWindow()
w.resize(1180, 820)
w.show()

def grab():
    out = Path(__file__).resolve().parents[1] / "docs" / "screens" / "home.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    w.grab().save(str(out))
    print("saved", out)
    app.quit()

QTimer.singleShot(1800, grab)
app.exec()
