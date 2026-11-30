"""下载精简版 FFmpeg（仅 ffmpeg.exe）到 vendor/，供打包使用。

默认走 gh-proxy 的 GitHub Release 资源（国内可直连），失败回退 gyan.dev。
"""

from __future__ import annotations

import os
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice2json.download import human_size, human_speed  # noqa: E402

VERSION = "9.1"
ASSET = f"ffmpeg-{VERSION}-essentials_build.zip"
GH = f"https://github.com/GyanD/codexffmpeg/releases/download/{VERSION}/{ASSET}"
URLS = [
    os.environ.get("VOICE2JSON_FFMPEG_URL", "").strip(),
    "https://gh-proxy.com/" + GH,
    f"https://www.gyan.dev/ffmpeg/builds/packages/{ASSET}",
    GH,
]
URLS = [u for u in URLS if u]


def main() -> int:
    from voice2json.download import download_from_mirrors

    vendor = ROOT / "vendor"
    vendor.mkdir(exist_ok=True)
    zip_path = vendor / ASSET
    exe_path = vendor / "ffmpeg.exe"
    if exe_path.exists() and exe_path.stat().st_size > 10 * 1024 * 1024:
        print(f"已存在 {exe_path} ({human_size(exe_path.stat().st_size)})")
        return 0
    if not zip_path.exists() or zip_path.stat().st_size < 100 * 1024 * 1024:
        last = [0.0, time.monotonic()]

        def progress(done: int, total: int) -> None:
            now = time.monotonic()
            if now - last[1] < 0.5 and done < total:
                return
            speed = (done - last[0]) / max(now - last[1], 1e-6)
            last[0], last[1] = done, now
            pct = done / total * 100 if total else 0
            print(f"\r{pct:5.1f}%  {human_size(done)}/{human_size(total)}  {human_speed(speed)}   ",
                  end="", flush=True)

        try:
            download_from_mirrors(URLS, zip_path, progress=progress, threads=8)
        except Exception as exc:  # noqa: BLE001
            print(f"\n下载失败: {exc}")
            return 1
        print()

    with zipfile.ZipFile(zip_path) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith("/bin/ffmpeg.exe")]
        if not names:
            print("压缩包里没有 ffmpeg.exe")
            return 1
        with archive.open(names[0]) as src, open(exe_path, "wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
    print(f"已提取 {exe_path} ({human_size(exe_path.stat().st_size)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
