"""音频探测、解码、重采样与 WAV 保存（FFmpeg 优先，WAV 可走 soundfile 直接读写）。"""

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
AUDIO_EXTENSIONS = frozenset(
    {
        ".wav",
        ".mp3",
        ".m4a",
        ".flac",
        ".aac",
        ".ogg",
        ".opus",
        ".wma",
        ".amr",
        ".mp4",
        ".mkv",
        ".mov",
        ".avi",
        ".webm",
        ".flv",
        ".ts",
        ".m4v",
        ".3gp",
    }
)
VIDEO_EXTENSIONS = frozenset(
    {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v", ".3gp"}
)
_INVALID_FILENAME_CHARS = '<>:"/\\|?*'
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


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
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _candidate_names(name: str) -> list[str]:
    if sys.platform == "win32":
        return [f"{name}.exe", name]
    return [name]


def _search_tool(env_var: str, base_name: str) -> str | None:
    env_val = os.environ.get(env_var, "").strip()
    if env_val and Path(env_val).is_file():
        return str(Path(env_val))

    dirs = [app_home() / "bin", resource_dir() / "bin", resource_dir()]
    if is_frozen():
        dirs.append(Path(sys.executable).resolve().parent)
        dirs.append(Path(sys.executable).resolve().parent / "bin")

    for d in dirs:
        for cand in _candidate_names(base_name):
            p = d / cand
            if p.is_file():
                return str(p)

    found = shutil.which(base_name)
    return found


def find_ffmpeg() -> str | None:
    return _search_tool("VOICE2JSON_FFMPEG", "ffmpeg")


def find_ffprobe() -> str | None:
    return _search_tool("VOICE2JSON_FFPROBE", "ffprobe")


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in AUDIO_EXTENSIONS


def is_video(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def _run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        creationflags=flags,
    )


def probe_duration(path: str | Path) -> float | None:
    """优先 soundfile（若是标准音频），其次 ffprobe / ffmpeg。"""
    p = Path(path)
    if p.suffix.lower() in {".wav", ".flac", ".ogg"}:
        try:
            info = sf.info(str(p))
            if info.duration > 0:
                return float(info.duration)
        except Exception:
            pass

    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            res = _run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(p),
                ],
                timeout=30,
            )
            if res.returncode == 0:
                val = float(res.stdout.decode("utf-8", errors="ignore").strip())
                if val >= 0:
                    return val
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        try:
            res = _run([ffmpeg, "-hide_banner", "-i", str(p)], timeout=30)
            text = res.stderr.decode("utf-8", errors="ignore")
            m = _DURATION_RE.search(text)
            if m:
                hh, mm, ss = m.groups()
                return int(hh) * 3600 + int(mm) * 60 + float(ss)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def decode_to_wav(src: str | Path, dst: str | Path, timeout: float | None = 3600) -> None:
    """把任意音视频转成 16kHz 单声道 16bit WAV。若输入本身已是可直读音频且无 ffmpeg 也可兜底转换。"""
    src_p = Path(src)
    dst_p = Path(dst)
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        # 若本身是 WAV/FLAC/OGG，soundfile 可直接读取转存，免装 FFmpeg
        if src_p.suffix.lower() in {".wav", ".flac", ".ogg"}:
            samples, _ = load_audio_16k(src_p)
            save_wav_16k(samples, dst_p)
            return
        raise AudioError(
            "未找到 ffmpeg。请点界面中的下载按钮自动安装解码器，或设置 VOICE2JSON_FFMPEG。"
        )

    try:
        res = _run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-y",
                "-i",
                str(src_p),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "-c:a",
                "pcm_s16le",
                str(dst_p),
            ],
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioError("音频转换超时（文件可能损坏或过长）") from exc

    if res.returncode != 0 or not dst_p.exists() or dst_p.stat().st_size <= 44:
        err_lines = res.stderr.decode("utf-8", errors="ignore").strip().splitlines()
        detail = " / ".join(err_lines[-3:]) if err_lines else "ffmpeg 返回错误"
        raise AudioError(f"音频解码失败：{detail}")


def read_audio(path: str | Path) -> tuple[np.ndarray, int]:
    """读取为 float32 单声道，返回 (samples, sample_rate)。"""
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:
        raise AudioError(f"无法读取音频：{exc}") from exc
    if data.size == 0:
        raise AudioError("音频为空")
    mono = data.mean(axis=1).astype(np.float32, copy=False) if data.shape[1] > 1 else data[:, 0].copy()
    return mono, int(sr)


def resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    """高速线性重采样为目标采样率 float32。"""
    if samples.size == 0:
        return np.zeros(0, dtype=np.float32)
    arr = samples.astype(np.float32, copy=False)
    if src_rate == dst_rate or src_rate <= 0:
        return arr
    out_len = max(1, int(round(arr.size * float(dst_rate) / float(src_rate))))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False, dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, num=out_len, endpoint=False, dtype=np.float64)
    return np.interp(x_new, x_old, arr).astype(np.float32)


def load_audio_16k(path: str | Path) -> tuple[np.ndarray, float]:
    """统一读成 16kHz 单声道，返回 (samples, duration_sec)。"""
    samples, sr = read_audio(path)
    if sr != SAMPLE_RATE:
        samples = resample_linear(samples, sr, SAMPLE_RATE)
    duration = float(samples.size) / float(SAMPLE_RATE)
    return samples, duration


def save_wav_16k(samples: np.ndarray, dst: str | Path) -> Path:
    """保存 16kHz 单声道 PCM_16 WAV 文件。"""
    out = Path(dst)
    out.parent.mkdir(parents=True, exist_ok=True)
    arr = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    sf.write(str(out), arr, SAMPLE_RATE, subtype="PCM_16")
    return out


def safe_stem(path: str | Path) -> str:
    """生成安全的输出文件名（去掉非法字符）。"""
    stem = Path(path).stem.strip() or "audio"
    for ch in _INVALID_FILENAME_CHARS:
        stem = stem.replace(ch, "_")
    return stem[:120]
