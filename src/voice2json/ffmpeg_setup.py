"""按需获取 FFmpeg：优先系统/本地，缺失时从多个 PyPI 镜像下载 imageio-ffmpeg 轮子并解出 exe。"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import urllib.parse
import zipfile
from pathlib import Path
from typing import Callable

from .download import DownloadCancelled, DownloadError, _open, download_from_mirrors, human_size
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
FALLBACK_URL = (
    "https://files.pythonhosted.org/packages/d9/07/"
    "73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/"
    "imageio_ffmpeg-0.5.1-py3-none-win_amd64.whl"
)

_LINK_RE = re.compile(r'href="([^"]+)"')
_VERSION_RE = re.compile(r"imageio_ffmpeg-(\d+(?:\.\d+)*)-")


def _fetch(url: str, timeout: float = 20.0) -> str:
    with _open(url, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _version_key(url: str) -> tuple[int, ...]:
    fname = url.rsplit("/", 1)[-1]
    m = _VERSION_RE.search(fname)
    if not m:
        return ()
    return tuple(int(x) for x in m.group(1).split("."))


def resolve_wheel_urls(log: LogFn | None = None) -> list[str]:
    """从各镜像的 simple 索引解析 win_amd64 轮子地址，按镜像顺序返回。"""
    urls: list[str] = []
    used_names: list[str] = []
    for title, index_url in MIRRORS:
        try:
            html = _fetch(index_url)
            candidates: list[str] = []
            for href in _LINK_RE.findall(html):
                clean = href.split("#", 1)[0]
                fname = clean.rsplit("/", 1)[-1].lower()
                if fname.startswith("imageio_ffmpeg-") and "win_amd64" in fname and fname.endswith(".whl"):
                    candidates.append(urllib.parse.urljoin(index_url, clean))
            if candidates:
                candidates.sort(key=_version_key, reverse=True)
                urls.append(candidates[0])
                used_names.append(title)
        except Exception as exc:
            if log:
                log(f"索引不可用：{title}（{exc}）")
    urls.append(FALLBACK_URL)
    deduped = list(dict.fromkeys(urls))
    if log and used_names:
        log("可用源：" + " → ".join(used_names))
    return deduped


def _extract_ffmpeg(wheel: Path, target: Path) -> None:
    with zipfile.ZipFile(wheel, "r") as zf:
        exes = [
            info
            for info in zf.infolist()
            if info.filename.lower().endswith(".exe")
            and "ffmpeg" in info.filename.lower()
            and info.file_size >= 10 * 1024 * 1024
        ]
        if not exes:
            raise DownloadError("FFmpeg 轮子中没有找到可执行文件")
        best = max(exes, key=lambda info: info.file_size)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        with zf.open(best, "r") as src, open(tmp, "wb") as dst:
            while True:
                buf = src.read(1024 * 1024)
                if not buf:
                    break
                dst.write(buf)
        os.replace(tmp, target)


def _verify(path: Path) -> bool:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        res = subprocess.run(
            [str(path), "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=25,
            creationflags=flags,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_ffmpeg(
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    log: LogFn | None = None,
) -> Path:
    """确保 ffmpeg.exe 可用；返回路径，失败抛 DownloadError/DownloadCancelled。"""
    from .audio import find_ffmpeg

    existing = find_ffmpeg()
    if existing and _verify(Path(existing)):
        return Path(existing)

    target = app_home() / "bin" / "ffmpeg.exe"
    if target.is_file() and _verify(target):
        return target

    if log:
        log("未找到 FFmpeg，开始从镜像下载解码器（约 37MB）…")
    urls = resolve_wheel_urls(log=log)
    if log:
        log(f"共 {len(urls)} 个下载源，按顺序尝试。")

    cache = app_home() / "cache" / "ffmpeg"
    cache.mkdir(parents=True, exist_ok=True)
    wheel = cache / "imageio_ffmpeg-win_amd64.whl"

    def _progress(done: int, total: int) -> None:
        if progress:
            progress(done, total, "FFmpeg 解码器")

    download_from_mirrors(
        urls,
        wheel,
        progress=_progress,
        cancel=cancel,
        threads=8,
        log=log,
    )
    try:
        _extract_ffmpeg(wheel, target)
    finally:
        wheel.unlink(missing_ok=True)

    if not _verify(target):
        target.unlink(missing_ok=True)
        raise DownloadError("下载的 FFmpeg 无法运行，请重试或手动放置 ffmpeg.exe。")
    if log:
        log(f"FFmpeg 已就绪：{target}（{human_size(target.stat().st_size)}）")
    return target
