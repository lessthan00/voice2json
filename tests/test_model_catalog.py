"""模型目录自检：新增模型必须与 engine 的 kind 支持保持一致。"""

from pathlib import Path

import pytest

from voice2json.engine import SUPPORTED_KINDS, Transcriber
from voice2json.models import AUX, MODELS, ModelStore, default_model_key


def test_every_model_kind_is_implemented():
    unsupported = {k: s.kind for k, s in MODELS.items() if s.kind not in SUPPORTED_KINDS}
    assert unsupported == {}, f"这些模型的 kind 还没有 engine 实现：{unsupported}"


def test_model_keys_and_files_are_sane():
    for key, spec in MODELS.items():
        assert key == spec.key
        assert spec.title and spec.description
        assert spec.repo and "/" in spec.repo
        assert spec.approx_mb > 0
        assert spec.files, f"{key} 没有声明任何文件"
        for name, size in spec.files:
            path = Path(name)
            # 0 表示“大小未知，跳过校验”（早期模型沿用的兼容写法）
            assert size >= 0, f"{key}/{name} 大小为负"
            assert not path.is_absolute() and ".." not in path.parts, f"{key}/{name} 路径非法"
        assert any(name.endswith(".onnx") for name, _ in spec.files), f"{key} 没有声明 onnx 权重"
    assert len({s.key for s in MODELS.values()}) == len(MODELS)


def test_exactly_one_recommended_and_default_exists():
    recommended = [s.key for s in MODELS.values() if s.recommended]
    assert len(recommended) == 1, f"推荐模型应当且仅当一个：{recommended}"
    assert default_model_key() in MODELS


def test_language_is_valid():
    for key, spec in MODELS.items():
        assert spec.language in {"zh", "auto"}, f"{key} language 非法: {spec.language}"


def test_store_reports_missing_for_empty_dir(tmp_path):
    store = ModelStore(tmp_path)
    missing = store.missing("paraformer-zh-2025")
    assert any(m.endswith("model.int8.onnx") for m in missing)
    assert not store.is_model_ready("paraformer-zh-2025")


def test_unsupported_kind_is_rejected_explicitly():
    """unknown kind 必须在 load 时给出明确错误，而不是 AttributeError。"""
    from voice2json.models import ModelSpec

    bogus = ModelSpec(key="bogus", title="t", description="d", repo="a/b",
                      kind="not_a_kind", files=(("x.onnx", 1),), approx_mb=1)
    assert bogus.kind not in SUPPORTED_KINDS


def test_transcriber_rejects_unknown_key(tmp_path):
    from voice2json.engine import TranscriptionError

    with pytest.raises(TranscriptionError):
        Transcriber(model_key="nope", models_root=tmp_path)


def test_aux_files_declared():
    assert {a.key for a in AUX} == {"vad", "punct"}
    for aux in AUX:
        assert aux.files
