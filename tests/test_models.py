from pathlib import Path

from voice2json.models import MODELS, ModelStore, default_model_key


def test_catalog():
    assert default_model_key() in MODELS
    spec = MODELS[default_model_key()]
    assert spec.repo
    assert any(name.endswith(".onnx") for name, _ in spec.files)
    assert any(name == "tokens.txt" for name, _ in spec.files)


def test_empty_store_reports_missing(tmp_path: Path):
    store = ModelStore(tmp_path)
    assert not store.is_model_ready(default_model_key())
    missing = store.missing(default_model_key())
    assert missing
    assert any("model.int8.onnx" in item for item in missing)


def test_store_status_rows(tmp_path: Path):
    rows = ModelStore(tmp_path).status()
    assert {row["key"] for row in rows} == set(MODELS)
    assert all(row["ready"] is False for row in rows)
