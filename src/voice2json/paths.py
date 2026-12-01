"""应用目录与路径约定。

开发态：数据放在仓库根目录（<repo>/models、<repo>/outputs）——若设置了 VOICE2JSON_HOME 或 %LOCALAPPDATA%\\Voice2JSON 已存在模型则优先复用本机缓存，避免重复下载 540MB 模型。
打包态：数据放在 %LOCALAPPDATA%\\Voice2JSON，避免写入受保护目录。
可用环境变量 VOICE2JSON_HOME 覆盖。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

APP_DIR_NAME = "Voice2JSON"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_home() -> Path:
    """应用数据根目录（模型、输出、设置、日志）。"""
    env_home = os.environ.get("VOICE2JSON_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    local_candidate = (Path(local_app) / APP_DIR_NAME) if local_app else (Path.home() / f".{APP_DIR_NAME.lower()}")
    if is_frozen():
        return local_candidate
    # 开发态：若仓库下没有 models 但 %LOCALAPPDATA%\Voice2JSON 已存在，默认统一使用 %LOCALAPPDATA%\Voice2JSON 方便与打包版共享模型与配置
    repo = _repo_root()
    if (repo / "models").exists():
        return repo
    if local_candidate.exists():
        return local_candidate
    return repo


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
        _ensure_dir(path)
        probe = path / f".v2j_write_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def pick_output_dir(preferred: Path | None = None) -> Path:
    """优先使用指定目录；不可写时回退到应用数据目录或临时目录。"""
    candidates: list[Path] = []
    if preferred is not None:
        candidates.append(Path(preferred))
    candidates.append(app_home() / "outputs")
    candidates.append(Path(tempfile.gettempdir()) / APP_DIR_NAME / "outputs")
    for c in candidates:
        if is_writable_dir(c):
            return c
    raise OSError("找不到可写的输出目录")


def outputs_dir() -> Path:
    try:
        d = app_home() / "outputs"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        d = Path(tempfile.gettempdir()) / APP_DIR_NAME / "outputs"
        d.mkdir(parents=True, exist_ok=True)
        return d


def recordings_dir() -> Path:
    """实时转写录音默认保存目录。"""
    base = pick_output_dir(app_home() / "outputs" / "recordings")
    return base


def logs_dir() -> Path:
    d = app_home() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = app_home() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource_dir() -> Path:
    """只读资源目录：打包后为 _MEIPASS，开发态为仓库根目录。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return _repo_root()


def asset_path(name: str) -> Path:
    return resource_dir() / "assets" / name


def webui_assets_dir() -> Path:
    if is_frozen():
        cand = resource_dir() / "webui" / "assets"
        if cand.exists():
            return cand
    return Path(__file__).resolve().parent / "webui" / "assets"


def default_output_dir() -> Path:
    """默认输出目录放在应用数据目录，避免受“受控文件夹访问”等策略限制。"""
    return outputs_dir()
