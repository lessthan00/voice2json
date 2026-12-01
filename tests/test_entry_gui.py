"""打包入口的运行时准备：pythonnet 必须能在 onedir 的 _internal/ 下找到 python3XX.dll。"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ENTRY = Path(__file__).resolve().parents[1] / "packaging" / "entry_gui.py"


def _load_entry():
    spec = importlib.util.spec_from_file_location("v2j_entry_gui", ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_frozen_runtime_points_pythonnet_at_bundled_dll(tmp_path: Path, monkeypatch):
    dll = tmp_path / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    dll.write_bytes(b"")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    monkeypatch.delenv("PYTHONNET_PYDLL", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    _load_entry()._prepare_frozen_runtime()

    assert Path(os.environ["PYTHONNET_PYDLL"]) == dll
    assert str(tmp_path) in os.environ["PATH"].split(os.pathsep)


def test_runtime_prep_is_noop_outside_frozen(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    monkeypatch.delenv("PYTHONNET_PYDLL", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    _load_entry()._prepare_frozen_runtime()

    assert "PYTHONNET_PYDLL" not in os.environ
    assert str(tmp_path) not in os.environ["PATH"].split(os.pathsep)


def test_frozen_runtime_keeps_existing_pydll(tmp_path: Path, monkeypatch):
    dll = tmp_path / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    dll.write_bytes(b"")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    monkeypatch.setenv("PYTHONNET_PYDLL", "C:/custom/python312.dll")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    _load_entry()._prepare_frozen_runtime()

    assert os.environ["PYTHONNET_PYDLL"] == "C:/custom/python312.dll"
