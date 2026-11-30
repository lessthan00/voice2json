"""端到端测试：需要 models/ 已就绪，且 tests/fixtures/zh.wav 存在。

运行:
    .venv/Scripts/python.exe -m pytest -m integration
"""

from pathlib import Path

import pytest

from voice2json.document import build_document
from voice2json.engine import Transcriber
from voice2json.models import ModelStore, default_model_key
from voice2json.paths import models_dir

FIXTURE = Path(__file__).parent / "fixtures" / "zh.wav"


def _ready() -> bool:
    store = ModelStore(models_dir())
    return store.is_model_ready(default_model_key()) and FIXTURE.exists()


@pytest.mark.integration
@pytest.mark.skipif(not _ready(), reason="模型或测试音频未就绪")
def test_transcribe_chinese_fixture():
    transcriber = Transcriber(model_key=default_model_key())
    result = transcriber.transcribe(FIXTURE)
    assert result.duration_sec > 0
    assert result.segments
    assert result.text.strip()
    assert any("\u4e00" <= ch <= "\u9fff" for ch in result.text)
    doc = build_document(result, FIXTURE)
    assert doc["segments"][0]["id"] == 1
    assert doc["stats"]["character_count"] > 0
