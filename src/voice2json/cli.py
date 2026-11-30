"""命令行入口：voice2json transcribe / models / doctor。"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

from . import __app_name__, __version__
from .audio import (
    AUDIO_EXTENSIONS,
    format_duration,
    is_supported,
    probe_duration,
)
from .document import build_document, summary_line, to_srt, to_txt, write_json
from .download import DownloadCancelled, human_size, human_speed
from .engine import CancelledError, ModelMissingError, Transcriber, TranscriptionError
from .models import MODELS, ModelStore, default_model_key, format_model_line
from .paths import app_home, models_dir, pick_output_dir


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def _collect_inputs(items: list[str]) -> list[Path]:
    files: list[Path] = []
    for item in items:
        path = Path(item).expanduser()
        if path.is_dir():
            for child in sorted(path.rglob("*")):
                if child.is_file() and child.suffix.lower() in AUDIO_EXTENSIONS:
                    files.append(child)
        elif path.is_file():
            files.append(path)
        else:
            print(f"[跳过] 不存在: {item}", file=sys.stderr)
    return files


class _ProgressPrinter:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._start = time.monotonic()
        self._last = 0.0
        self._tty = sys.stderr.isatty()

    def __call__(self, pct: float, stage: str) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if now - self._last < 0.2 and pct < 100:
            return
        self._last = now
        line = f"  {pct:5.1f}%  {stage}"
        if self._tty:
            print("\r" + line + " " * 12, end="", file=sys.stderr, flush=True)
        else:
            print(line, file=sys.stderr, flush=True)
        if pct >= 100 and self._tty:
            print(file=sys.stderr)


def cmd_transcribe(args: argparse.Namespace) -> int:
    files = _collect_inputs(args.inputs)
    if not files:
        print("没有找到可转写的音频/视频文件。", file=sys.stderr)
        return 1

    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    formats = [f for f in dict.fromkeys(formats) if f in {"json", "txt", "srt"}]
    if "json" not in formats:
        formats.insert(0, "json")

    out_dir = Path(args.output_dir).expanduser() if args.output_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    transcriber = Transcriber(
        model_key=args.model,
        num_threads=args.threads,
        enable_punct=not args.no_punct,
        log=(print if args.verbose else (lambda _m: None)),
    )
    cancel = threading.Event()
    try:
        transcriber.load()
    except ModelMissingError as exc:
        print(f"缺少模型文件：{exc}\n请先运行: voice2json models download {args.model}", file=sys.stderr)
        return 2

    durations = {path: (probe_duration(path) or 0.0) for path in files}
    files.sort(key=lambda p: (durations[p] <= 0, durations[p]))
    if len(files) > 1:
        print("已按音频时长从短到长排序。", file=sys.stderr)

    failed = 0
    for index, path in enumerate(files, start=1):
        print(f"[{index}/{len(files)}] {path.name}  ({format_duration(probe_duration(path) or 0)})",
              file=sys.stderr)
        printer = _ProgressPrinter(enabled=not args.quiet)
        try:
            result = transcriber.transcribe(path, progress=printer, cancel=cancel)
        except CancelledError:
            print("已取消。", file=sys.stderr)
            return 130
        except (TranscriptionError, Exception) as exc:  # noqa: BLE001
            print(f"  失败：{exc}", file=sys.stderr)
            failed += 1
            continue

        doc = build_document(result, path)
        preferred = out_dir or path.parent
        target_dir = pick_output_dir(preferred)
        if target_dir.resolve() != preferred.resolve():
            print(f"  目录不可写，改存到：{target_dir}", file=sys.stderr)
        stem = path.stem
        written = []
        if "json" in formats:
            written.append(write_json(doc, target_dir / f"{stem}.json"))
        if "txt" in formats:
            txt_path = target_dir / f"{stem}.txt"
            txt_path.write_text(to_txt(result.segments), encoding="utf-8")
            written.append(txt_path)
        if "srt" in formats:
            srt_path = target_dir / f"{stem}.srt"
            srt_path.write_text(to_srt(result.segments), encoding="utf-8")
            written.append(srt_path)

        print(f"  完成：{summary_line(doc)}", file=sys.stderr)
        if not args.quiet:
            print(result.text)
        for p in written:
            print(p)

    return 0 if failed == 0 else 1


def cmd_models(args: argparse.Namespace) -> int:
    store = ModelStore()
    if args.action == "list":
        print(f"模型目录: {store.root}\n")
        for row in store.status():
            print("  " + format_model_line(row))
        print("\n标点模型 / VAD: " +
              ("就绪" if (store.root / "punct" / "model.onnx").exists() and
               (store.root / "silero_vad.onnx").exists() else "未就绪"))
        return 0

    model_key = args.model or default_model_key()
    last = [0.0, time.monotonic()]

    def progress(done: int, total: int, name: str) -> None:
        now = time.monotonic()
        if now - last[1] < 0.5 and done < total:
            return
        speed = (done - last[0]) / max(now - last[1], 1e-6)
        last[0], last[1] = done, now
        pct = done / total * 100 if total else 0
        print(f"  {pct:5.1f}%  {human_size(done)}/{human_size(total)}  {human_speed(speed)}  {name}",
              file=sys.stderr)

    try:
        store.install(model_key, progress=progress, log=lambda m: print(m, file=sys.stderr))
    except DownloadCancelled:
        print("已取消下载。", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"下载失败：{exc}", file=sys.stderr)
        return 1
    print("模型已就绪。")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    from .audio import find_ffmpeg, find_ffprobe
    import sherpa_onnx

    print(f"{__app_name__} {__version__}")
    print(f"Python      : {sys.version.split()[0]}  ({sys.executable})")
    print(f"应用数据目录: {app_home()}")
    print(f"模型目录    : {models_dir()}")
    print(f"sherpa-onnx : {sherpa_onnx.__version__}")
    print(f"ffmpeg      : {find_ffmpeg() or '未找到'}")
    print(f"ffprobe     : {find_ffprobe() or '未找到'}")
    print(f"CPU 线程建议: {max(1, min(4, (os.cpu_count() or 4) // 2))} (逻辑核心 {os.cpu_count()})")
    print()
    store = ModelStore()
    for row in store.status():
        print("  " + format_model_line(row))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voice2json",
        description="本地离线语音转文字，输出 AI 友好的中文 JSON。",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    t = sub.add_parser("transcribe", aliases=["t"], help="转写音频/视频文件或目录")
    t.add_argument("inputs", nargs="+", help="文件或目录")
    t.add_argument("-o", "--output-dir", help="输出目录（默认与输入同目录）")
    t.add_argument("-m", "--model", default=default_model_key(), choices=sorted(MODELS),
                   help="识别模型")
    t.add_argument("-f", "--formats", default="json", help="输出格式，逗号分隔: json,txt,srt")
    t.add_argument("-j", "--threads", type=int, default=0, help="CPU 线程数")
    t.add_argument("--no-punct", action="store_true", help="关闭标点恢复")
    t.add_argument("--quiet", action="store_true", help="不打印转写正文和进度")
    t.add_argument("--verbose", action="store_true", help="打印引擎日志")
    t.set_defaults(func=cmd_transcribe)

    m = sub.add_parser("models", help="查看/下载模型")
    m.add_argument("action", choices=["list", "download"], nargs="?", default="list")
    m.add_argument("model", nargs="?", choices=sorted(MODELS))
    m.set_defaults(func=cmd_models)

    d = sub.add_parser("doctor", help="检查运行环境")
    d.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
