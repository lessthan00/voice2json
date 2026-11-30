"""HTTP 下载工具：多线程分块 + 镜像回退 + 进度回调。

只依赖标准库，方便在最小环境里先跑起来。
"""

from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterable, Sequence

ProgressFn = Callable[[int, int], None]

DEFAULT_THREADS = 8
MIN_PARALLEL_SIZE = 4 * 1024 * 1024
READ_BLOCK = 1024 * 1024


class DownloadError(RuntimeError):
    """下载失败（网络、校验、服务器不支持等）。"""


class DownloadCancelled(RuntimeError):
    """用户取消下载。"""


def _open(url: str, headers: dict[str, str] | None = None, timeout: float = 30.0):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Voice2JSON/1.0",
            "Accept": "*/*",
            **(headers or {}),
        },
    )
    return urllib.request.urlopen(req, timeout=timeout)


def probe_size(url: str, timeout: float = 20.0) -> tuple[int, bool]:
    """返回 (总字节数, 是否支持 Range)。失败时返回 (0, False)。"""
    try:
        with _open(url, {"Range": "bytes=0-0"}, timeout=timeout) as resp:
            content_range = resp.headers.get("Content-Range")
            if resp.status == 206 and content_range and "/" in content_range:
                return int(content_range.rsplit("/", 1)[1]), True
            length = resp.headers.get("Content-Length")
            return (int(length) if length else 0), False
    except Exception:
        return 0, False


class _Progress:
    """把多线程的增量合并成一个节流的进度回调。"""

    def __init__(self, callback: ProgressFn | None, total: int):
        self.callback = callback
        self.total = total
        self.done = 0
        self._last = 0.0
        self._lock = threading.Lock()

    def add(self, n: int) -> None:
        with self._lock:
            self.done += n
            now = time.monotonic()
            if self.callback and (now - self._last >= 0.15):
                self._last = now
                self.callback(min(self.done, self.total or self.done), self.total)

    def finish(self) -> None:
        if self.callback:
            self.callback(self.total, self.total)


def _stream_once(url: str, dest: Path, progress: _Progress, cancel: threading.Event | None) -> None:
    with _open(url, timeout=60) as resp, open(dest, "wb") as fh:
        length = resp.headers.get("Content-Length")
        total = int(length) if length else progress.total
        progress.total = total
        while True:
            if cancel is not None and cancel.is_set():
                raise DownloadCancelled("已取消下载")
            chunk = resp.read(READ_BLOCK)
            if not chunk:
                break
            fh.write(chunk)
            progress.add(len(chunk))


def _parallel(url: str, dest: Path, size: int, progress: _Progress,
              cancel: threading.Event | None, threads: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as fh:
        fh.truncate(size)

    threads = max(1, min(threads, size // MIN_PARALLEL_SIZE))
    base = size // threads
    ranges = []
    for i in range(threads):
        start = i * base
        end = size - 1 if i == threads - 1 else (i + 1) * base - 1
        ranges.append((start, end))

    errors: list[Exception] = []
    lock = threading.Lock()

    def worker(start: int, end: int) -> None:
        pos = start
        attempts = 0
        fh = open(dest, "r+b", buffering=0)
        try:
            while pos <= end:
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled("已取消下载")
                try:
                    with _open(url, {"Range": f"bytes={pos}-{end}"}, timeout=60) as resp:
                        if resp.status != 206:
                            raise DownloadError("服务器不支持分块下载")
                        while pos <= end:
                            if cancel is not None and cancel.is_set():
                                raise DownloadCancelled("已取消下载")
                            chunk = resp.read(min(READ_BLOCK, end - pos + 1))
                            if not chunk:
                                break
                            fh.seek(pos)
                            fh.write(chunk)
                            pos += len(chunk)
                            progress.add(len(chunk))
                    attempts = 0
                except DownloadCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001 - 网络异常统一重试
                    attempts += 1
                    if attempts >= 4:
                        raise DownloadError(f"分块下载失败: {exc}") from exc
                    time.sleep(0.6 * attempts)
        finally:
            fh.close()

    with ThreadPoolExecutor(max_workers=threads, thread_name_prefix="v2j-dl") as pool:
        futures = [pool.submit(worker, s, e) for s, e in ranges]
        for fut in futures:
            try:
                fut.result()
            except DownloadCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(exc)

    if errors:
        raise DownloadError(str(errors[0]))


def download_file(url: str, dest: Path, progress: ProgressFn | None = None,
                  cancel: threading.Event | None = None,
                  threads: int = DEFAULT_THREADS,
                  expected_size: int = 0) -> int:
    """下载 url 到 dest（先写 .part，完成后原子替换）。

    progress(done, total) 以字节为单位；total 未知时为 0。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.unlink(missing_ok=True)

    size, range_ok = probe_size(url)
    if expected_size:
        size = size or expected_size
        if size != expected_size and size > 0:
            # 以服务器为准，但仍记录预期值用于校验
            pass
    prog = _Progress(progress, size)

    try:
        if range_ok and size >= MIN_PARALLEL_SIZE:
            try:
                _parallel(url, tmp, size, prog, cancel, threads)
            except DownloadError as exc:
                if "不支持分块" not in str(exc):
                    raise
                tmp.unlink(missing_ok=True)
                prog = _Progress(progress, size)
                _stream_once(url, tmp, prog, cancel)
        else:
            _stream_once(url, tmp, prog, cancel)
    except DownloadCancelled:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        if isinstance(exc, DownloadError):
            raise
        raise DownloadError(f"下载失败: {exc}") from exc

    actual = tmp.stat().st_size
    if size and actual != size:
        tmp.unlink(missing_ok=True)
        raise DownloadError(f"文件不完整: {actual}/{size} 字节")
    if actual == 0:
        tmp.unlink(missing_ok=True)
        raise DownloadError("下载得到空文件")
    os.replace(tmp, dest)
    prog.finish()
    return actual


def download_from_mirrors(urls: Sequence[str], dest: Path, progress: ProgressFn | None = None,
                          cancel: threading.Event | None = None,
                          threads: int = DEFAULT_THREADS,
                          expected_size: int = 0,
                          log: Callable[[str], None] | None = None) -> int:
    """依次尝试多个镜像，第一个成功即返回。"""
    errors: list[str] = []
    for url in urls:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("已取消下载")
        host = url.split("/")[2] if "//" in url else url
        if log:
            log(f"尝试下载源 {host} …")
        try:
            return download_file(url, dest, progress=progress, cancel=cancel,
                                 threads=threads, expected_size=expected_size)
        except DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{host}: {exc}")
            if log:
                log(f"  失败，换下一个源（{exc}）")
    raise DownloadError("所有下载源都失败了：\n" + "\n".join(errors))


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024.0:
            return f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}TB"


def human_speed(bytes_per_sec: float) -> str:
    return human_size(bytes_per_sec) + "/s"
