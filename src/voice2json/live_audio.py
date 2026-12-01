"""Windows 实时音频采集：支持麦克风、电脑系统声音（WASAPI Loopback 内录）及双向混合录音。"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable

import numpy as np

from .audio import SAMPLE_RATE, resample_linear

try:
    import pyaudiowpatch as pyaudio
except ImportError:  # pragma: no cover
    pyaudio = None  # type: ignore[assignment]


class LiveAudioError(RuntimeError):
    """实时音频设备打开或读取失败。"""


def _downmix_mono(raw_bytes: bytes, channels: int) -> np.ndarray:
    samples = np.frombuffer(raw_bytes, dtype=np.float32)
    if channels <= 1 or samples.size == 0:
        return samples.copy()
    usable = (samples.size // channels) * channels
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    frames = samples[:usable].reshape(-1, channels)
    if channels == 2:
        return frames.mean(axis=1).astype(np.float32, copy=False)
    # 针对 7.1 虚拟环绕声设备（如 THX Spatial Audio 8 声道）：立体声主要在前左/前右（0,1）及中置（2），全声道求均值会衰减音量
    front = frames[:, :2].mean(axis=1)
    if channels >= 3:
        front = front + 0.5 * frames[:, 2]
    return np.clip(front, -1.0, 1.0).astype(np.float32, copy=False)


def list_audio_devices() -> dict[str, list[dict[str, Any]]]:
    """枚举本机可用的麦克风输入设备与 WASAPI 系统内录（Loopback）设备。"""
    if pyaudio is None:
        return {"inputs": [], "loopbacks": []}

    pa = pyaudio.PyAudio()
    try:
        wasapi_idx: int | None = None
        default_in_idx: int = -1
        default_out_idx: int = -1
        try:
            wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            wasapi_idx = int(wasapi_info["index"])
            default_in_idx = int(wasapi_info.get("defaultInputDevice", -1))
            default_out_idx = int(wasapi_info.get("defaultOutputDevice", -1))
        except Exception:
            try:
                default_in_idx = int(pa.get_default_input_device_info()["index"])
            except Exception:
                pass

        default_out_name = ""
        if default_out_idx >= 0:
            try:
                default_out_name = str(pa.get_device_info_by_index(default_out_idx).get("name") or "")
            except Exception:
                pass

        inputs: list[dict[str, Any]] = []
        loopbacks: list[dict[str, Any]] = []

        total = pa.get_device_count()
        for i in range(total):
            info = pa.get_device_info_by_index(i)
            host_api = int(info.get("hostApi", -1))
            if wasapi_idx is not None and host_api != wasapi_idx:
                continue
            max_in = int(info.get("maxInputChannels") or 0)
            if max_in <= 0:
                continue
            is_loop = bool(info.get("isLoopbackDevice", False))
            name = str(info.get("name") or f"Device {i}")
            sr = int(round(float(info.get("defaultSampleRate") or 48000)))
            entry = {
                "id": i,
                "name": name,
                "channels": max_in,
                "sample_rate": sr,
                "is_loopback": is_loop,
                "is_default": False,
            }
            if is_loop:
                if default_out_name and name.startswith(default_out_name):
                    entry["is_default"] = True
                loopbacks.append(entry)
            else:
                if i == default_in_idx:
                    entry["is_default"] = True
                inputs.append(entry)

        # 若 WASAPI 未找到普通麦克风，回退枚举默认 HostAPI 输入设备
        if not inputs:
            for i in range(total):
                info = pa.get_device_info_by_index(i)
                if int(info.get("maxInputChannels") or 0) > 0 and not info.get("isLoopbackDevice", False):
                    inputs.append(
                        {
                            "id": i,
                            "name": str(info.get("name") or f"Input {i}"),
                            "channels": int(info["maxInputChannels"]),
                            "sample_rate": int(round(float(info.get("defaultSampleRate") or 16000))),
                            "is_loopback": False,
                            "is_default": i == default_in_idx,
                        }
                    )

        if inputs and not any(d["is_default"] for d in inputs):
            inputs[0]["is_default"] = True
        if loopbacks and not any(d["is_default"] for d in loopbacks):
            loopbacks[0]["is_default"] = True

        # 默认设备排在最前面
        inputs.sort(key=lambda d: (0 if d["is_default"] else 1, d["id"]))
        loopbacks.sort(key=lambda d: (0 if d["is_default"] else 1, d["id"]))
        return {"inputs": inputs, "loopbacks": loopbacks}
    finally:
        pa.terminate()


class _SingleEndpointCapture:
    """单个 PortAudio 端点非阻塞采集器，自动重采样为 16kHz 单声道 float32。"""

    def __init__(self, pa: Any, device_index: int, is_loopback: bool) -> None:
        self._pa = pa
        self.device_index = device_index
        self.is_loopback = is_loopback
        info = pa.get_device_info_by_index(device_index)
        self.device_name = str(info.get("name") or f"Device {device_index}")
        max_ch = max(1, int(info.get("maxInputChannels") or 1))
        self.channels = max_ch if is_loopback else min(2, max_ch)
        self.src_rate = int(round(float(info.get("defaultSampleRate") or 48000)))
        self.frames_per_buffer = max(256, int(self.src_rate * 0.04))  # 40ms 帧

        self._buf_lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self.last_callback_ts = time.monotonic()
        self._stream: Any = None

    def start(self) -> None:
        def _cb(in_data: bytes | None, _frame_count: int, _time_info: Any, _status: int):
            self.last_callback_ts = time.monotonic()
            if in_data:
                mono = _downmix_mono(in_data, self.channels)
                if mono.size > 0:
                    s16k = (
                        resample_linear(mono, self.src_rate, SAMPLE_RATE)
                        if self.src_rate != SAMPLE_RATE
                        else mono
                    )
                    with self._buf_lock:
                        self._chunks.append(s16k)
            return (None, pyaudio.paContinue)

        # 依次尝试打开，兼容部分声卡仅支持单声道或特定通道数的情况
        channel_candidates = list(dict.fromkeys([self.channels, 2, 1]))
        last_exc: Exception | None = None
        for ch in channel_candidates:
            try:
                self.channels = ch
                self._stream = self._pa.open(
                    format=pyaudio.paFloat32,
                    channels=ch,
                    rate=self.src_rate,
                    input=True,
                    input_device_index=self.device_index,
                    frames_per_buffer=self.frames_per_buffer,
                    stream_callback=_cb,
                )
                self._stream.start_stream()
                self.last_callback_ts = time.monotonic()
                return
            except Exception as exc:
                last_exc = exc
        raise LiveAudioError(f"无法打开音频设备「{self.device_name}」：{last_exc}")

    def drain_16k(self) -> np.ndarray:
        with self._buf_lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            out = np.concatenate(self._chunks) if len(self._chunks) > 1 else self._chunks[0]
            self._chunks.clear()
            return out

    def close(self) -> None:
        if self._stream is not None:
            try:
                if self._stream.is_active():
                    self._stream.stop_stream()
            except Exception:
                pass
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None


class AudioCaptureStream:
    """统一管理 `mic` / `loopback` / `both` 三种音源模式，持续回调输出 16kHz 单声道 float32 块。"""

    def __init__(
        self,
        source_mode: str = "mic",
        mic_device_id: int | None = None,
        loopback_device_id: int | None = None,
        on_samples: Callable[[np.ndarray], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        if pyaudio is None:
            raise LiveAudioError("缺少 PyAudioWPatch 组件，无法采集实时音频。")
        self.source_mode = source_mode if source_mode in {"mic", "loopback", "both"} else "mic"
        self.mic_device_id = mic_device_id
        self.loopback_device_id = loopback_device_id
        self.on_samples = on_samples
        self.on_error = on_error

        self._pa: Any = None
        self._mic: _SingleEndpointCapture | None = None
        self._loop: _SingleEndpointCapture | None = None
        self._stop_ev = threading.Event()
        self._paused = False
        self._thread: threading.Thread | None = None
        self.active_description = ""
        self.last_dominant_source = ""

    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)

    def _resolve_device(self, candidates: list[dict[str, Any]], requested_id: int | None, kind_label: str) -> int:
        if not candidates:
            raise LiveAudioError(f"未检测到可用的{kind_label}设备，请检查系统声音设置。")
        if requested_id is not None and requested_id >= 0:
            for d in candidates:
                if int(d["id"]) == int(requested_id):
                    return int(d["id"])
        for d in candidates:
            if d.get("is_default"):
                return int(d["id"])
        return int(candidates[0]["id"])

    def start(self) -> str:
        devs = list_audio_devices()
        self._pa = pyaudio.PyAudio()
        labels: list[str] = []
        try:
            if self.source_mode in {"mic", "both"}:
                mid = self._resolve_device(devs["inputs"], self.mic_device_id, "麦克风")
                self._mic = _SingleEndpointCapture(self._pa, mid, is_loopback=False)
                self._mic.start()
                labels.append(f"麦克风: {self._mic.device_name}")

            if self.source_mode in {"loopback", "both"}:
                lid = self._resolve_device(devs["loopbacks"], self.loopback_device_id, "电脑系统内录")
                self._loop = _SingleEndpointCapture(self._pa, lid, is_loopback=True)
                self._loop.start()
                labels.append(f"系统声音: {self._loop.device_name}")
        except Exception:
            self.stop()
            raise

        self.active_description = " + ".join(labels)
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._pump_loop, name="v2j-audio-pump", daemon=True)
        self._thread.start()
        return self.active_description

    def _pump_loop(self) -> None:
        loop_rem = np.zeros(0, dtype=np.float32)
        last_emit = time.monotonic()
        try:
            while not self._stop_ev.wait(0.045):
                now = time.monotonic()
                mic_chunk = self._mic.drain_16k() if self._mic is not None else np.zeros(0, dtype=np.float32)
                lp_chunk = self._loop.drain_16k() if self._loop is not None else np.zeros(0, dtype=np.float32)

                if self._paused:
                    loop_rem = np.zeros(0, dtype=np.float32)
                    last_emit = now
                    continue

                if self.source_mode == "mic":
                    out = mic_chunk
                elif self.source_mode == "loopback":
                    if lp_chunk.size > 0:
                        out = lp_chunk
                        last_emit = now
                    elif self._loop is not None and (now - self._loop.last_callback_ts) >= 0.10:
                        # Windows WASAPI 内录在系统静音时不触发回调：自动补零样本，保证 VAD 及时断句且录音时间轴准确
                        dt = min(0.20, max(0.04, now - last_emit))
                        out = np.zeros(int(round(dt * SAMPLE_RATE)), dtype=np.float32)
                        last_emit = now
                    else:
                        out = np.zeros(0, dtype=np.float32)
                else:
                    # 双向混录模式：以麦克风连续时钟为主轴叠加内录缓冲
                    if lp_chunk.size > 0:
                        loop_rem = np.concatenate([loop_rem, lp_chunk]) if loop_rem.size else lp_chunk
                    if mic_chunk.size > 0:
                        n = mic_chunk.size
                        if loop_rem.size >= n:
                            lp_part = loop_rem[:n]
                            loop_rem = loop_rem[n:]
                        elif loop_rem.size > 0:
                            lp_part = np.zeros(n, dtype=np.float32)
                            lp_part[: loop_rem.size] = loop_rem
                            loop_rem = np.zeros(0, dtype=np.float32)
                        else:
                            lp_part = np.zeros(n, dtype=np.float32)
                        mic_e = float(np.sqrt(np.mean(mic_chunk * mic_chunk)))
                        lp_e = float(np.sqrt(np.mean(lp_part * lp_part)))
                        if mic_e > 0.012 and mic_e > lp_e * 1.25:
                            self.last_dominant_source = "mic"
                        elif lp_e > 0.012 and lp_e > mic_e * 1.25:
                            self.last_dominant_source = "loopback"
                        out = np.clip(mic_chunk + lp_part * 0.92, -1.0, 1.0)
                    elif loop_rem.size >= int(SAMPLE_RATE * 0.08):
                        out = loop_rem
                        loop_rem = np.zeros(0, dtype=np.float32)
                    else:
                        out = np.zeros(0, dtype=np.float32)

                if out.size > 0 and self.on_samples is not None:
                    self.on_samples(out)
        except Exception as exc:  # pragma: no cover
            if self.on_error:
                self.on_error(str(exc))

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.2)
        self._thread = None
        if self._mic is not None:
            self._mic.close()
            self._mic = None
        if self._loop is not None:
            self._loop.close()
            self._loop = None
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None
