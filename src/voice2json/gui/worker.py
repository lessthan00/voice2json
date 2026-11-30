"""后台线程：批量转写、模型下载。"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..audio import probe_duration, safe_stem
from ..document import build_document, to_srt, to_txt, write_json
from ..download import DownloadCancelled
from ..engine import CancelledError, Transcriber
from ..models import ModelStore


class TranscribeWorker(QThread):
    log_message = Signal(str)
    file_started = Signal(int, float)
    file_progress = Signal(int, float, str)
    file_done = Signal(int, dict, str)
    file_failed = Signal(int, str)
    batch_finished = Signal(int, int, float)  # ok, failed, seconds

    def __init__(self, jobs: list[Path], output_dir: Path, model_key: str,
                 formats: set[str], threads: int, punct: bool, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.output_dir = output_dir
        self.model_key = model_key
        self.formats = formats
        self.threads = threads
        self.punct = punct
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        started = time.monotonic()
        ok = 0
        failed = 0
        try:
            transcriber = Transcriber(
                model_key=self.model_key,
                num_threads=self.threads,
                enable_punct=self.punct,
                log=self.log_message.emit,
            )
            transcriber.load()
        except Exception as exc:  # noqa: BLE001
            self.log_message.emit(f"模型加载失败：{exc}")
            for i in range(len(self.jobs)):
                self.file_failed.emit(i, str(exc))
            self.batch_finished.emit(0, len(self.jobs), time.monotonic() - started)
            return

        used_stems: dict[str, int] = {}
        for index, path in enumerate(self.jobs):
            if self._cancel.is_set():
                self.file_failed.emit(index, "已取消")
                failed += 1
                continue
            self.file_started.emit(index, probe_duration(path) or 0.0)
            try:
                result = transcriber.transcribe(
                    path,
                    progress=lambda pct, stage, i=index: self.file_progress.emit(i, pct, stage),
                    cancel=self._cancel,
                )
                doc = build_document(result, path)
                stem = safe_stem(path)
                if stem in used_stems:
                    used_stems[stem] += 1
                    stem = f"{stem}_{used_stems[stem]}"
                else:
                    used_stems[stem] = 1
                self.output_dir.mkdir(parents=True, exist_ok=True)
                json_path = write_json(doc, self.output_dir / f"{stem}.json")
                if "txt" in self.formats:
                    (self.output_dir / f"{stem}.txt").write_text(
                        to_txt(result.segments), encoding="utf-8")
                if "srt" in self.formats:
                    (self.output_dir / f"{stem}.srt").write_text(
                        to_srt(result.segments), encoding="utf-8")
                ok += 1
                self.file_done.emit(index, doc, str(json_path))
                self.log_message.emit(
                    f"完成 {path.name}：{len(result.segments)} 段，"
                    f"{result.character_count} 字，耗时 {result.elapsed_sec:.1f}s"
                )
            except CancelledError:
                self.file_failed.emit(index, "已取消")
                failed += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                message = f"{type(exc).__name__}: {exc}"
                self.file_failed.emit(index, message)
                self.log_message.emit(f"失败 {path.name}：{message}")

        self.batch_finished.emit(ok, failed, time.monotonic() - started)


class DownloadWorker(QThread):
    progress = Signal(int, int, str)
    log_message = Signal(str)
    finished_ok = Signal()
    failed = Signal(str)

    def __init__(self, model_key: str, parent=None):
        super().__init__(parent)
        self.model_key = model_key
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        store = ModelStore()
        try:
            store.install(
                self.model_key,
                progress=lambda done, total, name: self.progress.emit(done, total, name),
                cancel=self._cancel,
                log=self.log_message.emit,
            )
            self.finished_ok.emit()
        except DownloadCancelled:
            self.failed.emit("已取消下载")
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
