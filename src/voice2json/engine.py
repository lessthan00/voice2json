"""sherpa-onnx 转写引擎：VAD 切句 → Paraformer/SenseVoice 识别 → 标点恢复。

设计取舍：
- 不做说话人分离（按需求），段落边界由 VAD 的自然停顿决定；
- 纯 CPU onnxruntime，单文件 exe 可迁移；
- 时间戳取 VAD 段的起点/终点，精度到 0.01s。
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import sherpa_onnx

from .audio import AudioError, decode_to_wav, load_audio_16k, probe_duration
from .models import MODELS, ModelSpec, ModelStore

ProgressFn = Callable[[float, str], None]  # 0-100, 阶段描述


class TranscriptionError(RuntimeError):
    """转写过程中的可预期错误。"""


class ModelMissingError(TranscriptionError):
    def __init__(self, model_key: str, missing: list[str]):
        self.model_key = model_key
        self.missing = missing
        super().__init__("模型文件缺失：" + "、".join(missing))


class CancelledError(RuntimeError):
    """用户取消。"""


@dataclass
class Segment:
    start: float
    end: float
    text: str


@dataclass
class TranscriptionResult:
    segments: list[Segment]
    duration_sec: float
    elapsed_sec: float
    model_key: str
    model_title: str
    language: str = "zh"
    warnings: list[str] = field(default_factory=list)
    sample_rate: int = 16000

    @property
    def text(self) -> str:
        return "\n".join(s.text for s in self.segments if s.text)

    @property
    def character_count(self) -> int:
        return sum(len(s.text) for s in self.segments)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise CancelledError("已取消")


class Transcriber:
    """一个模型实例可复用多次转写。"""

    def __init__(
        self,
        model_key: str | None = None,
        models_root: str | Path | None = None,
        num_threads: int = 0,
        use_itn: bool = True,
        enable_punct: bool = True,
        max_segment_sec: float = 20.0,
        min_silence_sec: float = 0.35,
        log: Callable[[str], None] | None = None,
    ):
        self.store = ModelStore(models_root)
        self.model_key = model_key or next(iter(MODELS))
        if self.model_key not in MODELS:
            raise TranscriptionError(f"未知模型: {self.model_key}")
        self.spec: ModelSpec = MODELS[self.model_key]
        self.num_threads = num_threads or max(1, min(4, (os.cpu_count() or 4) // 2))
        self.use_itn = use_itn
        self.enable_punct = enable_punct
        self.max_segment_sec = max_segment_sec
        self.min_silence_sec = min_silence_sec
        self.log = log or (lambda _msg: None)

        self._recognizer = None
        self._vad = None
        self._punc = None
        self._loaded = False

    # ---------- 加载 ----------
    def load(self) -> None:
        if self._loaded:
            return
        missing = self.store.missing(self.model_key, include_aux=False)
        if self.enable_punct:
            punc_dir = self.store.root / "punct"
            need_punc = [punc_dir / "model.onnx", punc_dir / "tokens.json"]
            missing += [p.name for p in need_punc if not p.is_file() or p.stat().st_size == 0]
        vad_path = self.store.root / "silero_vad.onnx"
        if not vad_path.is_file() or vad_path.stat().st_size == 0:
            missing.append("silero_vad.onnx")
        if missing:
            raise ModelMissingError(self.model_key, missing)

        self.log("加载 VAD 模型…")
        self._vad = self._build_vad(vad_path)

        self.log(f"加载识别模型 {self.spec.title}…")
        model_path = self.store.model_path(self.model_key, "model.int8.onnx")
        tokens_path = self.store.model_path(self.model_key, "tokens.txt")
        if self.spec.kind == "paraformer":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
                paraformer=str(model_path),
                tokens=str(tokens_path),
                num_threads=self.num_threads,
                sample_rate=16000,
                feature_dim=80,
                decoding_method="greedy_search",
                debug=False,
                provider="cpu",
            )
        elif self.spec.kind == "sense_voice":
            try:
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model_path),
                    tokens=str(tokens_path),
                    num_threads=self.num_threads,
                    use_itn=self.use_itn,
                    language="auto",
                    debug=False,
                    provider="cpu",
                )
            except TypeError:
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model_path),
                    tokens=str(tokens_path),
                    num_threads=self.num_threads,
                    use_itn=self.use_itn,
                    debug=False,
                    provider="cpu",
                )
        else:
            raise TranscriptionError(f"不支持的模型类型: {self.spec.kind}")

        if self.enable_punct:
            self.log("加载标点模型…")
            config = sherpa_onnx.OfflinePunctuationConfig()
            config.model.ct_transformer = str(self.store.root / "punct" / "model.onnx")
            config.model.num_threads = max(1, min(2, self.num_threads))
            config.model.debug = False
            config.model.provider = "cpu"
            self._punc = sherpa_onnx.OfflinePunctuation(config)

        self._loaded = True
        self.log("模型加载完成。")

    def _build_vad(self, vad_path: Path):
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(vad_path)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = self.min_silence_sec
        config.silero_vad.min_speech_duration = 0.12
        config.silero_vad.max_speech_duration = self.max_segment_sec
        config.sample_rate = 16000
        config.num_threads = 1
        config.provider = "cpu"
        try:
            return sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
        except TypeError:
            return sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)

    # ---------- 转写 ----------
    def transcribe(self, path: str | Path, progress: ProgressFn | None = None,
                   cancel: threading.Event | None = None) -> TranscriptionResult:
        if not self._loaded:
            self.load()
        path = Path(path)
        self.log(f"处理文件：{path.name}")

        def report(pct: float, stage: str) -> None:
            if progress:
                progress(max(0.0, min(100.0, pct)), stage)

        started = time.monotonic()
        report(1.0, "读取音频")
        _check_cancel(cancel)

        source_duration = probe_duration(path) or 0.0
        with tempfile.TemporaryDirectory(prefix="v2j-", dir=None) as tmp:
            wav_path = Path(tmp) / "audio16k.wav"
            report(3.0, "转换音频")
            decode_to_wav(path, wav_path)
            _check_cancel(cancel)

            report(8.0, "分析音频")
            samples, duration = load_audio_16k(wav_path)
            if duration <= 0:
                raise TranscriptionError("音频时长为 0，无法转写")
            if source_duration <= 0:
                source_duration = duration

            segments: list[Segment] = []
            warnings: list[str] = []
            self._vad.reset()
            window = int(self._vad.config.silero_vad.window_size) or 512
            total_samples = samples.size
            last_report = 0.0

            def drain() -> None:
                while not self._vad.empty():
                    _check_cancel(cancel)
                    speech = self._vad.front
                    start = float(speech.start) / 16000.0
                    audio = np.asarray(speech.samples, dtype=np.float32)
                    end = start + audio.size / 16000.0
                    text = self._decode(audio)
                    if text:
                        segments.append(Segment(start=round(start, 2), end=round(end, 2), text=text))
                    self._vad.pop()

            for offset in range(0, total_samples, window):
                _check_cancel(cancel)
                self._vad.accept_waveform(samples[offset:offset + window])
                drain()
                processed = min(offset + window, total_samples)
                pct = 8.0 + 82.0 * processed / max(total_samples, 1)
                now = time.monotonic()
                if now - last_report > 0.25:
                    last_report = now
                    report(pct, f"识别中 {processed / 16000:.0f}s / {duration:.0f}s")

            self._vad.flush()
            drain()

        if not segments:
            warnings.append("没有检测到有效语音，可能是纯音乐、静音或音量过低。")
        report(96.0, "整理结果")
        elapsed = time.monotonic() - started
        language = "zh"
        if self.spec.kind == "sense_voice":
            language = "auto"
        report(100.0, "完成")

        return TranscriptionResult(
            segments=segments,
            duration_sec=round(source_duration or duration, 2),
            elapsed_sec=round(elapsed, 2),
            model_key=self.model_key,
            model_title=self.spec.title,
            language=language,
            warnings=warnings,
        )

    def _decode(self, audio: np.ndarray) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(16000, audio)
        self._recognizer.decode_stream(stream)
        text = (stream.result.text or "").strip()
        if not text:
            return ""
        if self._punc is not None:
            try:
                text = self._punc.add_punctuation(text).strip() or text
            except Exception:  # noqa: BLE001 - 标点失败不应中断转写
                pass
        return text
