"""主窗口：文件队列、设置、进度与预览。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..audio import AUDIO_EXTENSIONS, format_duration, is_supported, probe_duration
from ..download import human_size, human_speed
from ..models import MODELS, ModelStore, default_model_key
from ..paths import asset_path, default_output_dir, models_dir
from .theme import ACCENT, DANGER, MUTED, SUCCESS
from .worker import DownloadWorker, TranscribeWorker

APP_TITLE = "语记 Voice2JSON · 本地语音转文字"


class DropArea(QFrame):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DropArea")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(8)
        layout.addStretch()

        icon = QLabel()
        pix = QPixmap(str(asset_path("icon_256.png")))
        if not pix.isNull():
            icon.setPixmap(pix.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon)

        title = QLabel("把音频 / 视频拖到这里")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#111827;")
        layout.addWidget(title)

        hint = QLabel("支持 mp3 · m4a · wav · flac · mp4 · mov 等，可批量添加")
        hint.setObjectName("Hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

        button = QPushButton("选择文件")
        button.setObjectName("Ghost")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(self.clicked.emit)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button)
        row.addStretch()
        layout.addSpacing(8)
        layout.addLayout(row)
        layout.addStretch()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class DownloadDialog(QDialog):
    """首次使用的模型下载窗口。"""

    def __init__(self, model_key: str, parent=None):
        super().__init__(parent)
        self.model_key = model_key
        self.setWindowTitle("下载模型")
        self.setModal(True)
        self.setFixedWidth(500)
        self._done = False
        self._canceling = False
        self._last_bytes = 0
        self._last_time = time.monotonic()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title = QLabel(f"正在下载：{MODELS[model_key].title}")
        title.setStyleSheet("font-size:15px;font-weight:600;")
        layout.addWidget(title)

        self.detail = QLabel("准备中…")
        self.detail.setObjectName("Hint")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(10)
        layout.addWidget(self.bar)

        row = QHBoxLayout()
        self.speed_label = QLabel("")
        self.speed_label.setObjectName("Hint")
        row.addWidget(self.speed_label)
        row.addStretch()
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self._on_cancel)
        row.addWidget(self.cancel_btn)
        layout.addLayout(row)

        self.worker = DownloadWorker(model_key, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.log_message.connect(self._on_log)
        self.worker.finished_ok.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        QTimer.singleShot(80, self.worker.start)

    def _on_progress(self, done: int, total: int, name: str) -> None:
        now = time.monotonic()
        elapsed = max(now - self._last_time, 1e-6)
        speed = (done - self._last_bytes) / elapsed if done >= self._last_bytes else 0
        self._last_bytes, self._last_time = done, now
        self.bar.setValue(int(done / total * 1000) if total else 0)
        self.detail.setText(f"正在下载 {name}")
        if total:
            self.speed_label.setText(
                f"{human_size(done)} / {human_size(total)} · {human_speed(speed)}")
        else:
            self.speed_label.setText(human_size(done))

    def _on_log(self, message: str) -> None:
        if message and not self._canceling:
            self.detail.setText(message)

    def _on_finished(self) -> None:
        self._done = True
        self.worker.wait(3000)
        super().accept()

    def _on_failed(self, message: str) -> None:
        self._done = True
        self.worker.wait(3000)
        if "取消" in message:
            super().reject()
            return
        QMessageBox.critical(self, "下载失败", message)
        super().reject()

    def _on_cancel(self) -> None:
        if self._canceling:
            return
        self._canceling = True
        self.cancel_btn.setEnabled(False)
        self.detail.setText("正在取消下载…")
        self.worker.cancel()

    def reject(self) -> None:  # noqa: D401
        if self._done:
            super().reject()
            return
        self._on_cancel()

    def closeEvent(self, event):  # noqa: N802
        if self._done:
            event.accept()
        else:
            event.ignore()
            self.reject()


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("Root")
        self.setWindowTitle(APP_TITLE)
        self.resize(1180, 820)
        self.setMinimumSize(980, 700)
        self.setWindowIcon(QIcon(str(asset_path("icon_256.png"))))
        self.setAcceptDrops(True)

        self.settings = QSettings("Voice2JSON", "Voice2JSON")
        self.files: list[Path] = []
        self.file_durations: list[float] = []
        self.row_bars: list[QProgressBar] = []
        self.row_status: list[QTableWidgetItem] = []
        self.row_outputs: list[str] = []
        self.worker: TranscribeWorker | None = None

        self._build_ui()
        self._load_settings()
        self._refresh_model_hint()
        self._update_queue_ui()
        self._bind_shortcuts()
        self.log(f"Voice2JSON {__version__} 已启动。模型目录：{models_dir()}")

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        root.addLayout(self._build_header())

        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(14)
        left.addWidget(self._build_queue_card(), 1)
        body.addLayout(left, 1)
        body.addWidget(self._build_settings_card())
        root.addLayout(body, 1)
        root.addWidget(self._build_bottom_card())

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(12)

        icon = QLabel()
        pix = QPixmap(str(asset_path("icon_256.png")))
        if not pix.isNull():
            icon.setPixmap(pix.scaled(46, 46, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))
        header.addWidget(icon)

        titles = QVBoxLayout()
        titles.setSpacing(1)
        title = QLabel("语记 Voice2JSON")
        title.setObjectName("Title")
        subtitle = QLabel("本地离线 · 中文转写 · 输出 AI 友好的 JSON")
        subtitle.setObjectName("Subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch()

        badge = QLabel("全程离线 · 不上传")
        badge.setObjectName("Hint")
        badge.setStyleSheet(
            "color:#0F766E;background:#ECFDF5;border:1px solid #CCFBF1;"
            "border-radius:10px;padding:4px 10px;font-size:12px;")
        header.addWidget(badge)
        version = QLabel(f"v{__version__}")
        version.setObjectName("Hint")
        header.addWidget(version)
        return header

    def _build_queue_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(10)

        row = QHBoxLayout()
        title = QLabel("文件队列")
        title.setObjectName("SectionTitle")
        row.addWidget(title)
        self.queue_count = QLabel("0 个文件")
        self.queue_count.setObjectName("Hint")
        row.addWidget(self.queue_count)
        row.addStretch()

        self.add_file_btn = QPushButton("添加文件")
        self.add_file_btn.clicked.connect(self._add_files)
        self.add_folder_btn = QPushButton("添加文件夹")
        self.add_folder_btn.clicked.connect(self._add_folder)
        self.clear_btn = QPushButton("清空")
        self.clear_btn.clicked.connect(self._clear_queue)
        for btn in (self.add_file_btn, self.add_folder_btn, self.clear_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(btn)
        layout.addLayout(row)

        self.stack = QStackedWidget()
        self.drop_area = DropArea()
        self.drop_area.clicked.connect(self._add_files)
        self.stack.addWidget(self.drop_area)
        self.stack.addWidget(self._build_table())
        layout.addWidget(self.stack, 1)
        return card

    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, 4)
        table.setObjectName("QueueTable")
        table.setHorizontalHeaderLabels(["文件", "时长", "状态", "进度"])
        for col in range(4):
            header_item = table.horizontalHeaderItem(col)
            align = (Qt.AlignmentFlag.AlignLeft if col == 0 else Qt.AlignmentFlag.AlignHCenter)
            header_item.setTextAlignment(int(align | Qt.AlignmentFlag.AlignVCenter))
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(44)
        table.setShowGrid(False)
        table.setFrameShape(QFrame.Shape.NoFrame)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 78), (2, 104), (3, 150)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(col, width)
        table.doubleClicked.connect(self._open_selected_output)
        self.table = table
        return table

    def _build_settings_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        card.setFixedWidth(340)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(9)

        title = QLabel("转写设置")
        title.setObjectName("SectionTitle")
        layout.addWidget(title)

        layout.addWidget(self._label("识别模型"))
        self.model_combo = QComboBox()
        for spec in MODELS.values():
            text = spec.title + ("（推荐）" if spec.recommended else "")
            self.model_combo.addItem(text, spec.key)
        self.model_combo.currentIndexChanged.connect(self._refresh_model_hint)
        layout.addWidget(self.model_combo)

        self.model_hint = QLabel("")
        self.model_hint.setObjectName("Hint")
        self.model_hint.setWordWrap(True)
        layout.addWidget(self.model_hint)

        self.download_btn = QPushButton("下载 / 更新模型")
        self.download_btn.setObjectName("Link")
        self.download_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_btn.clicked.connect(self._download_model)
        layout.addWidget(self.download_btn, 0, Qt.AlignmentFlag.AlignLeft)

        layout.addWidget(self._separator())
        layout.addWidget(self._label("输出格式"))
        formats = QHBoxLayout()
        self.cb_json = QCheckBox("JSON")
        self.cb_txt = QCheckBox("TXT")
        self.cb_srt = QCheckBox("SRT")
        self.cb_json.setChecked(True)
        for cb in (self.cb_json, self.cb_txt, self.cb_srt):
            formats.addWidget(cb)
        formats.addStretch()
        layout.addLayout(formats)

        layout.addWidget(self._label("输出目录"))
        out_row = QHBoxLayout()
        out_row.setSpacing(6)
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("默认：桌面\\Voice2JSON 转写结果")
        self.browse_btn = QPushButton("…")
        self.browse_btn.setFixedWidth(38)
        self.browse_btn.clicked.connect(self._browse_output)
        out_row.addWidget(self.output_edit, 1)
        out_row.addWidget(self.browse_btn)
        layout.addLayout(out_row)

        layout.addWidget(self._separator())

        thread_row = QHBoxLayout()
        thread_row.addWidget(self._label("CPU 线程"))
        thread_row.addStretch()
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 16)
        self.threads_spin.setFixedWidth(112)
        self.threads_spin.setSuffix(" 线程")
        thread_row.addWidget(self.threads_spin)
        layout.addLayout(thread_row)

        self.punct_cb = QCheckBox("标点恢复（推荐）")
        self.punct_cb.setChecked(True)
        layout.addWidget(self.punct_cb)

        self.open_after_cb = QCheckBox("完成后打开输出目录")
        layout.addWidget(self.open_after_cb)

        layout.addStretch()

        self.start_btn = QPushButton("开始转写")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setMinimumHeight(46)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self._start)
        layout.addWidget(self.start_btn)

        self.cancel_btn = QPushButton("取消当前任务")
        self.cancel_btn.setObjectName("Danger")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel)
        layout.addWidget(self.cancel_btn)

        return card

    def _build_bottom_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        card.setFixedHeight(236)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)

        status_row = QHBoxLayout()
        self.overall_bar = QProgressBar()
        self.overall_bar.setRange(0, 1000)
        self.overall_bar.setValue(0)
        self.overall_bar.setTextVisible(False)
        self.overall_bar.setFixedHeight(8)
        status_row.addWidget(self.overall_bar, 1)
        self.status_label = QLabel("就绪")
        self.status_label.setObjectName("Hint")
        self.status_label.setMinimumWidth(260)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self.status_label)
        layout.addLayout(status_row)

        self.tabs = QTabWidget()
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.preview_view = QPlainTextEdit()
        self.preview_view.setReadOnly(True)
        self.preview_view.setPlaceholderText("完成一个文件后，这里会显示它的 JSON 内容")
        self.tabs.addTab(self.log_view, "运行日志")
        self.tabs.addTab(self.preview_view, "JSON 预览")
        layout.addWidget(self.tabs, 1)
        return card

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-weight:600;color:#374151;font-size:12px;")
        return label

    @staticmethod
    def _separator() -> QFrame:
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#EDEFF5;border:none;")
        return line

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence.StandardKey.Open, self, self._add_files)
        QShortcut(QKeySequence("Ctrl+Return"), self, self._start)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self._start)
        QShortcut(QKeySequence.StandardKey.Delete, self, self._remove_selected)

    # --------------------------------------------------------------- 文件队列
    def _add_files(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        pattern = " ".join(f"*{ext}" for ext in sorted(AUDIO_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择音频或视频文件", str(Path.home()),
            f"音视频文件 ({pattern});;所有文件 (*.*)")
        if files:
            self._add_paths([Path(f) for f in files])

    def _add_folder(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        folder = QFileDialog.getExistingDirectory(self, "选择文件夹", str(Path.home()))
        if folder:
            self._add_paths([Path(folder)])

    def _add_paths(self, paths: list[Path]) -> None:
        known = {str(p.resolve()).lower() for p in self.files}
        added = 0
        for path in paths:
            try:
                path = path.expanduser()
                if path.is_dir():
                    children = sorted(p for p in path.rglob("*") if p.is_file() and is_supported(p))
                elif path.is_file() and is_supported(path):
                    children = [path]
                else:
                    continue
            except OSError:
                continue
            for child in children:
                key = str(child.resolve()).lower()
                if key in known:
                    continue
                known.add(key)
                self._append_row(child)
                added += 1
        if added:
            self.log(f"已添加 {added} 个文件。")
            self._update_queue_ui()

    def _append_row(self, path: Path) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)

        name_item = QTableWidgetItem(path.name)
        name_item.setToolTip(str(path))
        name_item.setData(Qt.ItemDataRole.UserRole, str(path))
        self.table.setItem(row, 0, name_item)

        duration = probe_duration(path) or 0.0
        duration_item = QTableWidgetItem(format_duration(duration) if duration else "—")
        duration_item.setForeground(Qt.GlobalColor.gray)
        self.table.setItem(row, 1, duration_item)

        status_item = QTableWidgetItem("等待")
        status_item.setForeground(Qt.GlobalColor.gray)
        self.table.setItem(row, 2, status_item)

        bar = QProgressBar()
        bar.setRange(0, 1000)
        bar.setValue(0)
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        holder = QWidget()
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(10, 0, 10, 0)
        holder_layout.addWidget(bar)
        self.table.setCellWidget(row, 3, holder)

        self.files.append(path)
        self.file_durations.append(duration)
        self.row_bars.append(bar)
        self.row_status.append(status_item)
        self.row_outputs.append("")

    def _remove_selected(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            if 0 <= row < len(self.files):
                self.table.removeRow(row)
                for collection in (self.files, self.file_durations, self.row_bars,
                                   self.row_status, self.row_outputs):
                    collection.pop(row)
        if rows:
            self._update_queue_ui()

    def _clear_queue(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.files.clear()
        self.file_durations.clear()
        self.row_bars.clear()
        self.row_status.clear()
        self.row_outputs.clear()
        self.table.setRowCount(0)
        self.preview_view.clear()
        self.overall_bar.setValue(0)
        self.status_label.setText("就绪")
        self._update_queue_ui()

    def _update_queue_ui(self) -> None:
        count = len(self.files)
        total = sum(self.file_durations)
        if count:
            self.queue_count.setText(f"{count} 个文件 · {format_duration(total)}")
            self.stack.setCurrentIndex(1)
        else:
            self.queue_count.setText("0 个文件")
            self.stack.setCurrentIndex(0)
        running = bool(self.worker and self.worker.isRunning())
        self.start_btn.setEnabled(count > 0 and not running)
        self.clear_btn.setEnabled(count > 0 and not running)

    def _set_row_status(self, row: int, text: str, color: str = MUTED) -> None:
        if row < len(self.row_status):
            item = self.row_status[row]
            item.setText(text)
            from PySide6.QtGui import QColor  # 局部导入，避免顶部杂乱
            item.setForeground(QColor(color))

    # ------------------------------------------------------------------ 设置
    def _load_settings(self) -> None:
        model = str(self.settings.value("model", default_model_key()))
        index = self.model_combo.findData(model)
        self.model_combo.setCurrentIndex(index if index >= 0 else 0)

        formats = str(self.settings.value("formats", "json")).split(",")
        self.cb_json.setChecked("json" in formats)
        self.cb_txt.setChecked("txt" in formats)
        self.cb_srt.setChecked("srt" in formats)
        if not any((self.cb_json.isChecked(), self.cb_txt.isChecked(), self.cb_srt.isChecked())):
            self.cb_json.setChecked(True)

        self.output_edit.setText(str(self.settings.value("output_dir", str(default_output_dir()))))
        self.output_edit.setCursorPosition(0)

        default_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
        try:
            threads = int(self.settings.value("threads", default_threads))
        except (TypeError, ValueError):
            threads = default_threads
        self.threads_spin.setValue(max(1, min(16, threads)))
        self.punct_cb.setChecked(self.settings.value("punct", True, type=bool))
        self.open_after_cb.setChecked(self.settings.value("open_after", False, type=bool))

    def _save_settings(self) -> None:
        self.settings.setValue("model", self.model_combo.currentData())
        self.settings.setValue("formats", ",".join(self._selected_formats()))
        self.settings.setValue("output_dir", self.output_edit.text().strip())
        self.settings.setValue("threads", self.threads_spin.value())
        self.settings.setValue("punct", self.punct_cb.isChecked())
        self.settings.setValue("open_after", self.open_after_cb.isChecked())

    def _selected_formats(self) -> list[str]:
        formats = []
        if self.cb_json.isChecked():
            formats.append("json")
        if self.cb_txt.isChecked():
            formats.append("txt")
        if self.cb_srt.isChecked():
            formats.append("srt")
        return formats or ["json"]

    def _refresh_model_hint(self) -> None:
        key = self.model_combo.currentData()
        spec = MODELS.get(key)
        if not spec:
            return
        store = ModelStore()
        missing = store.missing(key)
        ready = not missing
        if ready:
            self.model_hint.setText(
                f'<span style="color:#6B7280">{spec.description}</span><br>'
                f'<span style="color:{SUCCESS}">✓ 模型已就绪</span>')
            self.model_hint.setStyleSheet("font-size:12px;")
        else:
            self.model_hint.setText(
                f'<span style="color:#6B7280">{spec.description}</span><br>'
                f'<span style="color:#B45309">首次使用需下载约 {spec.approx_mb}MB'
                f'（含标点与 VAD 约 540MB）</span>')
            self.model_hint.setStyleSheet("font-size:12px;")

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "选择输出目录", self.output_edit.text() or str(default_output_dir()))
        if folder:
            self.output_edit.setText(folder)
            self.output_edit.setCursorPosition(0)

    def _download_model(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        key = self.model_combo.currentData()
        dialog = DownloadDialog(key, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.log("模型下载完成。")
            self._refresh_model_hint()
            QMessageBox.information(self, "完成", "模型已就绪，可以开始转写了。")
        elif dialog._canceling:
            self.log("已取消模型下载。")
        self._refresh_model_hint()

    # ---------------------------------------------------------------- 转写流程
    def _ensure_model(self, key: str) -> bool:
        store = ModelStore()
        missing = store.missing(key)
        if not missing:
            return True
        spec = MODELS[key]
        answer = QMessageBox.question(
            self, "需要下载模型",
            f"“{spec.title}”尚未下载。\n\n"
            f"首次使用需要下载识别模型、标点模型和 VAD，共约 540MB。\n"
            f"下载目录：{store.root}\n\n现在开始下载吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        dialog = DownloadDialog(key, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        if store.missing(key):
            QMessageBox.warning(self, "模型不完整", "模型文件仍不完整，请重试下载。")
            return False
        return True

    def _start(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        if not self.files:
            QMessageBox.information(self, "没有文件", "请先添加音频或视频文件。")
            return

        formats = set(self._selected_formats())
        if "json" not in formats:
            formats.add("json")
            self.cb_json.setChecked(True)

        output_text = self.output_edit.text().strip()
        output_dir = Path(output_text) if output_text else default_output_dir()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "输出目录不可用", str(exc))
            return
        self.output_edit.setText(str(output_dir))
        self.output_edit.setCursorPosition(0)
        self.output_edit.setToolTip(str(output_dir))

        model_key = self.model_combo.currentData()
        if not self._ensure_model(model_key):
            self.status_label.setText("等待下载模型")
            return

        self._save_settings()
        for i, bar in enumerate(self.row_bars):
            bar.setValue(0)
            bar.setStyleSheet("")
            self._set_row_status(i, "等待", MUTED)
            self.row_outputs[i] = ""
        self.preview_view.clear()
        self.overall_bar.setValue(0)
        self.status_label.setText("正在加载模型…")
        self.log(f"开始转写 {len(self.files)} 个文件，模型 {MODELS[model_key].title}，"
                 f"输出到 {output_dir}")

        self.worker = TranscribeWorker(
            jobs=list(self.files),
            output_dir=output_dir,
            model_key=model_key,
            formats=formats,
            threads=self.threads_spin.value(),
            punct=self.punct_cb.isChecked(),
        )
        self.worker.log_message.connect(self.log)
        self.worker.file_started.connect(self._on_file_started)
        self.worker.file_progress.connect(self._on_file_progress)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.file_failed.connect(self._on_file_failed)
        self.worker.batch_finished.connect(self._on_batch_finished)
        self._set_running(True)
        self.worker.start()

    def _cancel(self) -> None:
        if not self.worker:
            return
        self.worker.cancel()
        self.cancel_btn.setEnabled(False)
        self.status_label.setText("正在取消…")

    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running and bool(self.files))
        self.cancel_btn.setVisible(running)
        self.cancel_btn.setEnabled(running)
        for widget in (self.add_file_btn, self.add_folder_btn, self.clear_btn,
                       self.model_combo, self.download_btn, self.cb_json, self.cb_txt,
                       self.cb_srt, self.output_edit, self.browse_btn, self.threads_spin,
                       self.punct_cb, self.open_after_cb):
            widget.setEnabled(not running)

    def _on_file_started(self, index: int, duration: float) -> None:
        name = self.files[index].name if index < len(self.files) else ""
        self._set_row_status(index, "识别中", ACCENT)
        if index < len(self.row_bars):
            self.row_bars[index].setValue(0)
        self.status_label.setText(f"正在识别：{name}")
        self.log(f"[{index + 1}/{len(self.files)}] 开始 {name}")

    def _on_file_progress(self, index: int, pct: float, stage: str) -> None:
        if index < len(self.row_bars):
            self.row_bars[index].setValue(int(max(0.0, min(100.0, pct)) * 10))
        self._set_row_status(index, f"{pct:.0f}%", ACCENT)
        total = max(len(self.files), 1)
        self.overall_bar.setValue(int((index + pct / 100.0) / total * 1000))
        self.status_label.setText(stage)

    def _on_file_done(self, index: int, doc: dict, json_path: str) -> None:
        if index < len(self.row_bars):
            self.row_bars[index].setValue(1000)
            self.row_bars[index].setStyleSheet(
                "QProgressBar::chunk{background:%s;border-radius:4px;}" % SUCCESS)
        self._set_row_status(index, "完成", SUCCESS)
        if index < len(self.row_outputs):
            self.row_outputs[index] = json_path
        self.preview_view.setPlainText(self._preview_text(doc))
        total = max(len(self.files), 1)
        self.overall_bar.setValue(int((index + 1) / total * 1000))
        self.status_label.setText(f"已完成 {index + 1}/{len(self.files)}")

    def _on_file_failed(self, index: int, message: str) -> None:
        if index < len(self.row_bars):
            self.row_bars[index].setStyleSheet(
                "QProgressBar::chunk{background:%s;border-radius:4px;}" % DANGER)
        self._set_row_status(index, "失败", DANGER)
        if index < len(self.row_status):
            self.row_status[index].setToolTip(message)
        self.status_label.setText(f"失败：{message[:60]}")
        self.log(f"失败（第 {index + 1} 个）：{message}")

    def _on_batch_finished(self, ok: int, failed: int, seconds: float) -> None:
        self._set_running(False)
        self._update_queue_ui()
        self.overall_bar.setValue(1000)
        self.status_label.setText(f"完成：成功 {ok} 个 · 失败 {failed} 个 · 用时 {seconds:.1f}s")
        self.log(f"批处理结束：成功 {ok} 个，失败 {failed} 个，用时 {seconds:.1f}s。")
        if ok and self.open_after_cb.isChecked():
            self._open_output_dir()

    def _preview_text(self, doc: dict) -> str:
        text = json.dumps(doc, ensure_ascii=False, indent=2)
        if len(text) > 400_000:
            text = text[:400_000] + "\n\n…（预览已截断，完整内容见 JSON 文件）"
        return text

    def _open_selected_output(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self.row_outputs) and self.row_outputs[row]:
            self._reveal(Path(self.row_outputs[row]))

    def _open_output_dir(self) -> None:
        target = Path(self.output_edit.text().strip() or default_output_dir())
        if target.exists():
            self._reveal(target)

    @staticmethod
    def _reveal(path: Path) -> None:
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError:
            pass

    # ------------------------------------------------------------------ 其它
    def log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {message}")

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = Path(url.toLocalFile())
                if path.is_dir() or is_supported(path):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):  # noqa: N802
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
        self._add_paths(paths)
        event.acceptProposedAction()

    def closeEvent(self, event):  # noqa: N802
        if self.worker and self.worker.isRunning():
            answer = QMessageBox.question(
                self, "正在转写", "当前任务尚未完成，确定退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.worker.cancel()
            self.worker.wait(4000)
        self._save_settings()
        event.accept()
