"""按需获取 FFmpeg：优先系统/本地，缺失时从多个 PyPI 镜像下载 imageio-ffmpeg 轮子并解出 exe。

选择 imageio-ffmpeg 的原因：
- 轮子本身就是 zip，内含单文件 ffmpeg.exe，不需要 GitHub / 7z；
- PyPI 在国内有清华、阿里、中科大等完整镜像，海外有官方源；
- 37MB 轮子解出约 100MB 的 ffmpeg，首次使用下载一次即可。

下载顺序：清华 → 阿里 → 中科大 → PyPI 官方 → 官方固定 URL 兜底。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from .download import DownloadCancelled, DownloadError, human_size, download_from_mirrors
from .paths import app_home

ProgressFn = Callable[[int, int, str], None]
LogFn = Callable[[str], None]

PACKAGE = "imageio-ffmpeg"
MIRRORS: tuple[tuple[str, str], ...] = (
    ("清华 PyPI 镜像", "https://pypi.tuna.tsinghua.edu.cn/simple/imageio-ffmpeg/"),
    ("阿里云 PyPI 镜像", "https://mirrors.aliyun.com/pypi/simple/imageio-ffmpeg/"),
    ("中科大 PyPI 镜像", "https://mirrors.ustc.edu.cn/pypi/simple/imageio-ffmpeg/"),
    ("PyPI 官方", "https://pypi.org/simple/imageio-ffmpeg/"),
)

# 0.8.2 的官方固定地址（所有索引都不可达时兜底）；内含 ffmpeg 9.0.2
FALLBACK_URL = (
    "https://files.pythonhosted.org/packages/d9/07/"
    "73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/"
    "imageio_ffmpeg-0.8.2-py3-none-win_amd64.whl"
)

_LINK_RE = re.compile(r'href="([^"]+)"')
_VERSION_RE = re.compile(r"imageio_ffmpeg-(\d+(?:\.\d+)*)-")


def _fetch(url: str, timeout: float = 20.0) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": "Voice2JSON/1.1 (+local offline app)"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "ignore")


def _version_key(url: str) -> tuple[int, ...]:
    match = _VERSION_RE.search(url.rsplit("/", 1)[-1])
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def resolve_wheel_urls(log: LogFn | None = None) -> list[str]:
    """从各镜像的 simple 索引解析 win_amd64 轮子地址，按镜像顺序返回。"""
    candidates: list[str] = []
    for label, index_url in MIRRORS:
        try:
            html = _fetch(index_url)
        except Exception as exc:  # noqa: BLE001
            if log:
                log(f"索引不可用：{label}（{exc}）")
            continue
        wheels = []
        for href in _LINK_RE.findall(html):
            href = href.split("#", 1)[0]
            name = href.rsplit("/", 1)[-1]
            if not name.lower().endswith(".whl"):
                continue
            if "win_amd64" not in name or not name.startswith("imageio_ffmpeg-"):
                continue
            wheels.append(urllib.parse.urljoin(index_url, href))
        if not wheels:
            continue
        wheels.sort(key=_version_key, reverse=True)
        candidates.append(wheels[0])
        if log:
            log(f"可用源：{label} → {wheels[0].rsplit('/', 1)[-1]}")
    if FALLBACK_URL not in candidates:
        candidates.append(FALLBACK_URL)
    # 去重但不改变顺序
    return list(dict.fromkeys(candidates))


def _extract_ffmpeg(wheel: Path, target: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        exes = [info for info in archive.infolist()
                if info.filename.lower().endswith(".exe")
                and "ffmpeg" in info.filename.lower()
                and info.file_size > 10 * 1024 * 1024]
        if not exes:
            raise DownloadError("FFmpeg 轮子中没有找到可执行文件")
        exe = max(exes, key=lambda info: info.file_size)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        with archive.open(exe) as src, open(tmp, "wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
    os.replace(tmp, target)


def _verify(path: Path) -> bool:
    try:
        proc = subprocess.run(
            [str(path), "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_ffmpeg(progress: ProgressFn | None = None,
                  cancel: threading.Event | None = None,
                  log: LogFn | None = None) -> Path:
    """确保 ffmpeg.exe 可用；返回路径，失败抛 DownloadError/Cancelled。"""
    from .audio import find_ffmpeg

    existing = find_ffmpeg()
    if existing:
        return Path(existing)

    target = app_home() / "bin" / "ffmpeg.exe"
    if target.is_file() and _verify(target):
        return target

    if log:
        log("未找到 FFmpeg，开始从镜像下载解码器（约 37MB）…")
    urls = resolve_wheel_urls(log)
    if log:
        log(f"共 {len(urls)} 个下载源，按顺序尝试。")

    cache = app_home() / "cache" / "ffmpeg"
    cache.mkdir(parents=True, exist_ok=True)
    wheel_path = cache / "imageio_ffmpeg-win_amd64.whl"

    def _progress(done: int, total: int) -> None:
        if progress:
            progress(done, total, "FFmpeg 解码器")

    try:
        download_from_mirrors(
            urls, wheel_path, progress=_progress, cancel=cancel,
            threads=8, log=log,
        )
        _extract_ffmpeg(wheel_path, target)
    finally:
        wheel_path.unlink(missing_ok=True)

    if not _verify(target):
        target.unlink(missing_ok=True)
        raise DownloadError("下载的 FFmpeg 无法运行，请重试或手动放置 ffmpeg.exe。")
    if log:
        log(f"FFmpeg 已就绪：{target}（{human_size(target.stat().st_size)}）")
    return target
