from pathlib import Path

from voice2json.document import build_document, to_srt, to_txt
from voice2json.engine import Segment, TranscriptionResult


def make_result() -> TranscriptionResult:
    return TranscriptionResult(
        segments=[
            Segment(0.0, 2.345, "大家好，这是测试。"),
            Segment(3.1, 6.0, "第二段话。"),
        ],
        duration_sec=6.0,
        elapsed_sec=1.5,
        model_key="paraformer-zh",
        model_title="Paraformer 中文大模型",
    )


def test_build_document_schema():
    doc = build_document(make_result(), Path("demo.m4a"))
    assert doc["schema"] == "voice2json.transcript"
    assert doc["schema_version"] == "1.0"
    assert doc["language"] == "zh"
    assert doc["text"] == "大家好，这是测试。\n第二段话。"
    assert len(doc["segments"]) == 2
    assert doc["segments"][0] == {
        "id": 1, "start": 0.0, "end": 2.35, "text": "大家好，这是测试。",
    }
    assert doc["stats"]["segment_count"] == 2
    assert doc["stats"]["character_count"] == 14
    assert doc["source"]["file_name"] == "demo.m4a"
    assert doc["generator"]["model"] == "paraformer-zh"
    assert doc["generator"]["pipeline"]["diarization"] is False


def test_document_without_metadata():
    doc = build_document(make_result(), Path("x.wav"), include_metadata=False)
    assert "source" not in doc
    assert "generator" not in doc
    assert "segments" in doc


def test_srt_format():
    srt = to_srt(make_result().segments)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,345\n")
    assert "2\n00:00:03,100 --> 00:00:06,000" in srt


def test_txt_format():
    txt = to_txt(make_result().segments)
    assert txt.splitlines()[0] == "[00:00:00] 大家好，这是测试。"
