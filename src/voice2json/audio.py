"""音频探测、解码与重采样（FFmpeg 优先，WAV 可走 soundfile 兜底）。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from .paths import app_home, is_frozen, resource_dir

SAMPLE_RATE = 16000

AUDIO_EXTENSIONS = {
    ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".amr",
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".ts", ".3gp",
}

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".ts", ".3gp"}

_INVALID_FILENAME_CHARS = '<>:"/\\|?*'


class AudioError(RuntimeError):
    """音频无法读取或解码。"""


@dataclass
class AudioInfo:
    path: Path
    duration_sec: float
    sample_rate: int
    channels: int

    @property
    def duration_text(self) -> str:
        return format_duration(self.duration_sec)


def format_duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _candidate_names(name: str) -> list[str]:
    exe = name + ".exe" if sys.platform == "win32" else name
    return [exe, name]


def find_ffmpeg() -> str | None:
    env = os.environ.get("VOICE2JSON_FFMPEG", "").strip()
    if env and Path(env).is_file():
        return env
    roots = [app_home() / "bin", resource_dir()]
    if is_frozen():
        roots.append(Path(sys.executable).resolve().parent)
        roots.append(Path(sys.executable).resolve().parent / "ffmpeg")
    for root in roots:
        for name in _candidate_names("ffmpeg"):
            candidate = root / name
            if candidate.is_file():
                return str(candidate)
    return shutil.which("ffmpeg")


def find_ffprobe() -> str | None:
    env = os.environ.get("VOICE2JSON_FFPROBE", "").strip()
    if env and Path(env).is_file():
        return env
    roots = [app_home() / "bin", resource_dir()]
    if is_frozen():
        roots.append(Path(sys.executable).resolve().parent)
        roots.append(Path(sys.executable).resolve().parent / "ffmpeg")
    for root in roots:
        for name in _candidate_names("ffprobe"):
            candidate = root / name
            if candidate.is_file():
                return str(candidate)
    return shutil.which("ffprobe")


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in AUDIO_EXTENSIONS


def is_video(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def _run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
    )


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def probe_duration(path: str | Path) -> float | None:
    """优先 ffprobe；没有 ffprobe 时解析 ffmpeg 的 Duration 输出。"""
    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            proc = _run([
                ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ], timeout=30)
            if proc.returncode == 0:
                text = proc.stdout.decode("utf-8", "ignore").strip()
                if text:
                    return float(text)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    try:
        proc = _run([ffmpeg, "-hide_banner", "-i", str(path)], timeout=30)
        match = _DURATION_RE.search(proc.stderr.decode("utf-8", "ignore"))
        if match:
            h, m, s = match.groups()
            return int(h) * 3600 + int(m) * 60 + float(s)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def decode_to_wav(src: str | Path, dst: str | Path, timeout: float | None = 3600) -> None:
    """把任意音视频转成 16kHz 单声道 16bit WAV。"""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise AudioError(
            "未找到 ffmpeg。请把 ffmpeg.exe 放到程序目录，或加入 PATH，"
            "或设置环境变量 VOICE2JSON_FFMPEG。"
        )
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-i", str(src), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-c:a", "pcm_s16le", str(dst),
    ]
    try:
        proc = _run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise AudioError("音频转换超时（文件可能损坏或过长）") from exc
    if proc.returncode != 0 or not Path(dst).exists() or Path(dst).stat().st_size < 44:
        detail = proc.stderr.decode("utf-8", "ignore").strip().splitlines()[-3:]
        raise AudioError("音频解码失败：" + (" / ".join(detail) or "ffmpeg 返回错误"))


def read_audio(path: str | Path) -> tuple[np.ndarray, int]:
    """读取为 float32 单声道，返回 (samples, sample_rate)。"""
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:  # noqa: BLE001
        raise AudioError(f"无法读取音频：{exc}") from exc
    if data.size == 0:
        raise AudioError("音频为空")
    return data[:, 0].copy(), int(sr)


def resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate == dst_rate or samples.size == 0:
        return samples.astype(np.float32, copy=False)
    duration = samples.size / float(src_rate)
    out_len = max(1, int(round(duration * dst_rate)))
    src_idx = np.arange(samples.size, dtype=np.float64)
    dst_idx = np.linspace(0, samples.size - 1, out_len, dtype=np.float64)
    return np.interp(dst_idx, src_idx, samples).astype(np.float32)


def load_audio_16k(path: str | Path) -> tuple[np.ndarray, float]:
    """统一读成 16kHz 单声道，返回 (samples, duration_sec)。"""
    samples, sr = read_audio(path)
    if sr != SAMPLE_RATE:
        samples = resample_linear(samples, sr, SAMPLE_RATE)
    return samples, samples.size / float(SAMPLE_RATE)


def safe_stem(path: str | Path) -> str:
    """生成安全的输出文件名（去掉非法字符）。"""
    stem = Path(path).stem.strip() or "audio"
    for ch in _INVALID_FILENAME_CHARS:
        stem = stem.replace(ch, "_")
    return stem[:120]
