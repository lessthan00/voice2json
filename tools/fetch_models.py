"""开发期模型下载脚本（不依赖第三方库，可直接用系统 Python 运行）。

用法:
    python tools/fetch_models.py [模型key] [--no-aux]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice2json.download import human_size, human_speed  # noqa: E402
from voice2json.models import MODELS, ModelStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("model", nargs="?", default="paraformer-zh", choices=sorted(MODELS))
    parser.add_argument("--no-aux", action="store_true", help="不下载 VAD/标点")
    parser.add_argument("--threads", type=int, default=8)
    args = parser.parse_args()

    store = ModelStore(ROOT / "models")
    last = [0.0, time.monotonic()]

    def progress(done: int, total: int, name: str) -> None:
        now = time.monotonic()
        if now - last[1] < 0.5 and done < total:
            return
        speed = (done - last[0]) / max(now - last[1], 1e-6)
        last[0], last[1] = done, now
        pct = (done / total * 100) if total else 0
        print(f"\r[{pct:5.1f}%] {human_size(done)}/{human_size(total)}  {human_speed(speed)}  {name}   ",
              end="", flush=True)

    def log(msg: str) -> None:
        print(f"\n{msg}", flush=True)

    t0 = time.monotonic()
    try:
        store.install(args.model, progress=progress, log=log, include_aux=not args.no_aux,
                      threads=args.threads)
    except Exception as exc:  # noqa: BLE001
        print(f"\n下载失败: {exc}\n")
        print("已下载的部分会保留 (.part)，重跑即可续传。")
        return 1
    print(f"\n完成，用时 {time.monotonic() - t0:.1f}s")
    for row in store.status():
        print(f'  {row["key"]:<18} {"OK" if row["ready"] else "MISSING"}  {row["path"]}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
