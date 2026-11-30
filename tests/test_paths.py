from pathlib import Path

import voice2json.paths as paths


def test_is_writable_dir(tmp_path: Path):
    assert paths.is_writable_dir(tmp_path / "ok")
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert not paths.is_writable_dir(blocker)


def test_pick_output_dir_falls_back(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(paths, "app_home", lambda: tmp_path / "home")
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    picked = paths.pick_output_dir(blocker)
    assert picked != blocker
    assert paths.is_writable_dir(picked)
