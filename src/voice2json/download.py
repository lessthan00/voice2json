"""HTTP 下载工具：多线程分块 + 镜像回退 + 直连/代理自适应重试 + 进度回调。"""

from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Sequence

ProgressFn = Callable[[int, int], None]

DEFAULT_THREADS = 8
MIN_PARALLEL_SIZE = 4 * 1024 * 1024
READ_BLOCK = 1024 * 1024

_DIRECT_DOMAINS = (
    "hf-mirror.com",
    "tuna.tsinghua.edu.cn",
    "mirrors.aliyun.com",
    "mirrors.ustc.edu.cn",
)
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class DownloadError(RuntimeError):
    """下载失败（网络、校验、服务器不支持等）。"""


class DownloadCancelled(RuntimeError):
    """用户取消下载。"""


def _open(url: str, headers: dict[str, str] | None = None, timeout: float = 30.0):
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Voice2JSON/2.0",
        "Accept": "*/*",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    is_domestic = any(d in url for d in _DIRECT_DOMAINS)
    if is_domestic:
        try:
            return _NO_PROXY_OPENER.open(req, timeout=timeout)
        except Exception:
            return urllib.request.urlopen(req, timeout=timeout)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except Exception:
        return _NO_PROXY_OPENER.open(req, timeout=timeout)


def probe_size(url: str, timeout: float = 20.0) -> tuple[int, bool]:
    """返回 (总字节数, 是否支持 Range)。失败时返回 (0, False)。"""
    try:
        with _open(url, headers={"Range": "bytes=0-0"}, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            cr = resp.headers.get("Content-Range", "")
            if status == 206 and "/" in cr:
                total = int(cr.rsplit("/", 1)[1].strip())
                return total, True
            cl = resp.headers.get("Content-Length", "")
            if cl.isdigit():
                return int(cl), False
    except Exception:
        pass
    return 0, False


class _Progress:
    """把多线程的增量合并成一个节流的进度回调。"""

    def __init__(self, callback: ProgressFn | None, total: int) -> None:
        self.callback = callback
        self.total = total
        self.done = 0
        self._last = 0.0
        self._lock = threading.Lock()

    def add(self, n: int) -> None:
        with self._lock:
            self.done += n
            now = time.monotonic()
            if self.callback and (now - self._last >= 0.15 or (self.total and self.done >= self.total)):
                self._last = now
                shown = min(self.done, self.total) if self.total else self.done
                self.callback(shown, self.total)

    def finish(self) -> None:
        if self.callback:
            self.callback(self.done, self.total or self.done)


def _stream_once(
    url: str,
    dest: Path,
    progress: _Progress,
    cancel: threading.Event | None,
) -> None:
    with _open(url, timeout=60) as resp, open(dest, "wb") as fp:
        cl = resp.headers.get("Content-Length", "")
        if cl.isdigit() and not progress.total:
            progress.total = int(cl)
        while True:
            if cancel and cancel.is_set():
                raise DownloadCancelled("已取消下载")
            chunk = resp.read(READ_BLOCK)
            if not chunk:
                break
            fp.write(chunk)
            progress.add(len(chunk))


def _parallel(
    url: str,
    dest: Path,
    size: int,
    progress: _Progress,
    cancel: threading.Event | None,
    threads: int,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as fp:
        fp.truncate(size)

    workers = max(1, min(threads, size // MIN_PARALLEL_SIZE + 1))
    part_size = (size + workers - 1) // workers
    ranges = [
        (i * part_size, min(size - 1, (i + 1) * part_size - 1))
        for i in range(workers)
        if i * part_size < size
    ]
    write_lock = threading.Lock()

    def worker(start: int, end: int) -> None:
        pos = start
        last_err: Exception | None = None
        for attempt in range(1, 5):
            if cancel and cancel.is_set():
                raise DownloadCancelled("已取消下载")
            try:
                with _open(url, headers={"Range": f"bytes={pos}-{end}"}, timeout=60) as resp:
                    if getattr(resp, "status", 200) != 206:
                        raise DownloadError("服务器不支持分块下载")
                    while pos <= end:
                        if cancel and cancel.is_set():
                            raise DownloadCancelled("已取消下载")
                        want = min(READ_BLOCK, end - pos + 1)
                        chunk = resp.read(want)
                        if not chunk:
                            break
                        with write_lock:
                            with open(dest, "r+b", buffering=0) as fp:
                                fp.seek(pos)
                                fp.write(chunk)
                        pos += len(chunk)
                        progress.add(len(chunk))
                if pos > end:
                    return
            except DownloadCancelled:
                raise
            except Exception as exc:
                last_err = exc
                time.sleep(0.6 * attempt)
        raise DownloadError(f"分块下载失败: {last_err}")

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="v2j-dl") as pool:
        futures = [pool.submit(worker, s, e) for s, e in ranges]
        for fut in futures:
            fut.result()


def download_file(
    url: str,
    dest: Path,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    threads: int = DEFAULT_THREADS,
    expected_size: int = 0,
) -> int:
    """下载 url 到 dest（先写 .part，完成后原子替换）。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    part.unlink(missing_ok=True)

    size, can_range = probe_size(url)
    total = size or expected_size
    prog = _Progress(progress, total)
    try:
        if can_range and size >= MIN_PARALLEL_SIZE and threads > 1:
            try:
                _parallel(url, part, size, prog, cancel, threads)
            except DownloadError as exc:
                if "不支持分块" in str(exc):
                    prog = _Progress(progress, total)
                    part.unlink(missing_ok=True)
                    _stream_once(url, part, prog, cancel)
                else:
                    raise
        else:
            _stream_once(url, part, prog, cancel)
    except DownloadCancelled:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        if isinstance(exc, DownloadError):
            raise
        raise DownloadError(f"下载失败: {exc}") from exc

    actual = part.stat().st_size
    if actual <= 0:
        part.unlink(missing_ok=True)
        raise DownloadError("下载得到空文件")
    if size and actual != size:
        part.unlink(missing_ok=True)
        raise DownloadError(f"文件不完整: {actual}/{size} 字节")

    os.replace(part, dest)
    prog.finish()
    return actual


def download_from_mirrors(
    urls: Sequence[str],
    dest: Path,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    threads: int = DEFAULT_THREADS,
    expected_size: int = 0,
    log: Callable[[str], None] | None = None,
) -> int:
    """依次尝试多个镜像，第一个成功即返回。"""
    errors: list[str] = []
    for url in urls:
        if cancel and cancel.is_set():
            raise DownloadCancelled("已取消下载")
        host = url.split("//", 1)[-1].split("/", 1)[0]
        if log:
            log(f"尝试下载源 {host} …")
        try:
            return download_file(
                url,
                dest,
                progress=progress,
                cancel=cancel,
                threads=threads,
                expected_size=expected_size,
            )
        except DownloadCancelled:
            raise
        except Exception as exc:
            errors.append(f"{host}: {exc}")
            if log:
                log(f"  失败，换下一个源（{exc}）")
    raise DownloadError("所有下载源都失败了：\n" + "\n".join(errors))


def human_size(n: float) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(val) < 1024.0:
            return f"{val:.1f}{unit}" if unit != "B" else f"{int(val)}B"
        val /= 1024.0
    return f"{val:.1f}TB"


def human_speed(bytes_per_sec: float) -> str:
    return f"{human_size(bytes_per_sec)}/s"
