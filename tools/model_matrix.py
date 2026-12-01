"""逐个模型自检：下载 → 加载 → 转写样本 → 输出耗时与文本。

用法:
    python tools/model_matrix.py                    # 全部模型
    python tools/model_matrix.py paraformer-zh-small funasr-nano
    python tools/model_matrix.py --no-download      # 只测已就绪的模型
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice2json.engine import Transcriber  # noqa: E402
from voice2json.models import MODELS, ModelStore  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "zh.wav"


def _install(store: ModelStore, key: str) -> float:
    t0 = time.monotonic()
    store.install(key, log=lambda msg: print(f"    {msg}", flush=True))
    return time.monotonic() - t0


def run(key: str, download: bool, threads: int) -> dict:
    spec = MODELS[key]
    store = ModelStore(ROOT / "models")
    row: dict = {"key": key, "kind": spec.kind, "approx_mb": spec.approx_mb}

    if not store.is_model_ready(key):
        if not download:
            row.update(status="skipped", reason="模型未就绪")
            return row
        print(f"  下载 {key} …", flush=True)
        row["download_sec"] = round(_install(store, key), 1)

    exists_mb = sum(p.stat().st_size for p in store.model_dir(key).rglob("*") if p.is_file()) / 1e6
    row["disk_mb"] = round(exists_mb, 1)

    t0 = time.monotonic()
    tr = Transcriber(model_key=key, num_threads=threads, enable_punct=True)
    tr.load()
    row["load_sec"] = round(time.monotonic() - t0, 2)

    t1 = time.monotonic()
    try:
        result = tr.transcribe(FIXTURE)
    except Exception as exc:  # noqa: BLE001 - 测试脚本要记录失败而不是中断
        row.update(status="error", error=f"{type(exc).__name__}: {exc}")
        return row
    row["transcribe_sec"] = round(time.monotonic() - t1, 2)
    row["audio_sec"] = result.duration_sec
    row["rtf"] = round(row["transcribe_sec"] / max(result.duration_sec, 0.01), 3)
    row["segments"] = len(result.segments)
    row["text"] = result.text
    row["language"] = result.language
    row["status"] = "ok" if result.text.strip() else "empty"
    return row


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="*", default=[])
    parser.add_argument("--no-download", action="store_true")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out", default="", help="把结果追加写入 JSON 文件（JSON Lines）")
    args = parser.parse_args()

    keys = args.models or list(MODELS)
    unknown = [k for k in keys if k not in MODELS]
    if unknown:
        print(f"未知模型: {', '.join(unknown)}；可选: {', '.join(MODELS)}", file=sys.stderr)
        return 2

    rows: list[dict] = []
    out = Path(args.out) if args.out else None
    for key in keys:
        print(f"\n== {key}", flush=True)
        row = run(key, download=not args.no_download, threads=args.threads)
        rows.append(row)
        print(f"   {row.get('status')} " + json.dumps(
            {k: v for k, v in row.items() if k not in {"text", "key", "kind"}}, ensure_ascii=False))
        if row.get("text"):
            print(f"   文本: {row['text']}")
        if out:
            with out.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print("\n== 汇总")
    header = f"{'模型':<22}{'状态':<8}{'磁盘':>8}{'加载s':>8}{'转写s':>8}{'RTF':>7}  文本"
    print(header)
    for row in rows:
        print(
            f"{row['key']:<22}{row.get('status', '-'):<8}"
            f"{row.get('disk_mb', 0):>8.1f}{row.get('load_sec', 0):>8.2f}"
            f"{row.get('transcribe_sec', 0):>8.2f}{row.get('rtf', 0):>7.3f}  "
            f"{(row.get('text') or row.get('error') or '')[:40]}"
        )
    return 0 if all(r.get("status") == "ok" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
