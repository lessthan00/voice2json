from __future__ import annotations

import json
from pathlib import Path

from voice2json import __version__
from voice2json.audio import SAMPLE_RATE, resample_linear
from voice2json.document import apply_edited_segments, to_srt, to_txt
from voice2json.live_audio import list_audio_devices
from voice2json.live_session import LiveTranscriptionSession
from voice2json.paths import pick_output_dir
from voice2json.queue_order import sort_entries
from voice2json.webui.api import WebAPI, parse_custom_terms
from voice2json.win32_input import GlobalHotkeyManager, parse_hotkey
import numpy as np
import pytest


def test_version_and_custom_terms():
    assert __version__ == "2.2.0"
    terms = parse_custom_terms("建工合同=建设工程施工合同\n# 注释\n要数式->要素式")
    assert terms == {"建工合同": "建设工程施工合同", "要数式": "要素式"}


def test_speaker_frequency_clustering_and_batch_rename():
    from voice2json.speaker import SpeakerTracker

    tracker = SpeakerTracker(max_speakers=4)
    t = np.linspace(0, 1.2, int(16000 * 1.2), endpoint=False, dtype=np.float32)
    # 模拟低沉男声基频 120Hz 谐波包络 vs 清亮女声基频 250Hz 谐波包络
    voice_low = (0.6 * np.sin(2 * np.pi * 120 * t) + 0.3 * np.sin(2 * np.pi * 240 * t) + 0.15 * np.sin(2 * np.pi * 480 * t)).astype(np.float32)
    voice_high = (0.5 * np.sin(2 * np.pi * 250 * t) + 0.35 * np.sin(2 * np.pi * 750 * t) + 0.25 * np.sin(2 * np.pi * 1750 * t)).astype(np.float32)

    c1, s1 = tracker.assign(voice_low, 0.0, 1.2)
    c2, s2 = tracker.assign(voice_high, 2.2, 3.4)
    c3, s3 = tracker.assign(voice_low, 4.5, 5.7)
    assert c1 == "A" and s1 == "A"
    assert c2 == "B" and s2 == "B"
    assert c3 == "A"  # 第 3 句回归低频男声，自动识别回主体 A

    # 将 A 全局替换为具体人名“张律师”，验证后续同声纹第 4 句自动填入“张律师”且排在优先列表首位
    tracker.set_cluster_alias("A", "张律师")
    c4, s4 = tracker.assign(voice_low, 6.8, 8.0)
    assert c4 == "A" and s4 == "张律师"
    st = tracker.get_speaker_state([{"speaker": "张律师", "speaker_cluster": "A"}, {"speaker": "B", "speaker_cluster": "B"}])
    assert st["priority_speakers"][0] == "张律师"


def test_hotkey_parser_and_win32_registration():
    mods, vk, norm = parse_hotkey("alt + q")
    assert norm == "Alt+Q"
    assert vk == ord("Q")

    mods2, vk2, norm2 = parse_hotkey("F8")
    assert norm2 == "F8"

    with pytest.raises(ValueError):
        parse_hotkey("A")  # 裸单字母禁止注册以防干扰打字

    mgr = GlobalHotkeyManager(on_trigger=lambda _h, _t: None)
    try:
        st = mgr.configure(True, "Ctrl+Alt+F9")
        assert st["hotkey"] == "Ctrl+Alt+F9"
        assert isinstance(st["registered"], bool)
    finally:
        mgr.stop()


def test_audio_devices_and_resampler():
    devs = list_audio_devices()
    assert "inputs" in devs and "loopbacks" in devs
    src = np.sin(np.linspace(0, 20, 48000, dtype=np.float32))
    out = resample_linear(src, 48000, SAMPLE_RATE)
    assert out.shape == (16000,)
    assert out.dtype == np.float32


def test_live_session_interactive_edits_and_export(tmp_path: Path):
    events: list[tuple[str, dict]] = []
    sess = LiveTranscriptionSession(emit=lambda t, p: events.append((t, p)))

    # 1. 插入段落并实时修改
    sess.insert_manual_segment(None, "第一句原始识别文本。")
    sess.insert_manual_segment(None, "第二句建工合同争议焦点。")
    snap1 = sess.snapshot()
    assert len(snap1["segments"]) == 2

    # 2. 原地编辑第一段
    seg1_id = snap1["segments"][0]["id"]
    sess.update_segment(seg1_id, "第一句人工实时校对后的文本。")
    assert sess.snapshot()["segments"][0]["edited"] is True

    # 3. 批量替换专业术语
    rep = sess.replace_text("建工合同", "建设工程施工合同")
    assert rep["replaced"] == 1
    assert "建设工程施工合同" in rep["text"]

    # 4. 光标处拆分段落与向上合并段落
    seg2_id = rep["segments"][1]["id"]
    after_split = sess.split_segment(seg2_id, 4)
    assert len(after_split["segments"]) == 3
    third_id = after_split["segments"][2]["id"]
    after_merge = sess.merge_segment_up(third_id)
    assert len(after_merge["segments"]) == 2

    # 5. 全文自由编辑同步
    sess.sync_from_fulltext("修改后的第一行。\n修改后的第二行。\n新增的第三行。")
    assert len(sess.snapshot()["segments"]) == 3

    # 6. 模拟写入录音缓存并导出 WAV + JSON + TXT + SRT
    sess._rec_int16_chunks.append(np.zeros(16000, dtype=np.int16))
    sess._total_samples = 16000
    exp = sess.export_session(
        preferred_dir=tmp_path,
        title="庭前会议纪要测试",
        formats=["json", "txt", "srt"],
        save_wav=True,
    )
    assert exp["status"] == "ok"
    json_file = Path(exp["json_path"])
    wav_file = Path(exp["wav_path"])
    assert json_file.is_file()
    assert wav_file.is_file()
    assert json_file.with_suffix(".txt").is_file()
    assert json_file.with_suffix(".srt").is_file()

    doc = json.loads(json_file.read_text(encoding="utf-8"))
    assert doc["schema"] == "voice2json.transcript"
    assert doc["stats"]["segment_count"] == 3
    assert "新增的第三行。" in doc["text"]


def test_webapi_bootstrap_and_doc_roundtrip(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOICE2JSON_HOME", str(tmp_path / "home"))
    api = WebAPI()
    try:
        boot = api.bootstrap()
        assert boot["version"] == "2.2.0"
        assert "audio_devices" in boot
        assert "live" in boot

        # 测试批量设置说话人与全局替换 A -> 王总
        api.live_insert_segment(None, "句子一")
        api.live_insert_segment(None, "句子二")
        snap_ids = [s["id"] for s in api.live_snapshot()["segments"]]
        res_batch = api.live_set_speaker(snap_ids, "A")
        assert all(s["speaker"] == "A" for s in res_batch["segments"])
        res_ren = api.live_rename_speaker_all("A", "王总")
        assert all(s["speaker"] == "王总" for s in res_ren["segments"])
        assert res_ren["speaker_state"]["priority_speakers"][0] == "王总"

        # 测试队列短音频优先排序
        items = [
            {"path": "long.mp3", "duration": 120.0},
            {"path": "unknown.mp3", "duration": 0.0},
            {"path": "short.wav", "duration": 5.2},
        ]
        sort_entries(items)
        assert [x["path"] for x in items] == ["short.wav", "long.mp3", "unknown.mp3"]

        # 测试文件结果精修回写
        sample_json = tmp_path / "sample.json"
        sample_json.write_text(
            json.dumps(
                {
                    "schema": "voice2json.transcript",
                    "schema_version": "1.0",
                    "created_at": "2026-11-30T22:00:00+08:00",
                    "language": "zh",
                    "text": "原句",
                    "segments": [{"id": 1, "start": 0.2, "end": 1.8, "text": "原句"}],
                    "stats": {"segment_count": 1, "character_count": 2, "duration_sec": 2.0, "processing_sec": 0.3},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        res = api.save_transcript_doc(str(sample_json), [{"id": 1, "start": 0.2, "end": 1.8, "text": "校对后句子。"}])
        assert res["status"] == "ok"
        reloaded = json.loads(sample_json.read_text(encoding="utf-8"))
        assert reloaded["text"] == "校对后句子。"
        assert reloaded["stats"]["character_count"] == 6
    finally:
        api.on_closing()
