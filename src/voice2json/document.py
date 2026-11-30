"""把转写结果整理成 AI 友好的 JSON 文档，以及 SRT/TXT 导出。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import sherpa_onnx

from . import __version__
from .engine import Segment, TranscriptionResult

SCHEMA_ID = "voice2json.transcript"
SCHEMA_VERSION = "1.0"


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _iso_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    except OSError:
        return None


def build_document(result: TranscriptionResult, source_path: str | Path,
                   include_metadata: bool = True) -> dict[str, Any]:
    """生成稳定的 JSON 结构。

    顶层键保持稳定，便于程序/AI 反复消费：
    schema / schema_version / created_at / language / text / segments /
    source / generator / stats。
    """
    path = Path(source_path)
    segments = [
        {
            "id": i + 1,
            "start": round(seg.start, 2),
            "end": round(seg.end, 2),
            "text": seg.text,
        }
        for i, seg in enumerate(result.segments)
    ]
    doc: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "schema_version": SCHEMA_VERSION,
        "created_at": _iso_now(),
        "language": result.language,
        "text": result.text,
        "segments": segments,
    }
    if include_metadata:
        doc["source"] = {
            "file_name": path.name,
            "path": str(path.resolve()) if path.exists() else str(path),
            "size_bytes": path.stat().st_size if path.exists() else None,
            "modified_at": _iso_mtime(path),
            "duration_sec": round(result.duration_sec, 2),
        }
        doc["generator"] = {
            "name": "Voice2JSON",
            "version": __version__,
            "engine": f"sherpa-onnx {sherpa_onnx.__version__}",
            "model": result.model_key,
            "model_title": result.model_title,
            "pipeline": {
                "vad": "silero_vad",
                "asr": result.model_key,
                "punctuation": True,
                "diarization": False,
            },
        }
        stats = {
            "segment_count": len(segments),
            "character_count": result.character_count,
            "duration_sec": round(result.duration_sec, 2),
            "processing_sec": round(result.elapsed_sec, 2),
            "realtime_factor": (
                round(result.elapsed_sec / result.duration_sec, 3)
                if result.duration_sec > 0 else None
            ),
        }
        doc["stats"] = stats
        if result.warnings:
            doc["warnings"] = list(result.warnings)
    return doc


def write_json(doc: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(segments: Iterable[Segment]) -> str:
    blocks = []
    for i, seg in enumerate(segments, start=1):
        blocks.append(f"{i}\n{_srt_time(seg.start)} --> {_srt_time(seg.end)}\n{seg.text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def to_txt(segments: Iterable[Segment], timestamps: bool = True) -> str:
    lines = []
    for seg in segments:
        if timestamps:
            lines.append(f"[{_srt_time(seg.start)[:8]}] {seg.text}")
        else:
            lines.append(seg.text)
    return "\n".join(lines) + ("\n" if lines else "")


def summary_line(doc: dict[str, Any]) -> str:
    stats = doc.get("stats", {})
    return (
        f'{stats.get("segment_count", 0)} 段 / '
        f'{stats.get("character_count", 0)} 字 / '
        f'音频 {stats.get("duration_sec", 0):.1f}s / '
        f'耗时 {stats.get("processing_sec", 0):.1f}s'
    )
