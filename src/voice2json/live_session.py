"""实时流式语音转写会话：支持流式草稿实时上屏、VAD 自然断句标点精修、录音中随时交互修改段落及一键导出。"""

from __future__ import annotations

import queue
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .audio import SAMPLE_RATE, safe_stem, save_wav_16k
from .document import apply_edited_segments, build_document, to_srt, to_txt, write_json
from .engine import SHARED_ENGINE_CACHE, Segment, Transcriber, TranscriptionResult, format_segment_line
from .live_audio import AudioCaptureStream
from .paths import pick_output_dir, recordings_dir
from .speaker import SpeakerTracker

EventEmitFn = Callable[[str, dict[str, Any]], None]


class LiveTranscriptionSession:
    """管理一次实时转写及可交互编辑的完整会话。"""

    def __init__(self, emit: EventEmitFn) -> None:
        self._emit = emit
        self._state_lock = threading.RLock()
        self._seg_lock = threading.RLock()

        self._status = "idle"  # idle | starting | recording | paused | stopping
        self._mode_tag = "window"  # window | hotkey
        self._capture: AudioCaptureStream | None = None
        self._transcriber: Transcriber | None = None
        self._vad: Any = None

        self._pcm_q: queue.Queue[np.ndarray | str] = queue.Queue()
        self._final_q: queue.Queue[tuple[float, float, np.ndarray] | None] = queue.Queue()
        self._vad_thread: threading.Thread | None = None
        self._asr_thread: threading.Thread | None = None

        # 实时语音缓冲（供流式草稿解码线程读取最新活跃片段）
        self._active_lock = threading.Lock()
        self._active_buf = np.zeros(0, dtype=np.float32)
        self._active_start_sec = 0.0
        self._active_dirty_samples = 0

        # 全程录音缓存（16bit int16 省内存，支持随时导出完整 WAV）
        self._rec_lock = threading.Lock()
        self._rec_int16_chunks: list[np.ndarray] = []
        self._total_samples = 0

        # 可交互修改的分段列表与对话主体初筛跟踪器
        self._segments: list[dict[str, Any]] = []
        self._next_seg_id = 1
        self._speaker_tracker = SpeakerTracker(max_speakers=6)
        self._enable_speaker = True
        self._partial_text = ""
        self._partial_start = 0.0
        self._started_at_wall = ""
        self._started_mono = 0.0
        self._replacements: dict[str, str] = {}
        self._source_desc = ""

    @property
    def status(self) -> str:
        with self._state_lock:
            return self._status

    @property
    def is_active(self) -> bool:
        with self._state_lock:
            return self._status in {"starting", "recording", "paused"}

    @property
    def duration_sec(self) -> float:
        with self._rec_lock:
            return round(float(self._total_samples) / float(SAMPLE_RATE), 2)

    def snapshot(self) -> dict[str, Any]:
        with self._seg_lock:
            segs = [dict(s) for s in self._segments]
            if self._mode_tag == "hotkey":
                full_text = "\n".join(s["text"] for s in segs if s.get("text"))
            else:
                full_text = "\n".join(
                    format_segment_line(s.get("speaker", ""), s["text"]) for s in segs if s.get("text")
                )
            spk_state = self._speaker_tracker.get_speaker_state(segs)
            return {
                "status": self.status,
                "mode_tag": self._mode_tag,
                "source_desc": self._source_desc,
                "duration_sec": self.duration_sec,
                "segments": segs,
                "partial_text": self._partial_text,
                "partial_start": round(self._partial_start, 2),
                "text": full_text,
                "character_count": sum(len(s.get("text") or "") for s in segs),
                "speaker_state": spk_state,
            }

    def seed_recent_speakers(self, names: list[str]) -> None:
        for n in reversed(names or []):
            self._speaker_tracker.record_used_name(n)

    def clear_transcript(self) -> dict[str, Any]:
        """清空已识别内容（保留历史填过的人名记忆以便下次优先选用）。"""
        with self._seg_lock:
            self._segments.clear()
            self._next_seg_id = 1
            self._partial_text = ""
            self._speaker_tracker.reset(keep_recent_names=True)
        if not self.is_active:
            with self._rec_lock:
                self._rec_int16_chunks.clear()
                self._total_samples = 0
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    def start(
        self,
        *,
        model_key: str,
        num_threads: int = 4,
        enable_punct: bool = True,
        source_mode: str = "mic",
        mic_device_id: int | None = None,
        loopback_device_id: int | None = None,
        replacements: dict[str, str] | None = None,
        clear_existing: bool = False,
        mode_tag: str = "window",
        log: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        with self._state_lock:
            if self._status in {"starting", "recording", "paused"}:
                return {"status": "already_running", **self.snapshot()}
            self._status = "starting"
            self._mode_tag = mode_tag

        self._replacements = dict(replacements or {})
        self._enable_speaker = (mode_tag != "hotkey")
        if clear_existing:
            with self._seg_lock:
                self._segments.clear()
                self._next_seg_id = 1
                self._partial_text = ""
                self._speaker_tracker.reset(keep_recent_names=True)
            with self._rec_lock:
                self._rec_int16_chunks.clear()
                self._total_samples = 0

        try:
            self._emit("live_state", {"status": "starting", "mode_tag": mode_tag, "message": "正在准备实时识别引擎…"})
            self._transcriber = SHARED_ENGINE_CACHE.get(
                model_key=model_key,
                num_threads=num_threads,
                enable_punct=enable_punct,
                log=log,
            )
            # 实时场景使用更灵敏的停顿阈值（0.55s 自然停顿即断句加标点，最长 16s 强制切段）
            self._vad = self._transcriber.create_vad(
                min_silence_sec=0.55,
                max_segment_sec=16.0,
                min_speech_sec=0.12,
                threshold=0.42,
            )

            # 清空队列
            self._pcm_q = queue.Queue()
            self._final_q = queue.Queue()
            with self._active_lock:
                self._active_buf = np.zeros(0, dtype=np.float32)
                self._active_start_sec = self.duration_sec
                self._active_dirty_samples = 0

            self._capture = AudioCaptureStream(
                source_mode=source_mode,
                mic_device_id=mic_device_id,
                loopback_device_id=loopback_device_id,
                on_samples=self._on_audio_chunk,
                on_error=lambda msg: self._emit("live_error", {"message": msg}),
            )
            self._source_desc = self._capture.start()
            self._started_at_wall = datetime.now().strftime("%Y%m%d_%H%M%S")
            self._started_mono = time.monotonic()

            self._vad_thread = threading.Thread(target=self._vad_worker, name="v2j-live-vad", daemon=True)
            self._asr_thread = threading.Thread(target=self._asr_worker, name="v2j-live-asr", daemon=True)
            with self._state_lock:
                self._status = "recording"
            self._vad_thread.start()
            self._asr_thread.start()

            self._emit(
                "live_state",
                {
                    "status": "recording",
                    "mode_tag": mode_tag,
                    "source_desc": self._source_desc,
                    "duration_sec": self.duration_sec,
                },
            )
            return {"status": "started", "source_desc": self._source_desc, **self.snapshot()}
        except Exception as exc:
            if self._capture is not None:
                self._capture.stop()
                self._capture = None
            with self._state_lock:
                self._status = "idle"
            self._emit("live_state", {"status": "idle", "mode_tag": mode_tag, "error": str(exc)})
            raise

    def pause(self) -> dict[str, Any]:
        with self._state_lock:
            if self._status != "recording" or self._capture is None:
                return self.snapshot()
            self._capture.set_paused(True)
            self._status = "paused"
        self._pcm_q.put("FLUSH")
        self._emit("live_state", {"status": "paused", "mode_tag": self._mode_tag, "duration_sec": self.duration_sec})
        return self.snapshot()

    def resume(self) -> dict[str, Any]:
        with self._state_lock:
            if self._status != "paused" or self._capture is None:
                return self.snapshot()
            self._capture.set_paused(False)
            self._status = "recording"
        self._emit("live_state", {"status": "recording", "mode_tag": self._mode_tag, "duration_sec": self.duration_sec})
        return self.snapshot()

    def force_commit(self) -> None:
        """手动立即断句：把当前正在说的一句立即落定并加标点。"""
        if self.is_active:
            self._pcm_q.put("FLUSH")

    def stop(self) -> dict[str, Any]:
        with self._state_lock:
            if self._status not in {"recording", "paused", "starting"}:
                return self.snapshot()
            self._status = "stopping"

        if self._capture is not None:
            self._capture.stop()
            self._capture = None

        self._pcm_q.put("STOP")
        if self._vad_thread is not None and self._vad_thread.is_alive():
            self._vad_thread.join(timeout=2.5)
        if self._asr_thread is not None and self._asr_thread.is_alive():
            self._asr_thread.join(timeout=5.0)

        with self._seg_lock:
            self._partial_text = ""
        with self._state_lock:
            self._status = "idle"

        snap = self.snapshot()
        self._emit("live_state", {"status": "idle", "mode_tag": self._mode_tag, "duration_sec": snap["duration_sec"]})
        self._emit("live_stopped", snap)
        return snap

    def feed_samples_for_test(self, samples_16k: np.ndarray) -> None:
        """供无声卡自动化集成测试直接注入 16kHz 音频流验证完整实时管线。"""
        step = 800  # 50ms
        for pos in range(0, samples_16k.size, step):
            self._on_audio_chunk(samples_16k[pos : pos + step])

    def _on_audio_chunk(self, chunk: np.ndarray) -> None:
        if chunk.size == 0:
            return
        self._pcm_q.put(np.asarray(chunk, dtype=np.float32))

    def _vad_worker(self) -> None:
        assert self._vad is not None
        window = int(self._vad.config.silero_vad.window_size) or 512
        rem = np.zeros(0, dtype=np.float32)
        base_offset_samples = self._total_samples
        processed_in_run = 0
        last_level_emit = 0.0
        speech_tail_hangover = 0

        def drain_vad_segments() -> bool:
            got = False
            while not self._vad.empty():
                seg = self._vad.front
                s_start = float(base_offset_samples + int(seg.start)) / float(SAMPLE_RATE)
                seg_arr = np.asarray(seg.samples, dtype=np.float32).copy()
                s_end = s_start + (float(seg_arr.size) / float(SAMPLE_RATE))
                self._vad.pop()
                if seg_arr.size >= int(SAMPLE_RATE * 0.10):
                    self._final_q.put((round(s_start, 2), round(s_end, 2), seg_arr))
                    got = True
            if got:
                with self._active_lock:
                    self._active_buf = np.zeros(0, dtype=np.float32)
                    self._active_dirty_samples = 0
            return got

        def flush_remaining() -> None:
            nonlocal rem
            if rem.size > 0:
                padded = np.zeros(window, dtype=np.float32)
                padded[: rem.size] = rem
                rem = np.zeros(0, dtype=np.float32)
                self._vad.accept_waveform(padded)
            self._vad.flush()
            got = drain_vad_segments()
            if not got:
                # 若用户说了一句极短的话立刻按了停止，VAD 尚未达窗口但 active_buf 有有效语音能量，兜底送入最终解码
                with self._active_lock:
                    leftover = self._active_buf.copy()
                    start_s = self._active_start_sec
                    self._active_buf = np.zeros(0, dtype=np.float32)
                    self._active_dirty_samples = 0
                if leftover.size >= int(SAMPLE_RATE * 0.18) and float(np.sqrt(np.mean(leftover * leftover))) > 0.008:
                    end_s = start_s + float(leftover.size) / float(SAMPLE_RATE)
                    self._final_q.put((round(start_s, 2), round(end_s, 2), leftover))
            self._vad.reset()
            nonlocal base_offset_samples, processed_in_run
            base_offset_samples = self._total_samples
            processed_in_run = 0

        while True:
            item = self._pcm_q.get()
            if isinstance(item, str):
                if item == "FLUSH":
                    flush_remaining()
                    continue
                if item == "STOP":
                    flush_remaining()
                    self._final_q.put(None)
                    break
                continue

            chunk = item
            # 写入全程录音缓存
            with self._rec_lock:
                pcm16 = np.clip(chunk * 32767.0, -32768, 32767).astype(np.int16)
                self._rec_int16_chunks.append(pcm16)
                self._total_samples += chunk.size
                cur_dur = round(float(self._total_samples) / float(SAMPLE_RATE), 2)

            # 计算实时音量电平（RMS -> 视觉友好的 0~100 曲线）
            now = time.monotonic()
            rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
            if now - last_level_emit >= 0.11:
                last_level_emit = now
                level_pct = min(100.0, round((rms ** 0.55) * 210.0, 1))
                self._emit(
                    "live_level",
                    {
                        "level": level_pct,
                        "duration_sec": cur_dur,
                        "mode_tag": self._mode_tag,
                    },
                )

            buf = np.concatenate([rem, chunk]) if rem.size else chunk
            offset = 0
            while offset + window <= buf.size:
                win = buf[offset : offset + window]
                offset += window
                self._vad.accept_waveform(win)
                processed_in_run += window

                win_rms = float(np.sqrt(np.mean(win * win)))
                is_speaking = False
                try:
                    is_speaking = bool(self._vad.is_speech_detected())
                except Exception:
                    pass
                if is_speaking or win_rms > 0.012:
                    speech_tail_hangover = 10  # ~320ms 尾音保持
                elif speech_tail_hangover > 0:
                    speech_tail_hangover -= 1

                if drain_vad_segments():
                    speech_tail_hangover = 0
                elif speech_tail_hangover > 0:
                    with self._active_lock:
                        if self._active_buf.size == 0:
                            self._active_start_sec = max(
                                0.0,
                                float(base_offset_samples + processed_in_run - window) / float(SAMPLE_RATE),
                            )
                        self._active_buf = (
                            np.concatenate([self._active_buf, win]) if self._active_buf.size else win.copy()
                        )
                        # 限制草稿缓冲最长保留最近 16 秒，确保 CPU 推理恒定毫秒级响应
                        max_keep = SAMPLE_RATE * 16
                        if self._active_buf.size > max_keep:
                            self._active_buf = self._active_buf[-max_keep:]
                        self._active_dirty_samples += window

            rem = buf[offset:]

    def _asr_worker(self) -> None:
        assert self._transcriber is not None
        last_partial_ts = 0.0
        partial_interval_samples = int(SAMPLE_RATE * 0.36)  # 每新增 0.36s 语音刷新一次流式字幕

        while True:
            # 1. 优先处理所有已断句的最终段落（带中文标点精修）
            try:
                item = self._final_q.get(timeout=0.08)
                if item is None:
                    break
                start_s, end_s, seg_audio = item
                self._commit_final_segment(start_s, end_s, seg_audio)
                # 继续把队列里紧挨着的完成段一次性清空
                while True:
                    nxt = self._final_q.get_nowait()
                    if nxt is None:
                        return
                    self._commit_final_segment(*nxt)
            except queue.Empty:
                pass

            # 2. 空闲时解码正在说的流式草稿（不跑重型标点模型，极速出字）
            now = time.monotonic()
            if now - last_partial_ts < 0.30:
                continue
            with self._active_lock:
                if self._active_dirty_samples < partial_interval_samples or self._active_buf.size < int(SAMPLE_RATE * 0.28):
                    continue
                snap_audio = self._active_buf.copy()
                snap_start = self._active_start_sec
                self._active_dirty_samples = 0

            last_partial_ts = now
            text = self._transcriber.decode_samples(
                snap_audio,
                apply_punct=False,
                replacements=self._replacements,
            )
            if text:
                # 若在草稿推理期间已经有新段落提交，则跳过过期草稿
                with self._active_lock:
                    still_active = self._active_buf.size > 0
                if still_active:
                    with self._seg_lock:
                        if text != self._partial_text:
                            self._partial_text = text
                            self._partial_start = snap_start
                            self._emit(
                                "live_partial",
                                {
                                    "text": text,
                                    "start": round(snap_start, 2),
                                    "mode_tag": self._mode_tag,
                                },
                            )

    def _commit_final_segment(self, start_s: float, end_s: float, seg_audio: np.ndarray) -> None:
        assert self._transcriber is not None
        text = self._transcriber.decode_samples(
            seg_audio,
            apply_punct=True,
            replacements=self._replacements,
        )
        with self._seg_lock:
            self._partial_text = ""
        if not text:
            self._emit("live_partial", {"text": "", "start": round(start_s, 2), "mode_tag": self._mode_tag})
            return

        src_hint = ""
        if self._capture is not None and self._capture.source_mode == "both":
            src_hint = self._capture.last_dominant_source

        if self._enable_speaker:
            cl_code, spk_name = self._speaker_tracker.assign(
                seg_audio, start_s, max(start_s + 0.05, end_s), source_tag=src_hint
            )
        else:
            cl_code, spk_name = "", ""

        with self._seg_lock:
            seg_obj = {
                "id": self._next_seg_id,
                "start": round(start_s, 2),
                "end": round(max(start_s + 0.05, end_s), 2),
                "speaker": spk_name,
                "speaker_cluster": cl_code,
                "text": text,
                "edited": False,
            }
            self._next_seg_id += 1
            self._segments.append(seg_obj)
            total_chars = sum(len(s["text"]) for s in self._segments)
            spk_state = self._speaker_tracker.get_speaker_state(self._segments)

        self._emit(
            "live_segment_added",
            {
                "segment": dict(seg_obj),
                "character_count": total_chars,
                "segment_count": len(self._segments),
                "speaker_state": spk_state,
                "mode_tag": self._mode_tag,
            },
        )

    # ---------------- 说话人指派、批量选择改名与 A/B/C/D 全局映射 ----------------

    def set_segments_speaker(self, seg_ids: list[int], speaker_name: str) -> dict[str, Any]:
        """将单段或批量多选的段落统一设置为指定说话人，并将该人名置顶到优先候选列表。"""
        target_ids = {int(x) for x in (seg_ids or [])}
        cleaned_spk = str(speaker_name or "").strip()
        if cleaned_spk:
            self._speaker_tracker.record_used_name(cleaned_spk)
        with self._seg_lock:
            for s in self._segments:
                if int(s["id"]) in target_ids:
                    s["speaker"] = cleaned_spk
                    s["edited"] = True
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    def rename_speaker_globally(self, old_speaker_or_code: str, new_name: str) -> dict[str, Any]:
        """将全文所有匹配的代号（如 A/B/C/D）或旧名字一次性替换为具体人名，且后续同声纹自动生效。"""
        old_key = str(old_speaker_or_code or "").strip()
        target_name = str(new_name or "").strip()
        if not old_key or not target_name:
            return self.snapshot()
        self._speaker_tracker.record_used_name(target_name)
        if old_key.upper() in {"A", "B", "C", "D", "E", "F"} and len(old_key) == 1:
            self._speaker_tracker.set_cluster_alias(old_key.upper(), target_name)

        changed = 0
        with self._seg_lock:
            for s in self._segments:
                cur_spk = str(s.get("speaker") or "").strip()
                cur_cl = str(s.get("speaker_cluster") or "").strip()
                if cur_spk == old_key or (cur_cl == old_key and cur_spk in {"", old_key}):
                    s["speaker"] = target_name
                    s["edited"] = True
                    changed += 1
        snap = self.snapshot()
        snap["changed"] = changed
        self._emit("live_segments_changed", snap)
        return snap

    # ---------------- 交互修改操作（边录边改安全锁） ----------------

    def update_segment(self, seg_id: int, new_text: str) -> dict[str, Any]:
        cleaned = str(new_text or "").strip()
        with self._seg_lock:
            for s in self._segments:
                if int(s["id"]) == int(seg_id):
                    s["text"] = cleaned
                    s["edited"] = True
                    break
        return self.snapshot()

    def delete_segment(self, seg_id: int) -> dict[str, Any]:
        with self._seg_lock:
            self._segments = [s for s in self._segments if int(s["id"]) != int(seg_id)]
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    def merge_segment_up(self, seg_id: int) -> dict[str, Any]:
        """将指定段落合并到上一段。"""
        with self._seg_lock:
            idx = next((i for i, s in enumerate(self._segments) if int(s["id"]) == int(seg_id)), -1)
            if idx > 0:
                prev = self._segments[idx - 1]
                cur = self._segments[idx]
                joiner = "" if (not prev["text"] or prev["text"][-1] in "，。！？；：,.!?;:") else "，"
                if prev["text"].endswith("。"):
                    prev["text"] = prev["text"][:-1] + "，" + cur["text"]
                else:
                    prev["text"] = prev["text"] + joiner + cur["text"]
                prev["end"] = max(float(prev["end"]), float(cur["end"]))
                prev["edited"] = True
                self._segments.pop(idx)
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    def split_segment(self, seg_id: int, cursor_pos: int) -> dict[str, Any]:
        """在光标位置把一个段落拆分为两段，并按字数比例估算切分时间戳。"""
        with self._seg_lock:
            idx = next((i for i, s in enumerate(self._segments) if int(s["id"]) == int(seg_id)), -1)
            if idx >= 0:
                cur = self._segments[idx]
                txt = str(cur["text"] or "")
                pos = max(1, min(len(txt) - 1, int(cursor_pos))) if len(txt) >= 2 else 0
                if 0 < pos < len(txt):
                    left_txt = txt[:pos].strip()
                    right_txt = txt[pos:].strip()
                    if left_txt and right_txt:
                        ratio = pos / float(len(txt))
                        mid_t = round(float(cur["start"]) + (float(cur["end"]) - float(cur["start"])) * ratio, 2)
                        cur["text"] = left_txt
                        orig_end = float(cur["end"])
                        cur["end"] = mid_t
                        cur["edited"] = True
                        new_seg = {
                            "id": self._next_seg_id,
                            "start": mid_t,
                            "end": orig_end,
                            "speaker": str(cur.get("speaker") or ""),
                            "speaker_cluster": str(cur.get("speaker_cluster") or ""),
                            "text": right_txt,
                            "edited": True,
                        }
                        self._next_seg_id += 1
                        self._segments.insert(idx + 1, new_seg)
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    def insert_manual_segment(self, after_seg_id: int | None, text: str, speaker: str = "") -> dict[str, Any]:
        """插入一段手工备注或补充句子（默认优先沿用上一段已填的说话人）。"""
        cleaned = str(text or "").strip()
        if not cleaned:
            return self.snapshot()
        with self._seg_lock:
            cur_t = self.duration_sec
            idx = len(self._segments)
            start_t = self._segments[-1]["end"] if self._segments else max(0.0, cur_t)
            inherited_spk = str(speaker or "").strip()
            if not inherited_spk and self._segments:
                inherited_spk = str(self._segments[-1].get("speaker") or "")
            if after_seg_id is not None:
                found = next((i for i, s in enumerate(self._segments) if int(s["id"]) == int(after_seg_id)), -1)
                if found >= 0:
                    idx = found + 1
                    start_t = float(self._segments[found]["end"])
                    if not speaker:
                        inherited_spk = str(self._segments[found].get("speaker") or inherited_spk)
            if inherited_spk:
                self._speaker_tracker.record_used_name(inherited_spk)
            new_seg = {
                "id": self._next_seg_id,
                "start": round(float(start_t), 2),
                "end": round(float(start_t), 2),
                "speaker": inherited_spk,
                "speaker_cluster": "",
                "text": cleaned,
                "edited": True,
            }
            self._next_seg_id += 1
            self._segments.insert(idx, new_seg)
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    def replace_text(self, find_str: str, replace_str: str) -> dict[str, Any]:
        """全文查找替换错别字或人名/术语。"""
        needle = str(find_str or "")
        if not needle:
            return {"replaced": 0, **self.snapshot()}
        count = 0
        with self._seg_lock:
            for s in self._segments:
                old = str(s.get("text") or "")
                if needle in old:
                    hits = old.count(needle)
                    s["text"] = old.replace(needle, str(replace_str or ""))
                    s["edited"] = True
                    count += hits
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return {"replaced": count, **snap}

    def sync_from_fulltext(self, full_text: str) -> dict[str, Any]:
        """当用户在「全文自由编辑视图」直接修改整篇文本时，智能解析 `说话人：正文` 并保留已有时间轴。"""
        lines = [ln.strip() for ln in str(full_text or "").splitlines() if ln.strip()]
        with self._seg_lock:
            old_segs = list(self._segments)
            new_segs: list[dict[str, Any]] = []
            dur = self.duration_sec
            for i, line in enumerate(lines):
                parsed_spk = ""
                parsed_txt = line
                for sep in ("：", ":"):
                    if sep in line:
                        cand_spk, cand_rest = line.split(sep, 1)
                        if 0 < len(cand_spk.strip()) <= 16 and cand_rest.strip():
                            parsed_spk = cand_spk.strip()
                            parsed_txt = cand_rest.strip()
                        break
                if parsed_spk:
                    self._speaker_tracker.record_used_name(parsed_spk)

                if i < len(old_segs):
                    base = dict(old_segs[i])
                    new_spk = parsed_spk if parsed_spk else str(base.get("speaker") or "")
                    if base["text"] != parsed_txt or str(base.get("speaker") or "") != new_spk:
                        base["text"] = parsed_txt
                        base["speaker"] = new_spk
                        base["edited"] = True
                    new_segs.append(base)
                else:
                    last_end = float(new_segs[-1]["end"]) if new_segs else 0.0
                    new_segs.append(
                        {
                            "id": self._next_seg_id,
                            "start": round(last_end, 2),
                            "end": round(max(last_end, dur), 2),
                            "speaker": parsed_spk,
                            "speaker_cluster": "",
                            "text": parsed_txt,
                            "edited": True,
                        }
                    )
                    self._next_seg_id += 1
            self._segments = new_segs
        snap = self.snapshot()
        self._emit("live_segments_changed", snap)
        return snap

    # ---------------- 导出保存 WAV + JSON / TXT / SRT ----------------

    def export_session(
        self,
        *,
        preferred_dir: str | Path | None = None,
        title: str = "",
        formats: list[str] | None = None,
        save_wav: bool = True,
        model_key: str = "paraformer-zh",
    ) -> dict[str, Any]:
        fmts = [f.lower() for f in (formats or ["json", "txt"]) if f.lower() in {"json", "txt", "srt"}]
        if not fmts:
            fmts = ["json"]

        target_base = Path(preferred_dir) if (preferred_dir and str(preferred_dir).strip()) else recordings_dir()
        out_dir = pick_output_dir(target_base)

        stamp = self._started_at_wall or datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = safe_stem(title) if title.strip() else f"实时转写_{stamp}"
        # 防止覆盖同名历史记录
        if (out_dir / f"{stem}.json").exists() and not title.strip():
            stem = f"{stem}_{int(time.time()) % 1000}"

        wav_path = out_dir / f"{stem}.wav"
        written_wav: Path | None = None
        with self._rec_lock:
            has_audio = len(self._rec_int16_chunks) > 0
            total_samples = self._total_samples
            if save_wav and has_audio:
                pcm_all = np.concatenate(self._rec_int16_chunks).astype(np.float32) / 32767.0
                written_wav = save_wav_16k(pcm_all, wav_path)

        with self._seg_lock:
            segs_copy = [dict(s) for s in self._segments if str(s.get("text") or "").strip()]

        dur = round(float(total_samples) / float(SAMPLE_RATE), 2)
        if dur <= 0 and segs_copy:
            dur = round(max(float(s["end"]) for s in segs_copy), 2)

        model_title = (
            self._transcriber.spec.title
            if self._transcriber is not None
            else model_key
        )
        res = TranscriptionResult(
            segments=[
                Segment(
                    start=float(s["start"]),
                    end=float(s["end"]),
                    text=str(s["text"]),
                    speaker=str(s.get("speaker") or ""),
                    speaker_cluster=str(s.get("speaker_cluster") or ""),
                )
                for s in segs_copy
            ],
            duration_sec=dur,
            elapsed_sec=0.0,
            model_key=model_key,
            model_title=model_title,
            language="zh",
        )
        doc = build_document(res, written_wav or wav_path)
        doc = apply_edited_segments(doc, segs_copy)

        saved_files: list[str] = []
        if written_wav is not None:
            saved_files.append(str(written_wav))

        json_path = out_dir / f"{stem}.json"
        if "json" in fmts:
            write_json(doc, json_path)
            saved_files.append(str(json_path))
        if "txt" in fmts:
            txt_path = out_dir / f"{stem}.txt"
            txt_path.write_text(to_txt(segs_copy), encoding="utf-8")
            saved_files.append(str(txt_path))
        if "srt" in fmts:
            srt_path = out_dir / f"{stem}.srt"
            srt_path.write_text(to_srt(segs_copy), encoding="utf-8")
            saved_files.append(str(srt_path))

        return {
            "status": "ok",
            "output_dir": str(out_dir),
            "json_path": str(json_path) if "json" in fmts else "",
            "wav_path": str(written_wav) if written_wav else "",
            "files": saved_files,
            "segment_count": len(segs_copy),
            "character_count": sum(len(s["text"]) for s in segs_copy),
        }
