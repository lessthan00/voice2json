"""WebView2 桥接层：统一支撑「实时语音转写与边录边改」、「全局快捷键语音输入」及「文件批量转写」。"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

import webview

from .. import __version__
from ..audio import find_ffmpeg, format_duration, is_supported, probe_duration, safe_stem
from ..document import apply_edited_segments, build_document, to_srt, to_txt, write_json
from ..download import DownloadCancelled
from ..engine import SHARED_ENGINE_CACHE, CancelledError, ModelMissingError
from ..ffmpeg_setup import ensure_ffmpeg
from ..live_audio import list_audio_devices
from ..live_session import LiveTranscriptionSession
from ..models import MODELS, ModelStore, default_model_key
from ..paths import app_home, models_dir, pick_output_dir, recordings_dir
from ..queue_order import sort_entries
from ..win32_input import (
    GlobalHotkeyManager,
    get_work_area,
    parse_hotkey,
    send_unicode_text,
    set_clipboard_text,
)


def _settings_path() -> Path:
    return app_home() / "settings.json"


def _defaults() -> dict[str, Any]:
    cpu = os.cpu_count() or 4
    return {
        "model": default_model_key(),
        "formats": ["json", "txt"],
        "output_dir": "",
        "threads": max(1, min(4, cpu // 2)),
        "punct": True,
        "open_after": False,
        # 实时转写与音频采集设置
        "live_source": "mic",  # mic | loopback | both
        "mic_device_id": -1,
        "loopback_device_id": -1,
        "live_save_wav": True,
        "custom_terms_text": "",
        "recent_speakers": [],
        # 全局热键语音输入设置
        "hotkey_enabled": True,
        "hotkey": "Alt+Q",
        "hotkey_mode": "edit_confirm",  # edit_confirm（预览可改后上屏）| direct（说完直输）
        "hotkey_source": "mic",  # mic | loopback | both
    }


def parse_custom_terms(raw_text: str) -> dict[str, str]:
    """解析 '错词=正确词' 或 '错词->正确词' 词表。"""
    mapping: dict[str, str] = {}
    for line in str(raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        for sep in ("->", "→", "=", "＝"):
            if sep in s:
                left, right = s.split(sep, 1)
                if left.strip():
                    mapping[left.strip()] = right.strip()
                break
    return mapping


def load_settings() -> dict[str, Any]:
    cfg = _defaults()
    p = _settings_path()
    try:
        if p.is_file():
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
    except (OSError, ValueError):
        pass

    if cfg.get("model") not in MODELS:
        cfg["model"] = default_model_key()
    valid_fmts = {"json", "txt", "srt"}
    fmts = [f for f in (cfg.get("formats") or []) if f in valid_fmts]
    if not fmts:
        fmts = ["json"]
    cfg["formats"] = fmts
    try:
        cfg["threads"] = max(1, min(16, int(cfg.get("threads") or 4)))
    except (TypeError, ValueError):
        cfg["threads"] = 4
    cfg["punct"] = bool(cfg.get("punct", True))
    cfg["open_after"] = bool(cfg.get("open_after", False))
    if cfg.get("live_source") not in {"mic", "loopback", "both"}:
        cfg["live_source"] = "mic"
    if cfg.get("hotkey_source") not in {"mic", "loopback", "both"}:
        cfg["hotkey_source"] = "mic"
    if cfg.get("hotkey_mode") not in {"edit_confirm", "direct"}:
        cfg["hotkey_mode"] = "edit_confirm"
    cfg["hotkey_enabled"] = bool(cfg.get("hotkey_enabled", True))
    try:
        _, _, cfg["hotkey"] = parse_hotkey(str(cfg.get("hotkey") or "Alt+Q"))
    except ValueError:
        cfg["hotkey"] = "Alt+Q"
    return cfg


def save_settings_disk(data: dict[str, Any]) -> dict[str, Any]:
    cfg = load_settings()
    if isinstance(data, dict):
        cfg.update(data)
    if cfg.get("model") not in MODELS:
        cfg["model"] = default_model_key()
    valid_fmts = {"json", "txt", "srt"}
    fmts = [f for f in (cfg.get("formats") or []) if f in valid_fmts]
    if not fmts:
        fmts = ["json"]
    cfg["formats"] = fmts
    try:
        cfg["threads"] = max(1, min(16, int(cfg.get("threads") or 4)))
    except (TypeError, ValueError):
        cfg["threads"] = 4
    try:
        _, _, cfg["hotkey"] = parse_hotkey(str(cfg.get("hotkey") or "Alt+Q"))
    except ValueError:
        pass

    p = _settings_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass
    return cfg


class WebAPI:
    """暴露给主窗口与全局语音输入悬浮窗的线程安全 API（所有内部对象均私有防序列化死锁）。"""

    _serializable = False

    def __init__(self) -> None:
        self._window: Any = None
        self._overlay: Any = None
        self._lock = threading.RLock()
        self._events: queue.Queue[dict[str, Any]] = queue.Queue()
        self._overlay_events: queue.Queue[dict[str, Any]] = queue.Queue()

        self._files: list[dict[str, Any]] = []
        self._settings: dict[str, Any] = load_settings()
        self._store = ModelStore()
        try:
            self._store._serializable = False  # type: ignore[attr-defined]
        except Exception:
            pass

        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._dl_thread: threading.Thread | None = None
        self._dl_cancel = threading.Event()
        self._dl_kind = ""
        self._last_output = ""

        # 实时转写会话与全局热键状态
        self._live = LiveTranscriptionSession(emit=self._emit_dict)
        self._live.seed_recent_speakers(list(self._settings.get("recent_speakers") or []))
        self._hotkey_mgr = GlobalHotkeyManager(on_trigger=self._on_hotkey_triggered)
        self._target_hwnd: int = 0
        self._target_title: str = ""
        self._overlay_visible = False

    def attach(self, window: Any, overlay: Any = None) -> None:
        self._window = window
        self._overlay = overlay
        for obj in (self._window, self._overlay):
            if obj is not None:
                try:
                    obj._serializable = False
                except Exception:
                    pass

    def _emit_dict(self, event_type: str, payload: dict[str, Any]) -> None:
        item: dict[str, Any] = {"type": event_type, "time": time.strftime("%H:%M:%S")}
        for k, v in payload.items():
            item[k] = str(v) if isinstance(v, Path) else v
        self._events.put(item)
        if event_type.startswith(("live_", "overlay_", "hotkey_")):
            while self._overlay_events.qsize() > 180:
                try:
                    self._overlay_events.get_nowait()
                except queue.Empty:
                    break
            self._overlay_events.put(item)

    def _emit(self, event_type: str, **payload: Any) -> None:
        self._emit_dict(event_type, payload)

    def _log(self, message: str) -> None:
        self._emit("log", message=message)

    def poll(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while len(out) < 400:
            try:
                out.append(self._events.get_nowait())
            except queue.Empty:
                break
        return out

    def poll_overlay(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while len(out) < 200:
            try:
                out.append(self._overlay_events.get_nowait())
            except queue.Empty:
                break
        return out

    def bootstrap(self) -> dict[str, Any]:
        ff = find_ffmpeg()
        models_list = [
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
        try:
            devices = list_audio_devices()
        except Exception:
            devices = {"inputs": [], "loopbacks": []}

        hk_status = self._hotkey_mgr.status_dict
        return {
            "version": __version__,
            "home": str(app_home()),
            "models_dir": str(models_dir()),
            "recordings_dir": str(recordings_dir()),
            "settings": dict(self._settings),
            "models": models_list,
            "files": self._public_files(),
            "ffmpeg_ready": bool(ff),
            "ffmpeg_path": ff or "",
            "default_output": str(self._settings.get("output_dir") or ""),
            "audio_devices": devices,
            "live": self._live.snapshot(),
            "hotkey_status": hk_status,
        }

    def refresh_audio_devices(self) -> dict[str, Any]:
        try:
            return list_audio_devices()
        except Exception as exc:
            self._log(f"刷新音频设备失败：{exc}")
            return {"inputs": [], "loopbacks": []}

    # ---------------- 实时语音转写（主窗口） ----------------

    def live_start(self, clear_existing: bool = False, source_override: str = "") -> dict[str, Any]:
        if self._dl_thread and self._dl_thread.is_alive():
            return {"status": "downloading"}
        model_key = str(self._settings.get("model") or default_model_key())
        enable_punct = bool(self._settings.get("punct", True))
        if self._store.missing(model_key, include_aux=enable_punct):
            return {"status": "need_model", "model": model_key}

        src_mode = source_override or str(self._settings.get("live_source") or "mic")
        mic_id = int(self._settings.get("mic_device_id", -1))
        loop_id = int(self._settings.get("loopback_device_id", -1))
        terms = parse_custom_terms(str(self._settings.get("custom_terms_text") or ""))

        try:
            res = self._live.start(
                model_key=model_key,
                num_threads=int(self._settings.get("threads") or 4),
                enable_punct=enable_punct,
                source_mode=src_mode,
                mic_device_id=mic_id if mic_id >= 0 else None,
                loopback_device_id=loop_id if loop_id >= 0 else None,
                replacements=terms,
                clear_existing=bool(clear_existing),
                mode_tag="window",
                log=self._log,
            )
            self._log(f"实时转写已开启（{res.get('source_desc', src_mode)}）")
            return res
        except ModelMissingError:
            return {"status": "need_model", "model": model_key}
        except Exception as exc:
            self._log(f"启动实时转写失败：{exc}")
            return {"status": "error", "message": str(exc)}

    def live_pause(self) -> dict[str, Any]:
        return self._live.pause()

    def live_resume(self) -> dict[str, Any]:
        return self._live.resume()

    def live_force_commit(self) -> dict[str, Any]:
        self._live.force_commit()
        return {"status": "ok"}

    def live_stop(self) -> dict[str, Any]:
        snap = self._live.stop()
        self._log(f"实时转写已结束：共 {len(snap['segments'])} 段，{snap['character_count']} 字。")
        return snap

    def live_snapshot(self) -> dict[str, Any]:
        return self._live.snapshot()

    def live_clear(self) -> dict[str, Any]:
        return self._live.clear_transcript()

    def live_update_segment(self, seg_id: int, text: str) -> dict[str, Any]:
        return self._live.update_segment(int(seg_id), str(text or ""))

    def _remember_speaker_persist(self, name: str) -> None:
        cleaned = str(name or "").strip()
        if not cleaned or cleaned in {"A", "B", "C", "D", "E", "F"}:
            return
        cur = [str(x).strip() for x in (self._settings.get("recent_speakers") or []) if str(x).strip()]
        if cleaned in cur:
            cur.remove(cleaned)
        cur.insert(0, cleaned)
        self._settings = save_settings_disk({"recent_speakers": cur[:20]})

    def live_set_speaker(self, seg_ids: list[int], speaker_name: str) -> dict[str, Any]:
        self._remember_speaker_persist(speaker_name)
        return self._live.set_segments_speaker([int(x) for x in (seg_ids or [])], str(speaker_name or ""))

    def live_rename_speaker_all(self, old_name: str, new_name: str) -> dict[str, Any]:
        self._remember_speaker_persist(new_name)
        return self._live.rename_speaker_globally(str(old_name or ""), str(new_name or ""))

    def live_delete_segment(self, seg_id: int) -> dict[str, Any]:
        return self._live.delete_segment(int(seg_id))

    def live_merge_up(self, seg_id: int) -> dict[str, Any]:
        return self._live.merge_segment_up(int(seg_id))

    def live_split_segment(self, seg_id: int, cursor_pos: int) -> dict[str, Any]:
        return self._live.split_segment(int(seg_id), int(cursor_pos))

    def live_insert_segment(self, after_seg_id: int | None, text: str) -> dict[str, Any]:
        aid = int(after_seg_id) if after_seg_id is not None and int(after_seg_id) > 0 else None
        return self._live.insert_manual_segment(aid, str(text or ""))

    def live_replace_text(self, find_str: str, replace_str: str, remember_term: bool = False) -> dict[str, Any]:
        res = self._live.replace_text(find_str, replace_str)
        if remember_term and find_str.strip():
            cur_raw = str(self._settings.get("custom_terms_text") or "").strip()
            rule = f"{find_str.strip()}={replace_str.strip()}"
            if rule not in cur_raw.splitlines():
                new_raw = (cur_raw + "\n" + rule).strip() if cur_raw else rule
                self._settings = save_settings_disk({"custom_terms_text": new_raw})
        return res

    def live_sync_fulltext(self, full_text: str) -> dict[str, Any]:
        return self._live.sync_from_fulltext(str(full_text or ""))

    def live_export(self, title: str = "", save_wav: bool | None = None) -> dict[str, Any]:
        want_wav = bool(self._settings.get("live_save_wav", True)) if save_wav is None else bool(save_wav)
        pref = str(self._settings.get("output_dir") or "").strip() or None
        fmts = list(self._settings.get("formats") or ["json", "txt"])
        model_key = str(self._settings.get("model") or default_model_key())
        try:
            res = self._live.export_session(
                preferred_dir=pref,
                title=title,
                formats=fmts,
                save_wav=want_wav,
                model_key=model_key,
            )
            self._last_output = res["output_dir"]
            self._log(f"实时转写已导出至：{res['output_dir']}（共 {len(res['files'])} 个文件）")
            if self._settings.get("open_after"):
                self.open_path(res["output_dir"])
            return res
        except Exception as exc:
            self._log(f"导出实时转写失败：{exc}")
            return {"status": "error", "message": str(exc)}

    def copy_text(self, text: str) -> dict[str, Any]:
        ok = set_clipboard_text(str(text or ""))
        return {"status": "ok" if ok else "error"}

    # ---------------- 全局快捷键随处语音输入与悬浮编辑窗 ----------------

    def configure_hotkey(self, enabled: bool, hotkey: str, mode: str = "", source: str = "") -> dict[str, Any]:
        updates: dict[str, Any] = {"hotkey_enabled": bool(enabled)}
        if hotkey.strip():
            try:
                _, _, norm = parse_hotkey(hotkey)
                updates["hotkey"] = norm
            except ValueError as exc:
                return {"status": "error", "message": str(exc), **self._hotkey_mgr.status_dict}
        if mode in {"edit_confirm", "direct"}:
            updates["hotkey_mode"] = mode
        if source in {"mic", "loopback", "both"}:
            updates["hotkey_source"] = source

        self._settings = save_settings_disk(updates)
        hk_status = self._hotkey_mgr.configure(
            bool(self._settings.get("hotkey_enabled", True)),
            str(self._settings.get("hotkey") or "Alt+Q"),
        )
        self._emit("hotkey_status", **hk_status)
        return {"status": "ok" if (not enabled or hk_status.get("registered")) else "conflict", **hk_status}

    def _position_and_show_overlay(self) -> None:
        if self._overlay is None:
            return
        try:
            left, top, right, bottom = get_work_area()
            w, h = 560, 260
            x = left + max(20, (right - left - w) // 2)
            y = max(top + 20, bottom - h - 36)
            self._overlay.move(x, y)
            self._overlay.show()
            self._overlay_visible = True
        except Exception as exc:
            self._log(f"显示悬浮窗失败：{exc}")

    def _hide_overlay(self) -> None:
        if self._overlay is not None:
            try:
                self._overlay.hide()
            except Exception:
                pass
        self._overlay_visible = False

    def _on_hotkey_triggered(self, ext_hwnd: int, ext_title: str) -> None:
        if ext_hwnd:
            self._target_hwnd = ext_hwnd
            self._target_title = ext_title.strip() or "外部活动窗口"

        # 若当前未录音 -> 立即启动热键语音输入并弹出实时预览窗
        if not self._live.is_active:
            model_key = str(self._settings.get("model") or default_model_key())
            enable_punct = bool(self._settings.get("punct", True))
            if self._store.missing(model_key, include_aux=enable_punct):
                if self._window is not None:
                    try:
                        self._window.show()
                        self._window.restore()
                    except Exception:
                        pass
                self._emit("hotkey_need_model", model=model_key)
                return

            self._position_and_show_overlay()
            hk_source = str(self._settings.get("hotkey_source") or "mic")
            mic_id = int(self._settings.get("mic_device_id", -1))
            loop_id = int(self._settings.get("loopback_device_id", -1))
            terms = parse_custom_terms(str(self._settings.get("custom_terms_text") or ""))
            try:
                self._live.start(
                    model_key=model_key,
                    num_threads=int(self._settings.get("threads") or 4),
                    enable_punct=enable_punct,
                    source_mode=hk_source,
                    mic_device_id=mic_id if mic_id >= 0 else None,
                    loopback_device_id=loop_id if loop_id >= 0 else None,
                    replacements=terms,
                    clear_existing=True,
                    mode_tag="hotkey",
                    log=self._log,
                )
                self._emit(
                    "overlay_started",
                    target_title=self._target_title or "当前焦点窗口",
                    hotkey=str(self._settings.get("hotkey") or "Alt+Q"),
                    hotkey_mode=str(self._settings.get("hotkey_mode") or "edit_confirm"),
                    source=hk_source,
                )
            except Exception as exc:
                self._emit("overlay_error", message=str(exc))
            return

        # 若当前正在录音 -> 停止录音并执行「直接上屏」或「进入可编辑确认态」
        snap = self._live.stop()
        text = snap.get("text", "").strip()
        mode = str(self._settings.get("hotkey_mode") or "edit_confirm")
        if mode == "direct":
            self._hide_overlay()
            if text:
                send_unicode_text(text, target_hwnd=self._target_hwnd, also_copy=True)
                self._log(f"全局语音直输完成（{len(text)} 字 → {self._target_title or '光标处'}）")
            return

        # 预览可编辑确认模式：确保悬浮窗可见并将完整标点文本填入编辑框供用户修改后按 Enter 上屏
        if not self._overlay_visible:
            self._position_and_show_overlay()
        self._emit(
            "overlay_ready_edit",
            text=text,
            target_title=self._target_title or "原焦点窗口",
            hotkey=str(self._settings.get("hotkey") or "Alt+Q"),
        )

    def overlay_bootstrap(self) -> dict[str, Any]:
        return {
            "hotkey": str(self._settings.get("hotkey") or "Alt+Q"),
            "hotkey_mode": str(self._settings.get("hotkey_mode") or "edit_confirm"),
            "hotkey_source": str(self._settings.get("hotkey_source") or "mic"),
            "target_title": self._target_title or "原焦点窗口",
            "live": self._live.snapshot(),
        }

    def overlay_stop_recording(self) -> dict[str, Any]:
        snap = self._live.stop()
        text = snap.get("text", "").strip()
        self._emit(
            "overlay_ready_edit",
            text=text,
            target_title=self._target_title or "原焦点窗口",
            hotkey=str(self._settings.get("hotkey") or "Alt+Q"),
        )
        return snap

    def overlay_continue_record(self, current_edited_text: str = "") -> dict[str, Any]:
        """在悬浮窗修改一半后继续补录下一句，保留前面已改好的文字。"""
        if current_edited_text.strip():
            self._live.sync_from_fulltext(current_edited_text)
        model_key = str(self._settings.get("model") or default_model_key())
        hk_source = str(self._settings.get("hotkey_source") or "mic")
        mic_id = int(self._settings.get("mic_device_id", -1))
        loop_id = int(self._settings.get("loopback_device_id", -1))
        terms = parse_custom_terms(str(self._settings.get("custom_terms_text") or ""))
        return self._live.start(
            model_key=model_key,
            num_threads=int(self._settings.get("threads") or 4),
            enable_punct=bool(self._settings.get("punct", True)),
            source_mode=hk_source,
            mic_device_id=mic_id if mic_id >= 0 else None,
            loopback_device_id=loop_id if loop_id >= 0 else None,
            replacements=terms,
            clear_existing=False,
            mode_tag="hotkey",
            log=self._log,
        )

    def overlay_commit_text(self, text: str) -> dict[str, Any]:
        """用户在悬浮窗确认/修改后，将文字精准输入到原目标窗口并隐藏悬浮窗。"""
        if self._live.is_active:
            self._live.stop()
        final_text = str(text or "").strip()
        self._hide_overlay()
        if not final_text:
            return {"status": "empty"}
        ok = send_unicode_text(final_text, target_hwnd=self._target_hwnd, also_copy=True)
        self._log(f"语音输入已上屏（{len(final_text)} 字 → {self._target_title or '光标位置'}）")
        return {"status": "ok" if ok else "copied"}

    def overlay_cancel(self) -> dict[str, Any]:
        if self._live.is_active:
            self._live.stop()
        self._hide_overlay()
        return {"status": "cancelled"}

    def overlay_set_mode(self, mode: str, source: str = "") -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if mode in {"edit_confirm", "direct"}:
            updates["hotkey_mode"] = mode
        if source in {"mic", "loopback", "both"}:
            updates["hotkey_source"] = source
        if updates:
            self._settings = save_settings_disk(updates)
        return dict(self._settings)

    def test_hotkey_popup(self) -> dict[str, Any]:
        """主界面一键呼出全局语音输入悬浮窗体验。"""
        self._on_hotkey_triggered(0, "当前测试窗口（可切换到记事本/微信后按快捷键）")
        return {"status": "ok"}

    # ---------------- 文件队列与离线批量转写（100% 兼容原有能力 + 支持转写后精修保存） ----------------

    def _public_files(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(f) for f in self._files]

    def _add_entries(self, paths: list[str]) -> list[dict[str, Any]]:
        with self._lock:
            seen = {str(f["path"]).lower() for f in self._files}
            added = 0
            candidates: list[Path] = []
            for raw in paths:
                try:
                    p = Path(raw).expanduser()
                    if p.is_dir():
                        candidates.extend(c for c in sorted(p.rglob("*")) if c.is_file() and is_supported(c))
                    elif p.is_file() and is_supported(p):
                        candidates.append(p)
                except OSError:
                    continue

            for c in candidates:
                resolved = str(c.resolve())
                if resolved.lower() in seen:
                    continue
                seen.add(resolved.lower())
                dur = probe_duration(c) or 0.0
                self._files.append(
                    {
                        "path": resolved,
                        "name": c.name,
                        "duration": round(dur, 2),
                        "duration_text": format_duration(dur) if dur > 0 else "—",
                    }
                )
                added += 1

            if added > 0 and not (self._worker and self._worker.is_alive()):
                sort_entries(self._files)

            files_out = [dict(f) for f in self._files]

        if added > 0:
            self._log(f"已添加 {added} 个文件。")
            self._emit("files_updated", files=files_out)
        return files_out

    def pick_files(self) -> dict[str, Any]:
        if self._window is None:
            return {"files": self._public_files()}
        try:
            selected = self._window.create_file_dialog(
                webview.FileDialog.OPEN,
                allow_multiple=True,
                file_types=(
                    "音视频文件 (*.mp3;*.m4a;*.wav;*.flac;*.aac;*.ogg;*.opus;*.wma;*.amr;*.mp4;*.mkv;*.mov;*.avi;*.webm)",
                    "所有文件 (*.*)",
                ),
            )
        except Exception as exc:
            self._log(f"打开文件对话框失败：{exc}")
            return {"files": self._public_files()}
        if not selected:
            return {"files": self._public_files()}
        return {"files": self._add_entries(list(selected))}

    def pick_folder(self) -> dict[str, Any]:
        if self._window is None:
            return {"files": self._public_files()}
        try:
            selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        except Exception as exc:
            self._log(f"打开文件夹对话框失败：{exc}")
            return {"files": self._public_files()}
        if not selected:
            return {"files": self._public_files()}
        return {"files": self._add_entries(list(selected))}

    def add_paths(self, paths: list[str]) -> dict[str, Any]:
        return {"files": self._add_entries([str(p) for p in (paths or [])])}

    def remove_file(self, path: str) -> dict[str, Any]:
        with self._lock:
            self._files = [f for f in self._files if f["path"] != path]
            files_out = [dict(f) for f in self._files]
        self._emit("files_updated", files=files_out)
        return {"files": files_out}

    def clear_files(self) -> dict[str, Any]:
        with self._lock:
            self._files.clear()
        self._emit("files_updated", files=[])
        return {"files": []}

    def save_settings(self, data: dict[str, Any]) -> dict[str, Any]:
        prev_hk = (self._settings.get("hotkey_enabled"), self._settings.get("hotkey"))
        self._settings = save_settings_disk(data)
        new_hk = (self._settings.get("hotkey_enabled"), self._settings.get("hotkey"))
        if new_hk != prev_hk:
            hk_status = self._hotkey_mgr.configure(
                bool(self._settings.get("hotkey_enabled", True)),
                str(self._settings.get("hotkey") or "Alt+Q"),
            )
            self._emit("hotkey_status", **hk_status)
        return dict(self._settings)

    def choose_output_dir(self) -> str:
        if self._window is None:
            return str(self._settings.get("output_dir") or "")
        try:
            cur = str(self._settings.get("output_dir") or "")
            selected = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=cur)
            if selected:
                chosen = str(selected[0])
                self._settings = save_settings_disk({"output_dir": chosen})
                return chosen
        except Exception:
            pass
        return str(self._settings.get("output_dir") or "")

    def start(self) -> dict[str, Any]:
        if self._worker and self._worker.is_alive():
            return {"status": "running"}
        if not self._files:
            return {"status": "empty"}
        if self._dl_thread and self._dl_thread.is_alive():
            return {"status": "downloading"}

        # 检查是否含非 WAV/FLAC 文件需要 FFmpeg
        need_ff = any(Path(f["path"]).suffix.lower() not in {".wav", ".flac", ".ogg"} for f in self._files)
        if need_ff and not find_ffmpeg():
            return {"status": "need_ffmpeg"}

        model_key = str(self._settings.get("model") or default_model_key())
        if self._store.missing(model_key, include_aux=bool(self._settings.get("punct", True))):
            return {"status": "need_model", "model": model_key}

        raw_out = str(self._settings.get("output_dir") or "").strip()
        effective_label = "与源文件同目录"
        if raw_out:
            picked = pick_output_dir(Path(raw_out))
            if picked.resolve() != Path(raw_out).resolve():
                self._log(f"输出目录不可写，已自动切换到：{picked}")
                self._settings = save_settings_disk({"output_dir": str(picked)})
            effective_label = str(picked)
            self._last_output = str(picked)

        with self._lock:
            if len(self._files) > 1:
                sort_entries(self._files)
                self._log("已按音频时长从短到长排序。")
            self._emit("files_updated", files=self._public_files())

        self._cancel.clear()
        self._worker = threading.Thread(target=self._run_batch, daemon=True)
        self._worker.start()
        return {"status": "started", "output_dir": effective_label}

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        return {"status": "cancelling"}

    def _run_batch(self) -> None:
        t0 = time.monotonic()
        files_snap = self._public_files()
        fmts = set(self._settings.get("formats") or ["json"])
        raw_out = str(self._settings.get("output_dir") or "").strip()
        model_key = str(self._settings.get("model") or default_model_key())
        threads = int(self._settings.get("threads") or 4)
        enable_punct = bool(self._settings.get("punct", True))
        terms = parse_custom_terms(str(self._settings.get("custom_terms_text") or ""))

        self._emit("batch_started", total=len(files_snap))
        try:
            transcriber = SHARED_ENGINE_CACHE.get(
                model_key=model_key,
                num_threads=threads,
                enable_punct=enable_punct,
                log=self._log,
            )
        except Exception as exc:
            self._log(f"模型加载失败：{exc}")
            for i in range(len(files_snap)):
                self._emit("file_failed", index=i, error=str(exc))
            self._emit("batch_done", ok=0, failed=len(files_snap), seconds=round(time.monotonic() - t0, 1), output_dir=raw_out)
            return

        ok_count = 0
        fail_count = 0
        warned_dirs: set[str] = set()

        for i, entry in enumerate(files_snap):
            if self._cancel.is_set():
                fail_count += 1
                self._emit("file_failed", index=i, error="已取消")
                continue

            src = Path(entry["path"])
            self._emit("file_started", index=i, name=src.name)
            try:
                res = transcriber.transcribe(
                    src,
                    progress=lambda pct, stage, idx=i: self._emit("progress", index=idx, pct=round(pct, 1), stage=stage),
                    cancel=self._cancel,
                    replacements=terms,
                )
                doc = build_document(res, src)
                stem = safe_stem(src)
                preferred_dir = Path(raw_out) if raw_out else src.parent
                out_dir = pick_output_dir(preferred_dir)
                if out_dir.resolve() != preferred_dir.resolve():
                    key_warn = str(preferred_dir).lower()
                    if key_warn not in warned_dirs:
                        warned_dirs.add(key_warn)
                        msg = f"目录不可写：{preferred_dir}，已自动改存到 {out_dir}"
                        self._log(msg)
                        self._emit("output_fallback", path=str(out_dir), message=msg)
                    self._settings = save_settings_disk({"output_dir": str(out_dir)})
                    self._emit("output_dir_changed", path=str(out_dir))

                self._last_output = str(out_dir)
                json_path = out_dir / f"{stem}.json"
                if "json" in fmts or True:
                    write_json(doc, json_path)
                if "txt" in fmts:
                    (out_dir / f"{stem}.txt").write_text(to_txt(res.segments), encoding="utf-8")
                if "srt" in fmts:
                    (out_dir / f"{stem}.srt").write_text(to_srt(res.segments), encoding="utf-8")

                ok_count += 1
                self._emit(
                    "file_done",
                    index=i,
                    json_path=str(json_path),
                    text=res.text[:4000],
                    stats=doc.get("stats", {}),
                    output_dir=str(out_dir),
                )
                self._log(
                    f"完成 {src.name}：{len(res.segments)} 段，{res.character_count} 字，耗时 {res.elapsed_sec:.1f}s"
                )
            except CancelledError:
                fail_count += 1
                self._emit("file_failed", index=i, error="已取消")
            except Exception as exc:
                fail_count += 1
                err_msg = f"{type(exc).__name__}: {exc}"
                self._log(f"失败 {src.name}：{err_msg}")
                self._emit("file_failed", index=i, error=str(exc))

        self._emit(
            "batch_done",
            ok=ok_count,
            failed=fail_count,
            seconds=round(time.monotonic() - t0, 1),
            output_dir=self._last_output,
        )

    # ---------------- 已生成 JSON 文档读取与交互修改回写 ----------------

    def read_preview(self, path: str) -> str:
        try:
            txt = Path(path).read_text(encoding="utf-8")
            return txt[:600000] + ("\n\n…（已截断）" if len(txt) > 600000 else "")
        except OSError as exc:
            return f"无法读取：{exc}"

    def load_transcript_doc(self, json_path: str) -> dict[str, Any]:
        """加载转写 JSON 供前端进行可视化段落校对修改。"""
        try:
            p = Path(json_path)
            doc = json.loads(p.read_text(encoding="utf-8"))
            return {"status": "ok", "path": str(p), "doc": doc}
        except Exception as exc:
            return {"status": "error", "message": str(exc)}

    def save_transcript_doc(self, json_path: str, segments: list[dict[str, Any]]) -> dict[str, Any]:
        """把用户在可视化编辑器修改后的段落保存回 JSON，并同步刷新同目录同名 TXT/SRT。"""
        try:
            p = Path(json_path)
            doc = json.loads(p.read_text(encoding="utf-8"))
            updated = apply_edited_segments(doc, segments)
            write_json(updated, p)
            txt_p = p.with_suffix(".txt")
            if txt_p.exists() or "txt" in (self._settings.get("formats") or []):
                txt_p.write_text(to_txt(updated["segments"]), encoding="utf-8")
            srt_p = p.with_suffix(".srt")
            if srt_p.exists() or "srt" in (self._settings.get("formats") or []):
                srt_p.write_text(to_srt(updated["segments"]), encoding="utf-8")
            self._log(f"已保存校对修改：{p.name}（{len(updated['segments'])} 段）")
            return {"status": "ok", "doc": updated, "raw": json.dumps(updated, ensure_ascii=False, indent=2)}
        except Exception as exc:
            return {"status": "error", "message": str(exc)}

    # ---------------- 模型与解码器下载 ----------------

    def _download_worker(self, kind: str, model_key: str) -> None:
        try:
            if kind == "model":
                self._store.install(
                    model_key,
                    progress=lambda done, total, name: self._emit(
                        "download_progress", kind="model", done=done, total=total, name=name
                    ),
                    cancel=self._dl_cancel,
                    log=self._log,
                )
            else:
                ensure_ffmpeg(
                    progress=lambda done, total, name: self._emit(
                        "download_progress", kind="ffmpeg", done=done, total=total, name=name
                    ),
                    cancel=self._dl_cancel,
                    log=self._log,
                )
            self._emit("download_done", kind=kind)
        except DownloadCancelled:
            self._emit("download_failed", kind=kind, error="已取消下载")
        except Exception as exc:
            self._emit("download_failed", kind=kind, error=str(exc))
        finally:
            self._dl_kind = ""

    def _begin_download(self, kind: str, model_key: str = "") -> dict[str, Any]:
        if self._dl_thread and self._dl_thread.is_alive():
            return {"status": "busy"}
        self._dl_cancel.clear()
        self._dl_kind = kind
        self._dl_thread = threading.Thread(target=self._download_worker, args=(kind, model_key), daemon=True)
        self._dl_thread.start()
        return {"status": "started", "kind": kind}

    def download_model(self) -> dict[str, Any]:
        return self._begin_download("model", str(self._settings.get("model") or default_model_key()))

    def download_ffmpeg(self) -> dict[str, Any]:
        return self._begin_download("ffmpeg", "")

    def cancel_download(self) -> dict[str, Any]:
        self._dl_cancel.set()
        return {"status": "cancelling"}

    # ---------------- 系统目录与窗口事件 ----------------

    def open_path(self, path: str) -> dict[str, Any]:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
            return {"status": "ok"}
        except OSError as exc:
            return {"status": "error", "message": str(exc)}

    def open_output(self) -> dict[str, Any]:
        last = getattr(self, "_last_output", "")
        if last and Path(last).exists():
            return self.open_path(last)
        cfg_out = str(self._settings.get("output_dir") or "").strip()
        if cfg_out and Path(cfg_out).exists():
            return self.open_path(cfg_out)
        if self._files:
            return self.open_path(str(Path(self._files[0]["path"]).parent))
        return self.open_path(str(recordings_dir()))

    def app_info(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "home": str(app_home()),
            "models_dir": str(models_dir()),
            "recordings_dir": str(recordings_dir()),
            "output_dir": str(self._settings.get("output_dir") or ""),
            "ffmpeg_sources": ["清华 PyPI", "阿里云 PyPI", "中科大 PyPI", "PyPI 官方"],
            "model_sources": ["hf-mirror.com", "huggingface.co"],
            "hotkey": self._hotkey_mgr.status_dict,
        }

    def on_loaded(self) -> None:
        self._log("界面已加载。")
        threading.Thread(target=self._register_drop, daemon=True).start()
        threading.Thread(target=self._init_hotkey_and_warmup, daemon=True).start()

    def _init_hotkey_and_warmup(self) -> None:
        # 1. 注册全局语音输入热键
        hk_enabled = bool(self._settings.get("hotkey_enabled", True))
        hk_str = str(self._settings.get("hotkey") or "Alt+Q")
        try:
            st = self._hotkey_mgr.configure(hk_enabled, hk_str)
            self._emit("hotkey_status", **st)
            if hk_enabled and st.get("registered"):
                self._log(f"全局语音输入热键已就绪：{st.get('hotkey')}（任意窗口按下即可说话转文字）")
            elif hk_enabled and st.get("error"):
                self._log(f"热键提示：{st.get('error')}")
        except Exception as exc:
            self._log(f"注册全局热键失败：{exc}")

        # 2. 若模型已下载，后台静默预热加载到内存，让首次实时录音实现 0 秒秒开
        model_key = str(self._settings.get("model") or default_model_key())
        enable_punct = bool(self._settings.get("punct", True))
        if not self._store.missing(model_key, include_aux=enable_punct):
            try:
                SHARED_ENGINE_CACHE.get(
                    model_key=model_key,
                    num_threads=int(self._settings.get("threads") or 4),
                    enable_punct=enable_punct,
                    log=None,
                )
                self._log(f"离线语音引擎（{model_key}）后台预热就绪，可随时秒开实时转写。")
            except Exception:
                pass

    def _register_drop(self) -> None:
        try:
            from webview.dom import DOMEventHandler

            if self._window is not None:
                self._window.dom.body.events.drop += DOMEventHandler(self._on_drop, True, True)
                self._log("拖拽上传已就绪。")
        except Exception as exc:
            self._log(f"拖拽初始化失败（可用按钮添加）：{exc}")

    @staticmethod
    def _get(obj: Any, key: str, default: Any = None) -> Any:
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    def _on_drop(self, event: Any) -> None:
        try:
            dt = self._get(event, "dataTransfer") or {}
            files = self._get(dt, "files") or []
            paths: list[str] = []
            for f in files:
                p = self._get(f, "pywebviewFullPath") or self._get(f, "path")
                if p:
                    paths.append(str(p))
            if paths:
                self._add_entries(paths)
        except Exception as exc:
            self._log(f"拖拽处理失败：{exc}")

    def on_closing(self) -> bool:
        self._cancel.set()
        self._dl_cancel.set()
        try:
            if self._live.is_active:
                self._live.stop()
        except Exception:
            pass
        try:
            self._hotkey_mgr.stop()
        except Exception:
            pass
        if self._overlay is not None:
            try:
                self._overlay.destroy()
            except Exception:
                pass
        return True
