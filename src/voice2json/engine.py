"""sherpa-onnx 转写引擎：VAD 切句 → Paraformer/SenseVoice 识别 → 标点恢复。

同时为「文件离线批量转写」与「实时流式预览 + 断句精修」提供线程安全的底层推理池。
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

from .audio import SAMPLE_RATE, AudioError, decode_to_wav, load_audio_16k, probe_duration
from .models import MODELS, ModelSpec, ModelStore
from .speaker import SpeakerTracker

ProgressFn = Callable[[float, str], None]

#: models.py 中的 kind → engine 里已实现的识别器构造方式
SUPPORTED_KINDS = frozenset({"paraformer", "sense_voice", "paraformer_streaming", "funasr_nano"})


class TranscriptionError(RuntimeError):
    """转写过程中的可预期错误。"""


class ModelMissingError(TranscriptionError):
    def __init__(self, model_key: str, missing: list[str]) -> None:
        self.model_key = model_key
        self.missing = missing
        super().__init__("模型文件缺失：" + "、".join(missing))


class CancelledError(TranscriptionError):
    """用户取消。"""


@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str = ""
    speaker_cluster: str = ""


def format_segment_line(speaker: str, text: str) -> str:
    spk = (speaker or "").strip()
    txt = (text or "").strip()
    if not txt:
        return ""
    return f"{spk}：{txt}" if spk else txt


@dataclass
class TranscriptionResult:
    segments: list[Segment]
    duration_sec: float
    elapsed_sec: float
    model_key: str
    model_title: str
    language: str = "zh"
    warnings: list[str] = field(default_factory=list)
    sample_rate: int = SAMPLE_RATE

    @property
    def text(self) -> str:
        return "\n".join(format_segment_line(s.speaker, s.text) for s in self.segments if s.text)

    @property
    def character_count(self) -> int:
        return sum(len(s.text) for s in self.segments)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise CancelledError("已取消")


class Transcriber:
    """单个模型实例，线程安全，可同时复用于文件转写、窗口实时转写与全局热键语音输入。"""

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
    ) -> None:
        self.store = ModelStore(models_root)
        self.model_key = model_key or next(iter(MODELS))
        if self.model_key not in MODELS:
            raise TranscriptionError(f"未知模型: {self.model_key}")
        self.spec: ModelSpec = MODELS[self.model_key]
        cpu = os.cpu_count() or 4
        self.num_threads = num_threads if num_threads > 0 else max(1, min(4, cpu // 2))
        self.use_itn = use_itn
        self.enable_punct = enable_punct
        self.max_segment_sec = max_segment_sec
        self.min_silence_sec = min_silence_sec
        self.log = log or (lambda _msg: None)

        self._recognizer: sherpa_onnx.OfflineRecognizer | None = None
        self._online: sherpa_onnx.OnlineRecognizer | None = None
        self._vad: sherpa_onnx.VoiceActivityDetector | None = None
        self._punc: sherpa_onnx.OfflinePunctuation | None = None
        self._loaded = False
        self._load_lock = threading.Lock()
        self._decode_lock = threading.Lock()

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> None:
        with self._load_lock:
            if self._loaded:
                return
            missing = self.store.missing(self.model_key, include_aux=self.enable_punct)
            if missing:
                raise ModelMissingError(self.model_key, missing)

            vad_path = self.store.root / "silero_vad.onnx"
            self.log("加载 VAD 模型…")
            self._vad = self.create_vad(
                min_silence_sec=self.min_silence_sec,
                max_segment_sec=self.max_segment_sec,
                vad_path=vad_path,
            )

            self.log(f"加载识别模型 {self.spec.title}…")
            tokens_file = str(self.store.model_path(self.model_key, "tokens.txt"))
            kind = self.spec.kind

            if kind == "paraformer":
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
                    paraformer=str(self.store.model_path(self.model_key, "model.int8.onnx")),
                    tokens=tokens_file,
                    num_threads=self.num_threads,
                    sample_rate=SAMPLE_RATE,
                    feature_dim=80,
                    decoding_method="greedy_search",
                    debug=False,
                    provider="cpu",
                )
            elif kind == "paraformer_streaming":
                self._online = sherpa_onnx.OnlineRecognizer.from_paraformer(
                    tokens=tokens_file,
                    encoder=str(self.store.model_path(self.model_key, "encoder.int8.onnx")),
                    decoder=str(self.store.model_path(self.model_key, "decoder.int8.onnx")),
                    num_threads=self.num_threads,
                    sample_rate=SAMPLE_RATE,
                    feature_dim=80,
                    decoding_method="greedy_search",
                    debug=False,
                    provider="cpu",
                )
            elif kind == "funasr_nano":
                model_dir = self.store.model_dir(self.model_key)
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_funasr_nano(
                    encoder_adaptor=str(model_dir / "encoder_adaptor.int8.onnx"),
                    llm=str(model_dir / "llm.int8.onnx"),
                    embedding=str(model_dir / "embedding.int8.onnx"),
                    tokenizer=str(model_dir / "Qwen3-0.6B"),
                    num_threads=self.num_threads,
                    sample_rate=SAMPLE_RATE,
                    feature_dim=80,
                    decoding_method="greedy_search",
                    debug=False,
                    provider="cpu",
                    itn=True,
                    # 512 时短音频容易退化成复读，128 足够且稳定
                    max_new_tokens=128,
                )
            elif kind == "sense_voice":
                try:
                    self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                        model=str(self.store.model_path(self.model_key, "model.int8.onnx")),
                        tokens=tokens_file,
                        num_threads=self.num_threads,
                        use_itn=self.use_itn,
                        language="auto",
                        debug=False,
                        provider="cpu",
                    )
                except TypeError:
                    self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                        model=str(self.store.model_path(self.model_key, "model.int8.onnx")),
                        tokens=tokens_file,
                        num_threads=self.num_threads,
                        use_itn=self.use_itn,
                        debug=False,
                        provider="cpu",
                    )
            else:
                raise TranscriptionError(
                    f"不支持的模型类型: {kind}（已支持：{', '.join(sorted(SUPPORTED_KINDS))}）"
                )

            if self.enable_punct:
                punct_onnx = self.store.root / "punct" / "model.onnx"
                if punct_onnx.is_file() and punct_onnx.stat().st_size > 0:
                    self.log("加载标点模型…")
                    p_cfg = sherpa_onnx.OfflinePunctuationConfig()
                    p_cfg.model.ct_transformer = str(punct_onnx)
                    p_cfg.model.num_threads = max(1, min(2, self.num_threads))
                    p_cfg.model.debug = False
                    p_cfg.model.provider = "cpu"
                    self._punc = sherpa_onnx.OfflinePunctuation(p_cfg)

            self._loaded = True
            self.log("模型加载完成。")

    def create_vad(
        self,
        min_silence_sec: float | None = None,
        max_segment_sec: float | None = None,
        min_speech_sec: float = 0.12,
        threshold: float = 0.45,
        vad_path: Path | None = None,
    ) -> sherpa_onnx.VoiceActivityDetector:
        """创建独立的 Silero VAD 实例（实时录音会话拥有各自独立的 VAD 状态机）。"""
        vpath = vad_path or (self.store.root / "silero_vad.onnx")
        if not vpath.is_file():
            raise ModelMissingError(self.model_key, ["silero_vad.onnx"])
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(vpath)
        cfg.silero_vad.threshold = threshold
        cfg.silero_vad.min_silence_duration = (
            min_silence_sec if min_silence_sec is not None else self.min_silence_sec
        )
        cfg.silero_vad.min_speech_duration = min_speech_sec
        cfg.silero_vad.max_speech_duration = (
            max_segment_sec if max_segment_sec is not None else self.max_segment_sec
        )
        cfg.sample_rate = SAMPLE_RATE
        cfg.num_threads = 1
        cfg.provider = "cpu"
        try:
            return sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
        except TypeError:
            return sherpa_onnx.VoiceActivityDetector(cfg, 30)

    def decode_samples(
        self,
        audio: np.ndarray,
        apply_punct: bool | None = None,
        replacements: dict[str, str] | None = None,
    ) -> str:
        """线程安全解码一段 16kHz float32 单声道样本。实时草稿预览可传 apply_punct=False 提速。"""
        if not self._loaded:
            self.load()
        if self._recognizer is None and self._online is None:
            raise TranscriptionError("识别器未初始化")
        if audio.size < int(SAMPLE_RATE * 0.08):
            return ""
        samples = np.asarray(audio, dtype=np.float32)
        use_punct = self.enable_punct if apply_punct is None else (apply_punct and self.enable_punct)
        if self.spec.kind == "funasr_nano":
            # LLM 后端自带标点，再叠 CT-Transformer 会出现「，，」「，。」
            use_punct = False
        with self._decode_lock:
            if self._online is not None:
                stream = self._online.create_stream()
                # 流式模型按块解码，尾部补 0.66s 静音让最后一块吐出
                tail = np.zeros(int(SAMPLE_RATE * 0.66), dtype=np.float32)
                stream.accept_waveform(SAMPLE_RATE, np.concatenate([samples, tail]))
                while self._online.is_ready(stream):
                    self._online.decode_stream(stream)
                raw = self._online.get_result(stream)
                text = (raw if isinstance(raw, str) else getattr(raw, "text", "") or "").strip()
            else:
                assert self._recognizer is not None
                stream = self._recognizer.create_stream()
                stream.accept_waveform(SAMPLE_RATE, samples)
                self._recognizer.decode_stream(stream)
                text = (stream.result.text or "").strip()
            if text and use_punct and self._punc is not None:
                try:
                    text = self._punc.add_punctuation(text).strip()
                except Exception:
                    pass
        if text and replacements:
            for wrong, right in replacements.items():
                if wrong:
                    text = text.replace(wrong, right)
        return text

    def _decode(self, audio: np.ndarray) -> str:
        return self.decode_samples(audio, apply_punct=None)

    def transcribe(
        self,
        path: str | Path,
        progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
        replacements: dict[str, str] | None = None,
    ) -> TranscriptionResult:
        if not self._loaded:
            self.load()
        assert self._vad is not None

        src = Path(path)
        self.log(f"处理文件：{src.name}")
        t0 = time.monotonic()

        def report(pct: float, stage: str) -> None:
            if progress:
                progress(max(0.0, min(100.0, pct)), stage)

        _check_cancel(cancel)
        report(1.0, "读取音频")
        probed = probe_duration(src) or 0.0

        with tempfile.TemporaryDirectory(prefix="v2j-") as tmpdir:
            wav_path = Path(tmpdir) / "audio16k.wav"
            report(3.0, "转换音频")
            decode_to_wav(src, wav_path)
            _check_cancel(cancel)
            report(8.0, "分析音频")
            samples, duration = load_audio_16k(wav_path)

        if duration <= 0 or samples.size == 0:
            raise TranscriptionError("音频时长为 0，无法转写")

        total_dur = duration or probed
        self._vad.reset()
        window = int(self._vad.config.silero_vad.window_size) or 512
        segments: list[Segment] = []
        spk_tracker = SpeakerTracker(max_speakers=6)
        # LLM 系模型（Fun-ASR-Nano）在 2-3 秒的短句上容易幻觉，按 ≤18s 合并成块再解码
        merge_blocks = self.spec.kind == "funasr_nano"
        pending: list[tuple[float, float, np.ndarray]] = []
        block_span_sec = 30.0

        def emit(start_sec: float, end_sec: float, seg_samples: np.ndarray) -> None:
            text = self.decode_samples(seg_samples, replacements=replacements)
            if text:
                cl_code, spk_name = spk_tracker.assign(seg_samples, start_sec, end_sec)
                segments.append(
                    Segment(
                        start=round(start_sec, 2),
                        end=round(end_sec, 2),
                        text=text,
                        speaker=spk_name,
                        speaker_cluster=cl_code,
                    )
                )

        def flush_pending(force: bool) -> None:
            while pending:
                start_sec = pending[0][0]
                take: list[tuple[float, float, np.ndarray]] = []
                for item in pending:
                    if take and (item[1] - start_sec) > block_span_sec:
                        break
                    take.append(item)
                if not force and len(take) == len(pending):
                    return
                del pending[: len(take)]
                end_sec = take[-1][1]
                # 用原始音频切片（保留自然停顿），首尾补 0.5s 静音——LLM 后端在“砍头去尾”的
                # 纯语音片段上容易崩成复读，补静音后稳定
                lo = max(0, int(start_sec * SAMPLE_RATE))
                hi = min(samples.size, int(round(end_sec * SAMPLE_RATE)))
                pad = np.zeros(int(SAMPLE_RATE * 0.5), dtype=np.float32)
                emit(start_sec, end_sec, np.concatenate([pad, samples[lo:hi], pad]))

        def drain() -> None:
            while not self._vad.empty():
                _check_cancel(cancel)
                seg = self._vad.front
                start_sec = float(seg.start) / float(SAMPLE_RATE)
                seg_samples = np.asarray(seg.samples, dtype=np.float32)
                end_sec = start_sec + (float(seg_samples.size) / float(SAMPLE_RATE))
                self._vad.pop()
                if merge_blocks:
                    pending.append((start_sec, end_sec, seg_samples))
                    flush_pending(force=False)
                    continue
                emit(start_sec, end_sec, seg_samples)

        last_ui = 0.0
        for offset in range(0, samples.size, window):
            _check_cancel(cancel)
            chunk = samples[offset : offset + window]
            if chunk.size < window:
                padded = np.zeros(window, dtype=np.float32)
                padded[: chunk.size] = chunk
                chunk = padded
            self._vad.accept_waveform(chunk)
            drain()

            now = time.monotonic()
            if now - last_ui >= 0.25:
                last_ui = now
                cur_sec = float(offset) / float(SAMPLE_RATE)
                pct = 8.0 + 82.0 * min(1.0, cur_sec / max(0.1, total_dur))
                report(pct, f"识别中 {cur_sec:.0f}s / {total_dur:.0f}s")

        self._vad.flush()
        drain()
        flush_pending(force=True)

        warnings: list[str] = []
        if not segments:
            warnings.append("没有检测到有效语音，可能是纯音乐、静音或音量过低。")
        if merge_blocks:
            warnings.append("该模型按 ≤30 秒合并成块转写，时间轴粒度较粗。")

        report(96.0, "整理结果")
        elapsed = time.monotonic() - t0
        lang = self.spec.language
        report(100.0, "完成")
        return TranscriptionResult(
            segments=segments,
            duration_sec=round(total_dur, 2),
            elapsed_sec=round(elapsed, 2),
            model_key=self.model_key,
            model_title=self.spec.title,
            language=lang,
            warnings=warnings,
        )


class EngineCache:
    """进程内引擎缓存，避免在实时录音、全局热键与文件转写之间重复加载 ONNX 模型。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._instance: Transcriber | None = None
        self._signature: tuple | None = None

    def get(
        self,
        model_key: str,
        num_threads: int,
        enable_punct: bool,
        log: Callable[[str], None] | None = None,
    ) -> Transcriber:
        sig = (model_key, int(num_threads), bool(enable_punct))
        with self._lock:
            if self._instance is not None and self._signature == sig and self._instance.is_loaded:
                if log:
                    self._instance.log = log
                return self._instance
            inst = Transcriber(
                model_key=model_key,
                num_threads=num_threads,
                enable_punct=enable_punct,
                log=log,
            )
            inst.load()
            self._instance = inst
            self._signature = sig
            return inst


SHARED_ENGINE_CACHE = EngineCache()
