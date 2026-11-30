"""应用目录与路径约定。

开发态：数据放在仓库根目录（<repo>/models、<repo>/data）。
打包态：数据放在 %LOCALAPPDATA%\\Voice2JSON，避免写入 Program Files。
可用环境变量 VOICE2JSON_HOME 覆盖。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


APP_DIR_NAME = "Voice2JSON"


def _repo_root() -> Path:
    # src/voice2json/paths.py -> src/voice2json -> src -> <repo>
    return Path(__file__).resolve().parents[2]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_home() -> Path:
    """应用数据根目录（模型、输出、日志）。"""
    override = os.environ.get("VOICE2JSON_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / APP_DIR_NAME
    return _repo_root()


def _ensure_dir(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        if not path.is_dir():
            raise
    return path


def models_dir() -> Path:
    return _ensure_dir(app_home() / "models")


def is_writable_dir(path: Path) -> bool:
    try:
        try:
            path.mkdir(parents=True, exist_ok=True)
        except FileExistsError:
            if not path.is_dir():
                raise
        probe = path / f".v2j_write_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def pick_output_dir(preferred: Path | None) -> Path:
    """优先使用指定目录；不可写时回退到应用数据目录或临时目录。"""
    candidates: list[Path] = []
    if preferred is not None:
        candidates.append(Path(preferred))
    candidates.append(app_home() / "outputs")
    candidates.append(Path(tempfile.gettempdir()) / "Voice2JSON" / "outputs")
    for candidate in candidates:
        if is_writable_dir(candidate):
            return candidate
    raise OSError("找不到可写的输出目录")


def outputs_dir() -> Path:
    path = app_home() / "outputs"
    try:
        return _ensure_dir(path)
    except OSError:
        return _ensure_dir(Path(tempfile.gettempdir()) / "Voice2JSON" / "outputs")


def logs_dir() -> Path:
    return _ensure_dir(app_home() / "logs")


def cache_dir() -> Path:
    return _ensure_dir(app_home() / "cache")


def resource_dir() -> Path:
    """只读资源目录：打包后为 _MEIPASS，开发态为仓库根目录。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return _repo_root()


def asset_path(name: str) -> Path:
    return resource_dir() / "assets" / name


def webui_assets_dir() -> Path:
    if is_frozen():
        return resource_dir() / "webui" / "assets"
    return Path(__file__).resolve().parent / "webui" / "assets"


def default_output_dir() -> Path:
    """默认输出目录放在应用数据目录，避免受“受控文件夹访问”等策略限制。"""
    return outputs_dir()
