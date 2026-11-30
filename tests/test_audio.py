import numpy as np

from voice2json.audio import format_duration, is_supported, is_video, resample_linear, safe_stem


def test_format_duration():
    assert format_duration(0) == "00:00"
    assert format_duration(59.6) == "01:00"
    assert format_duration(3661) == "01:01:01"


def test_extension_detection():
    assert is_supported("a.MP3")
    assert is_supported("a.m4a")
    assert is_supported("a.mp4")
    assert not is_supported("a.txt")
    assert is_video("a.mp4")
    assert not is_video("a.m4a")


def test_resample_length():
    samples = np.sin(np.linspace(0, 2 * np.pi, 44100)).astype(np.float32)
    out = resample_linear(samples, 44100, 16000)
    assert abs(len(out) - 16000) <= 2
    assert out.dtype == np.float32


def test_safe_stem():
    assert safe_stem("录 音:01?.m4a") == "录 音_01_"
