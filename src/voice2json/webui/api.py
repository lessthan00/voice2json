"""WebView2 桥接层：JS 轮询事件，后台线程只写队列。"""

from __future__ import annotations

import json
import os
import queue
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import webview

from .. import __version__
from ..audio import format_duration, is_supported, probe_duration, safe_stem
from ..document import build_document, to_srt, to_txt, write_json
from ..download import DownloadCancelled
from ..engine import CancelledError, Transcriber
from ..ffmpeg_setup import ensure_ffmpeg
from ..models import MODELS, ModelStore, default_model_key
from ..paths import app_home, default_output_dir, models_dir, pick_output_dir
from ..queue_order import sort_entries


def _settings_path() -> Path:
    return app_home() / "settings.json"


def _defaults() -> dict[str, Any]:
    return {
        "model": default_model_key(),
        "formats": ["json"],
        "output_dir": "",
        "threads": max(1, min(4, (os.cpu_count() or 4) // 2)),
        "punct": True,
        "open_after": False,
    }


def load_settings() -> dict[str, Any]:
    data = _defaults()
    try:
        raw = json.loads(_settings_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data.update({k: raw[k] for k in data if k in raw})
    except (OSError, ValueError):
        pass
    if data.get("model") not in MODELS:
        data["model"] = default_model_key()
    formats = [f for f in data.get("formats", []) if f in {"json", "txt", "srt"}]
    if "json" not in formats:
        formats.insert(0, "json")
    data["formats"] = formats
    try:
        data["threads"] = max(1, min(16, int(data["threads"])))
    except (TypeError, ValueError):
        data["threads"] = _defaults()["threads"]
    data["punct"] = bool(data.get("punct", True))
    data["open_after"] = bool(data.get("open_after", False))
    return data


def save_settings(data: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    current.update({k: data[k] for k in current if k in data})
    if current["model"] not in MODELS:
        current["model"] = default_model_key()
    formats = [f for f in current.get("formats", []) if f in {"json", "txt", "srt"}]
    if "json" not in formats:
        formats.insert(0, "json")
    current["formats"] = formats
    try:
        current["threads"] = max(1, min(16, int(current["threads"])))
    except (TypeError, ValueError):
        current["threads"] = _defaults()["threads"]
    try:
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass
    return current


class WebAPI:
    def __init__(self) -> None:
        self._window = None
        self._lock = threading.RLock()
        self._events: queue.Queue[dict] = queue.Queue()
        self._files: list[dict] = []
        self._settings = load_settings()
        self._store = ModelStore()
        self._store._serializable = False
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._dl_thread: threading.Thread | None = None
        self._dl_cancel = threading.Event()
        self._dl_kind = ""
        self._last_output = ""

    # ------------------------------ 基础
    def attach(self, window) -> None:
        self._window = window
        try:
            window._serializable = False
        except Exception:  # noqa: BLE001
            pass

    def _emit(self, event_type: str, **payload: Any) -> None:
        event = {"type": event_type, "time": time.strftime("%H:%M:%S")}
        for key, value in payload.items():
            if isinstance(value, Path):
                value = str(value)
            event[key] = value
        self._events.put(event)

    def _log(self, message: str) -> None:
        self._emit("log", message=message)

    def poll(self) -> list[dict]:
        events = []
        while len(events) < 400:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                break
        return events

    # ------------------------------ 初始化
    def bootstrap(self) -> dict:
        from ..audio import find_ffmpeg

        models = [
            {
                "key": spec.key,
                "title": spec.title,
                "description": spec.description,
                "approx_mb": spec.approx_mb,
                "recommended": spec.recommended,
                "ready": self._store.is_model_ready(spec.key),
            }
            for spec in MODELS.values()
        ]
        return {
            "version": __version__,
            "home": str(app_home()),
            "models_dir": str(models_dir()),
            "settings": self._settings,
            "models": models,
            "files": self._public_files(),
            "ffmpeg_ready": bool(find_ffmpeg()),
            "ffmpeg_path": find_ffmpeg() or "",
            "default_output": self._settings.get("output_dir", ""),
        }

    def _public_files(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._files]

    # ------------------------------ 文件
    def _add_entries(self, paths: list[str]) -> list[dict]:
        with self._lock:
            known = {item["path"].lower() for item in self._files}
            added = 0
            for raw in paths:
                try:
                    path = Path(raw).expanduser()
                    if path.is_dir():
                        children = sorted(p for p in path.rglob("*")
                                          if p.is_file() and is_supported(p))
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
                    duration = probe_duration(child) or 0.0
                    self._files.append({
                        "path": str(child.resolve()),
                        "name": child.name,
                        "duration": round(duration, 2),
                        "duration_text": format_duration(duration) if duration else "—",
                    })
                    added += 1
            if not (self._worker and self._worker.is_alive()):
                sort_entries(self._files)
            result = [dict(item) for item in self._files]
        if added:
            self._log(f"已添加 {added} 个文件。")
            self._emit("files_updated", files=result)
        return result

    def pick_files(self) -> dict:
        types = ("音视频文件 (*.mp3;*.m4a;*.wav;*.flac;*.aac;*.ogg;*.opus;*.wma;*.amr;"
                 "*.mp4;*.mkv;*.mov;*.avi;*.webm)", "所有文件 (*.*)")
        try:
            selected = self._window.create_file_dialog(
                webview.FileDialog.OPEN, allow_multiple=True, file_types=types)
        except Exception as exc:  # noqa: BLE001
            self._log(f"打开文件对话框失败：{exc}")
            return {"files": self._public_files()}
        return {"files": self._add_entries(list(selected or []))}

    def pick_folder(self) -> dict:
        try:
            selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        except Exception as exc:  # noqa: BLE001
            self._log(f"打开文件夹对话框失败：{exc}")
            return {"files": self._public_files()}
        return {"files": self._add_entries(list(selected or []))}

    def add_paths(self, paths: list[str]) -> dict:
        return {"files": self._add_entries([str(p) for p in (paths or [])])}

    def remove_file(self, path: str) -> dict:
        with self._lock:
            self._files = [item for item in self._files if item["path"] != path]
            files = [dict(item) for item in self._files]
        self._emit("files_updated", files=files)
        return {"files": files}

    def clear_files(self) -> dict:
        with self._lock:
            self._files.clear()
        self._emit("files_updated", files=[])
        return {"files": []}

    # ------------------------------ 设置
    def save_settings(self, data: dict) -> dict:
        self._settings = save_settings(dict(data or {}))
        return self._settings

    def choose_output_dir(self) -> str:
        try:
            selected = self._window.create_file_dialog(
                webview.FileDialog.FOLDER, directory=self._settings["output_dir"])
        except Exception:  # noqa: BLE001
            return self._settings["output_dir"]
        if selected:
            self._settings["output_dir"] = str(selected[0])
            self._settings = save_settings(self._settings)
        return self._settings["output_dir"]

    # ------------------------------ 转写
    def start(self) -> dict:
        if self._worker and self._worker.is_alive():
            return {"status": "running"}
        if not self._files:
            return {"status": "empty"}
        if self._dl_thread and self._dl_thread.is_alive():
            return {"status": "downloading"}
        from ..audio import find_ffmpeg
        if not find_ffmpeg():
            return {"status": "need_ffmpeg"}

        missing = self._store.missing(self._settings["model"])
        if missing:
            return {"status": "need_model", "model": self._settings["model"]}

        output_setting = str(self._settings.get("output_dir") or "").strip()
        output = None
        if output_setting:
            preferred = Path(output_setting)
            output = pick_output_dir(preferred)
            if output.resolve() != preferred.resolve():
                self._log(f"输出目录不可写，已自动切换到：{output}")
                self._settings["output_dir"] = str(output)
        # 空字符串表示“与源文件同目录”

        self._settings = save_settings(self._settings)
        sort_entries(self._files)
        self._emit("files_updated", files=self._public_files())
        self._log("已按音频时长从短到长排序。")
        self._last_output = str(output) if output else ""
        self._cancel.clear()
        self._worker = threading.Thread(target=self._run_batch, daemon=True)
        self._worker.start()
        return {"status": "started", "output_dir": str(output) if output else "与源文件同目录"}

    def cancel(self) -> dict:
        self._cancel.set()
        return {"status": "cancelling"}

    def _run_batch(self) -> None:
        started = time.monotonic()
        ok = failed = 0
        jobs = list(self._files)
        formats = set(self._settings.get("formats", ["json"]))
        base_output = str(self._settings.get("output_dir") or "").strip()
        fallback_logged: set[str] = set()
        self._emit("batch_started", total=len(jobs))
        try:
            transcriber = Transcriber(
                model_key=self._settings["model"],
                num_threads=int(self._settings.get("threads", 0)),
                enable_punct=bool(self._settings.get("punct", True)),
                log=self._log,
            )
            transcriber.load()
        except Exception as exc:  # noqa: BLE001
            message = f"模型加载失败：{exc}"
            self._log(message)
            for index in range(len(jobs)):
                self._emit("file_failed", index=index, error=message)
            self._emit("batch_done", ok=0, failed=len(jobs),
                       seconds=round(time.monotonic() - started, 1), output_dir=base_output)
            return

        used: dict[str, int] = {}
        for index, item in enumerate(jobs):
            if self._cancel.is_set():
                failed += 1
                self._emit("file_failed", index=index, error="已取消")
                continue
            path = Path(item["path"])
            self._emit("file_started", index=index, name=path.name)
            try:
                result = transcriber.transcribe(
                    path,
                    progress=lambda pct, stage, i=index: self._emit(
                        "progress", index=i, pct=round(pct, 1), stage=stage),
                    cancel=self._cancel,
                )
                doc = build_document(result, path)
                stem = safe_stem(path)
                if stem in used:
                    used[stem] += 1
                    stem = f"{stem}_{used[stem]}"
                else:
                    used[stem] = 1
                preferred = Path(base_output) if base_output else path.parent
                target = pick_output_dir(preferred)
                if target.resolve() != preferred.resolve() and str(target) not in fallback_logged:
                    fallback_logged.add(str(target))
                    msg = f"目录不可写：{preferred}，已自动改存到 {target}"
                    self._log(msg)
                    self._settings["output_dir"] = str(target)
                    self._settings = save_settings(self._settings)
                    self._emit("output_fallback", path=str(target), message=msg)
                    self._emit("output_dir_changed", path=str(target))
                self._last_output = str(target)
                json_path = write_json(doc, target / f"{stem}.json")
                if "txt" in formats:
                    (target / f"{stem}.txt").write_text(to_txt(result.segments), encoding="utf-8")
                if "srt" in formats:
                    (target / f"{stem}.srt").write_text(to_srt(result.segments), encoding="utf-8")
                ok += 1
                self._emit("file_done", index=index, json_path=str(json_path),
                           text=doc["text"][:4000], stats=doc["stats"],
                           output_dir=str(target))
                self._log(f"完成 {path.name}：{len(result.segments)} 段，"
                          f"{result.character_count} 字，耗时 {result.elapsed_sec:.1f}s")
            except CancelledError:
                failed += 1
                self._emit("file_failed", index=index, error="已取消")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                message = f"{type(exc).__name__}: {exc}"
                self._emit("file_failed", index=index, error=message)
                self._log(f"失败 {path.name}：{message}")
        self._emit("batch_done", ok=ok, failed=failed,
                   seconds=round(time.monotonic() - started, 1),
                   output_dir=self._last_output or base_output)

    # ------------------------------ 下载
    def _download_worker(self, kind: str, model_key: str = "") -> None:
        try:
            if kind == "model":
                self._store.install(
                    model_key,
                    progress=lambda done, total, name: self._emit(
                        "download_progress", kind="model", done=done, total=total, name=name),
                    cancel=self._dl_cancel, log=self._log)
            else:
                ensure_ffmpeg(
                    progress=lambda done, total, name: self._emit(
                        "download_progress", kind="ffmpeg", done=done, total=total, name=name),
                    cancel=self._dl_cancel, log=self._log)
            self._emit("download_done", kind=kind)
        except DownloadCancelled:
            self._emit("download_failed", kind=kind, error="已取消下载")
        except Exception as exc:  # noqa: BLE001
            self._emit("download_failed", kind=kind, error=str(exc))
        finally:
            self._dl_kind = ""

    def _begin_download(self, kind: str, model_key: str = "") -> dict:
        if self._dl_thread and self._dl_thread.is_alive():
            return {"status": "busy"}
        self._dl_cancel.clear()
        self._dl_kind = kind
        self._dl_thread = threading.Thread(
            target=self._download_worker, args=(kind, model_key), daemon=True)
        self._dl_thread.start()
        return {"status": "started", "kind": kind}

    def download_model(self) -> dict:
        return self._begin_download("model", self._settings["model"])

    def download_ffmpeg(self) -> dict:
        return self._begin_download("ffmpeg")

    def cancel_download(self) -> dict:
        self._dl_cancel.set()
        return {"status": "cancelling"}

    # ------------------------------ 预览/打开
    def read_preview(self, path: str) -> str:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            return f"无法读取：{exc}"
        return text if len(text) <= 600_000 else text[:600_000] + "\n\n…（已截断）"

    def open_path(self, path: str) -> dict:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
            return {"status": "ok"}
        except OSError as exc:
            return {"status": "error", "message": str(exc)}

    def open_output(self) -> dict:
        target = getattr(self, "_last_output", "") or str(self._settings.get("output_dir") or "").strip()
        if not target and self._files:
            target = str(Path(self._files[0]["path"]).parent)
        return self.open_path(target or str(Path.home()))

    def app_info(self) -> dict:
        return {
            "version": __version__,
            "home": str(app_home()),
            "models_dir": str(models_dir()),
            "output_dir": self._settings["output_dir"],
            "ffmpeg_sources": ["清华 PyPI", "阿里云 PyPI", "中科大 PyPI", "PyPI 官方"],
            "model_sources": ["hf-mirror.com", "huggingface.co"],
        }

    # ------------------------------ 拖拽/关闭
    def on_loaded(self) -> None:
        self._log("界面已加载。")
        threading.Thread(target=self._register_drop, daemon=True).start()

    def _register_drop(self) -> None:
        try:
            from webview.dom import DOMEventHandler

            body = self._window.dom.body
            body.events.drop += DOMEventHandler(self._on_drop, prevent_default=True)
            self._log("拖拽上传已就绪。")
        except Exception as exc:  # noqa: BLE001
            self._log(f"拖拽初始化失败（可用按钮添加）：{exc}")

    @staticmethod
    def _get(obj, key, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    def _on_drop(self, event) -> None:
        try:
            transfer = self._get(event, "dataTransfer", {})
            files = self._get(transfer, "files", []) or []
            paths = []
            for file in files:
                path = self._get(file, "pywebviewFullPath") or self._get(file, "path")
                if path:
                    paths.append(path)
            if paths:
                self._add_entries(paths)
        except Exception as exc:  # noqa: BLE001
            self._log(f"拖拽处理失败：{exc}")

    def on_closing(self) -> bool:
        self._cancel.set()
        self._dl_cancel.set()
        return True
