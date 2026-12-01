"""命令行入口：voice2json transcribe / models / doctor。"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

import sherpa_onnx

from . import __app_name__, __version__
from .audio import AUDIO_EXTENSIONS, find_ffmpeg, find_ffprobe, format_duration, is_supported, probe_duration
from .document import build_document, summary_line, to_srt, to_txt, write_json
from .download import DownloadCancelled, human_size, human_speed
from .engine import CancelledError, ModelMissingError, Transcriber, TranscriptionError
from .models import MODELS, ModelStore, default_model_key, format_model_line
from .paths import app_home, models_dir, pick_output_dir


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _collect_inputs(items: list[str]) -> list[Path]:
    found: list[Path] = []
    for raw in items:
        p = Path(raw).expanduser()
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and is_supported(child):
                    found.append(child)
        elif p.is_file():
            found.append(p)
        else:
            print(f"[跳过] 不存在: {raw}", file=sys.stderr)
    return found


class _ProgressPrinter:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._start = time.monotonic()
        self._last = 0.0
        self._tty = bool(getattr(sys.stderr, "isatty", lambda: False)())

    def __call__(self, pct: float, stage: str) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if pct < 100 and now - self._last < 0.2:
            return
        self._last = now
        line = f"  {pct:5.1f}%  {stage}"
        if self._tty:
            print("\r" + line + "            ", end="", file=sys.stderr, flush=True)
            if pct >= 100:
                print("", file=sys.stderr, flush=True)
        elif pct >= 100:
            print(line, file=sys.stderr)


def cmd_transcribe(args: argparse.Namespace) -> int:
    files = _collect_inputs(args.inputs)
    if not files:
        print("没有找到可转写的音频/视频文件。", file=sys.stderr)
        return 1

    valid_fmts = {"json", "txt", "srt"}
    fmts = list(
        dict.fromkeys(
            f.strip().lower() for f in (args.formats or "json").split(",") if f.strip().lower() in valid_fmts
        )
    )
    if not fmts:
        fmts = ["json"]

    explicit_out: Path | None = None
    if args.output_dir:
        explicit_out = Path(args.output_dir).expanduser()

    transcriber = Transcriber(
        model_key=args.model,
        num_threads=args.threads,
        enable_punct=not args.no_punct,
        log=(lambda m: print(m, file=sys.stderr)) if args.verbose else None,
    )
    try:
        transcriber.load()
    except ModelMissingError as exc:
        print(
            f"缺少模型文件：{exc}\n请先运行: voice2json models download {args.model}",
            file=sys.stderr,
        )
        return 2

    if len(files) > 1:
        dur_map = {p: (probe_duration(p) or 0.0) for p in files}
        files.sort(key=lambda p: (0 if dur_map[p] > 0 else 1, dur_map[p]))
        if not args.quiet:
            print("已按音频时长从短到长排序。", file=sys.stderr)

    cancel = threading.Event()
    failures = 0
    for idx, src in enumerate(files, start=1):
        dur = probe_duration(src) or 0.0
        if not args.quiet:
            print(f"[{idx}/{len(files)}] {src.name}  ({format_duration(dur)})", file=sys.stderr)
        printer = _ProgressPrinter(enabled=not args.quiet)
        try:
            res = transcriber.transcribe(src, progress=printer, cancel=cancel)
        except CancelledError:
            print("已取消。", file=sys.stderr)
            return 130
        except (TranscriptionError, Exception) as exc:
            failures += 1
            print(f"  失败：{exc}", file=sys.stderr)
            continue

        doc = build_document(res, src)
        preferred = explicit_out if explicit_out is not None else src.parent
        out_dir = pick_output_dir(preferred)
        if out_dir.resolve() != preferred.resolve():
            print(f"  目录不可写，改存到：{out_dir}", file=sys.stderr)

        written: list[Path] = []
        if "json" in fmts:
            written.append(write_json(doc, out_dir / f"{src.stem}.json"))
        if "txt" in fmts:
            txt_path = out_dir / f"{src.stem}.txt"
            txt_path.write_text(to_txt(res.segments), encoding="utf-8")
            written.append(txt_path)
        if "srt" in fmts:
            srt_path = out_dir / f"{src.stem}.srt"
            srt_path.write_text(to_srt(res.segments), encoding="utf-8")
            written.append(srt_path)

        if not args.quiet:
            print(f"  完成：{summary_line(doc)} -> {written[0]}", file=sys.stderr)
            if res.text:
                print(res.text)

    return 1 if failures else 0


def cmd_models(args: argparse.Namespace) -> int:
    store = ModelStore()
    if args.action == "list":
        print(f"模型目录: {store.root}\n")
        for row in store.status():
            print("  " + format_model_line(row))
        punct_ok = (store.root / "punct" / "model.onnx").exists()
        vad_ok = (store.root / "silero_vad.onnx").exists()
        print(f"\n标点模型 / VAD: {'就绪' if (punct_ok and vad_ok) else '未就绪'}")
        return 0

    key = args.model or default_model_key()
    t0 = time.monotonic()
    last_print = 0.0

    def progress(done: int, total: int, name: str) -> None:
        nonlocal last_print
        now = time.monotonic()
        if now - last_print < 0.5 and (not total or done < total):
            return
        last_print = now
        elapsed = max(1e-6, now - t0)
        pct = (done / total * 100.0) if total else 0.0
        print(
            f"  {pct:5.1f}%  {human_size(done)}/{human_size(total)}  {human_speed(done / elapsed)}  {name}",
            file=sys.stderr,
        )

    try:
        store.install(key, progress=progress, log=lambda m: print(m, file=sys.stderr))
    except DownloadCancelled:
        print("已取消下载。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"下载失败：{exc}", file=sys.stderr)
        return 1

    print("模型已就绪。")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    print(f"{__app_name__} {__version__}")
    print(f"Python      : {sys.version.split()[0]}  ({sys.executable})")
    print(f"应用数据目录: {app_home()}")
    print(f"模型目录    : {models_dir()}")
    print(f"sherpa-onnx : {getattr(sherpa_onnx, '__version__', 'unknown')}")
    print(f"ffmpeg      : {find_ffmpeg() or '未找到'}")
    print(f"ffprobe     : {find_ffprobe() or '未找到'}")
    cpu = os.cpu_count() or 4
    rec = max(1, min(4, cpu // 2))
    print(f"CPU 线程建议: {rec} (逻辑核心 {cpu})")
    try:
        from .live_audio import list_audio_devices

        devs = list_audio_devices()
        print(f"麦克风设备  : {len(devs['inputs'])} 个")
        print(f"系统内录设备: {len(devs['loopbacks'])} 个")
    except Exception as exc:
        print(f"音频采集探测: {exc}")
    store = ModelStore()
    for row in store.status():
        print("  " + format_model_line(row))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voice2json",
        description="本地离线语音转文字（实时转写 / 全局语音输入 / 文件批量转写），输出 AI 友好的中文 JSON。",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_tr = sub.add_parser("transcribe", aliases=["t"], help="转写音频/视频文件或目录")
    p_tr.add_argument("inputs", nargs="+", help="文件或目录")
    p_tr.add_argument("-o", "--output-dir", help="输出目录（默认与输入同目录）")
    p_tr.add_argument(
        "-m",
        "--model",
        default=default_model_key(),
        choices=sorted(MODELS),
        help="识别模型",
    )
    p_tr.add_argument(
        "-f",
        "--formats",
        default="json",
        help="输出格式，逗号分隔: json,txt,srt",
    )
    p_tr.add_argument("-j", "--threads", type=int, default=0, help="CPU 线程数")
    p_tr.add_argument("--no-punct", action="store_true", help="关闭标点恢复")
    p_tr.add_argument("--quiet", action="store_true", help="不打印转写正文和进度")
    p_tr.add_argument("--verbose", action="store_true", help="打印引擎日志")
    p_tr.set_defaults(func=cmd_transcribe)

    p_mod = sub.add_parser("models", help="查看/下载模型")
    p_mod.add_argument("action", choices=["list", "download"], nargs="?", default="list")
    p_mod.add_argument("model", nargs="?", choices=sorted(MODELS))
    p_mod.set_defaults(func=cmd_models)

    p_doc = sub.add_parser("doctor", help="检查运行环境")
    p_doc.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
