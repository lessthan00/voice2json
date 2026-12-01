"""把转写结果整理成 AI 友好的 JSON 文档（含对话主体 speaker 标注），支持交互编辑同步及 SRT/TXT 导出。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import sherpa_onnx

from . import __version__
from .engine import Segment, TranscriptionResult, format_segment_line

SCHEMA_ID = "voice2json.transcript"
SCHEMA_VERSION = "1.0"


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _iso_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    except OSError:
        return None


def _summarize_speakers(segs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for s in segs:
        spk = str(s.get("speaker") or "").strip()
        if spk:
            counts[spk] = counts.get(spk, 0) + 1
    return [{"name": k, "segment_count": v} for k, v in counts.items()]


def build_document(
    result: TranscriptionResult,
    source_path: str | Path,
    include_metadata: bool = True,
) -> dict[str, Any]:
    """生成符合 schema/voice2json.schema.json 的稳定 JSON 结构。"""
    src = Path(source_path)
    segs: list[dict[str, Any]] = []
    for i, s in enumerate(result.segments, start=1):
        row: dict[str, Any] = {
            "id": i,
            "start": round(float(s.start), 2),
            "end": round(float(s.end), 2),
            "text": s.text,
        }
        if getattr(s, "speaker", ""):
            row["speaker"] = s.speaker
        if getattr(s, "speaker_cluster", ""):
            row["speaker_cluster"] = s.speaker_cluster
        segs.append(row)

    spk_summary = _summarize_speakers(segs)
    doc: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "schema_version": SCHEMA_VERSION,
        "created_at": _iso_now(),
        "language": result.language,
        "text": result.text,
        "segments": segs,
    }
    if spk_summary:
        doc["speakers"] = spk_summary
    if include_metadata:
        exists = src.exists()
        doc["source"] = {
            "file_name": src.name,
            "path": str(src.resolve()) if exists else str(src),
            "size_bytes": src.stat().st_size if exists else None,
            "modified_at": _iso_mtime(src) if exists else None,
            "duration_sec": round(float(result.duration_sec), 2),
        }
        doc["generator"] = {
            "name": "Voice2JSON",
            "version": __version__,
            "engine": f"sherpa-onnx {getattr(sherpa_onnx, '__version__', '2.0.1')}",
            "model": result.model_key,
            "model_title": result.model_title,
            "pipeline": {
                "vad": "silero_vad",
                "asr": result.model_key,
                "punctuation": True,
                "diarization": bool(spk_summary),
            },
        }
        rtf = (
            round(result.elapsed_sec / result.duration_sec, 3)
            if result.duration_sec > 0
            else None
        )
        doc["stats"] = {
            "segment_count": len(segs),
            "character_count": result.character_count,
            "duration_sec": round(float(result.duration_sec), 2),
            "processing_sec": round(float(result.elapsed_sec), 2),
            "realtime_factor": rtf,
        }
    if result.warnings:
        doc["warnings"] = list(result.warnings)
    return doc


def apply_edited_segments(
    doc: dict[str, Any],
    segments_data: list[dict[str, Any]],
) -> dict[str, Any]:
    """把用户在界面修改后的分段与说话人同步回标准 JSON 文档。"""
    cleaned: list[dict[str, Any]] = []
    for item in segments_data:
        txt = str(item.get("text") or "").strip()
        if not txt:
            continue
        start = max(0.0, round(float(item.get("start") or 0.0), 2))
        end = max(start, round(float(item.get("end") or start), 2))
        spk = str(item.get("speaker") or "").strip()
        cl = str(item.get("speaker_cluster") or "").strip()
        row: dict[str, Any] = {
            "id": len(cleaned) + 1,
            "start": start,
            "end": end,
            "text": txt,
        }
        if spk:
            row["speaker"] = spk
        if cl:
            row["speaker_cluster"] = cl
        cleaned.append(row)

    updated = dict(doc)
    updated["segments"] = cleaned
    updated["speakers"] = _summarize_speakers(cleaned)
    updated["text"] = "\n".join(format_segment_line(s.get("speaker", ""), s["text"]) for s in cleaned)
    stats = dict(updated.get("stats") or {})
    stats["segment_count"] = len(cleaned)
    stats["character_count"] = sum(len(s["text"]) for s in cleaned)
    updated["stats"] = stats
    return updated


def write_json(doc: dict[str, Any], path: str | Path) -> Path:
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(dst)
    return dst


def _srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _seg_fields(s: Segment | dict[str, Any]) -> tuple[float, float, str, str]:
    if isinstance(s, dict):
        return (
            float(s.get("start") or 0.0),
            float(s.get("end") or 0.0),
            str(s.get("speaker") or "").strip(),
            str(s.get("text") or ""),
        )
    return float(s.start), float(s.end), str(getattr(s, "speaker", "") or "").strip(), str(s.text)


def to_srt(segments: Iterable[Segment | dict[str, Any]]) -> str:
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start, end, spk, text = _seg_fields(seg)
        if not text.strip():
            continue
        line = format_segment_line(spk, text)
        blocks.append(f"{idx}\n{_srt_time(start)} --> {_srt_time(max(start + 0.1, end))}\n{line}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def to_txt(segments: Iterable[Segment | dict[str, Any]], timestamps: bool = True) -> str:
    lines: list[str] = []
    for seg in segments:
        start, _, spk, text = _seg_fields(seg)
        if not text.strip():
            continue
        line = format_segment_line(spk, text)
        if timestamps:
            lines.append(f"[{_srt_time(start)[:8]}] {line}")
        else:
            lines.append(line)
    return ("\n".join(lines) + "\n") if lines else ""


def summary_line(doc: dict[str, Any]) -> str:
    st = doc.get("stats") or {}
    return (
        f"{st.get('segment_count', 0)} 段 / "
        f"{st.get('character_count', 0)} 字 / "
        f"音频 {float(st.get('duration_sec') or 0.0):.1f}s / "
        f"耗时 {float(st.get('processing_sec') or 0.0):.1f}s"
    )
