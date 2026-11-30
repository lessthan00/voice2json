"""离线模型清单与下载/校验。

模型来源：sherpa-onnx 官方发布的 ONNX 模型（HuggingFace 仓库），
默认走 hf-mirror，失败再回退 huggingface.co；VAD 走 GitHub Release。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import __version__
from .download import (
    DownloadCancelled,
    DownloadError,
    download_from_mirrors,
    human_size,
)
from .paths import models_dir

# 中国大陆默认镜像；可用环境变量覆盖（例如企业内网镜像）
HF_ENDPOINT = os.environ.get("VOICE2JSON_HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
HF_FALLBACK = "https://huggingface.co"

GH_PROXY = os.environ.get("VOICE2JSON_GH_PROXY", "https://gh-proxy.com/").rstrip("/") + "/"

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int, str], None]  # done_bytes, total_bytes, 当前文件名


@dataclass(frozen=True)
class ModelSpec:
    key: str
    title: str
    description: str
    repo: str
    kind: str  # paraformer | sense_voice
    files: tuple[tuple[str, int], ...]  # (仓库内文件名, 字节数；0 表示未知)
    approx_mb: int
    recommended: bool = False

    def dest_dir(self, root: Path) -> Path:
        return Path(root) / self.key


@dataclass(frozen=True)
class AuxSpec:
    key: str
    title: str
    dest_subdir: str  # 相对 models 根目录
    files: tuple[tuple[str, int], ...]
    repo: str = ""            # HF 仓库（为空则用绝对 URL）
    urls: tuple[str, ...] = field(default_factory=tuple)


PARAFORMER = ModelSpec(
    key="paraformer-zh",
    title="Paraformer 中文大模型",
    description="阿里达摩院 Paraformer-large 中文模型，CER 低、标点自然，CPU 即可流畅运行。",
    repo="csukuangfj/sherpa-onnx-paraformer-zh-2023-09-14",
    kind="paraformer",
    files=(("model.int8.onnx", 243371218), ("tokens.txt", 75756)),
    approx_mb=243,
    recommended=True,
)

SENSE_VOICE = ModelSpec(
    key="sense-voice-small",
    title="SenseVoice 小模型（更快）",
    description="支持中英日韩粤，速度约为大模型的 2-3 倍，适合长录音；中文精度略低于 Paraformer。",
    repo="csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
    kind="sense_voice",
    files=(("model.int8.onnx", 0), ("tokens.txt", 0)),
    approx_mb=234,
)

MODELS: dict[str, ModelSpec] = {m.key: m for m in (PARAFORMER, SENSE_VOICE)}

PUNCT = AuxSpec(
    key="punct",
    title="中文标点恢复",
    dest_subdir="punct",
    repo="csukuangfj/sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12",
    files=(("model.onnx", 294372519), ("tokens.json", 4207480)),
)

VAD = AuxSpec(
    key="vad",
    title="语音活动检测 Silero VAD",
    dest_subdir="",
    files=(("silero_vad.onnx", 0),),
    urls=(
        GH_PROXY + "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
    ),
)

AUX: tuple[AuxSpec, ...] = (VAD, PUNCT)


def default_model_key() -> str:
    return PARAFORMER.key


def _file_urls(spec: ModelSpec, filename: str) -> list[str]:
    return [
        f"{HF_ENDPOINT}/{spec.repo}/resolve/main/{filename}",
        f"{HF_FALLBACK}/{spec.repo}/resolve/main/{filename}",
    ]


def _aux_urls(spec: AuxSpec, filename: str) -> list[str]:
    if spec.urls:
        return list(spec.urls)
    return [
        f"{HF_ENDPOINT}/{spec.repo}/resolve/main/{filename}",
        f"{HF_FALLBACK}/{spec.repo}/resolve/main/{filename}",
    ]


class ModelStore:
    """管理 models 目录下的模型文件。"""

    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root else models_dir()
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 查询 ----------
    def model_dir(self, key: str) -> Path:
        return MODELS[key].dest_dir(self.root)

    def model_path(self, key: str, filename: str) -> Path:
        return self.model_dir(key) / filename

    def is_model_ready(self, key: str) -> bool:
        spec = MODELS.get(key)
        if not spec:
            return False
        return all(self._file_ok(self.model_path(key, name), size)
                   for name, size in spec.files)

    def is_aux_ready(self, key: str) -> bool:
        for spec in AUX:
            if spec.key != key:
                continue
            base = self.root / spec.dest_subdir if spec.dest_subdir else self.root
            return all(self._file_ok(base / name, size) for name, size in spec.files)
        return False

    def missing(self, key: str, include_aux: bool = True) -> list[str]:
        """返回缺失/损坏的文件路径（相对 models 根目录）。"""
        missing: list[str] = []
        spec = MODELS.get(key)
        if not spec:
            raise KeyError(f"未知模型: {key}")
        for name, size in spec.files:
            if not self._file_ok(self.model_path(key, name), size):
                missing.append(f"{key}/{name}")
        if include_aux:
            for aux in AUX:
                base = self.root / aux.dest_subdir if aux.dest_subdir else self.root
                for name, size in aux.files:
                    if not self._file_ok(base / name, size):
                        missing.append(f"{aux.key}/{name}" if aux.key != "vad" else name)
        return missing

    def status(self) -> list[dict]:
        rows = []
        for spec in MODELS.values():
            rows.append({
                "key": spec.key,
                "title": spec.title,
                "ready": self.is_model_ready(spec.key),
                "approx_mb": spec.approx_mb,
                "path": str(self.model_dir(spec.key)),
            })
        return rows

    @staticmethod
    def _file_ok(path: Path, expected: int) -> bool:
        try:
            if not path.is_file():
                return False
            size = path.stat().st_size
            if expected:
                return size == expected
            return size > 0
        except OSError:
            return False

    # ---------- 下载 ----------
    def install(self, key: str, progress: ProgressFn | None = None,
                cancel: threading.Event | None = None,
                include_aux: bool = True,
                log: LogFn | None = None,
                threads: int = 8) -> None:
        """确保模型（以及 VAD/标点）就绪，缺什么下什么。"""
        spec = MODELS.get(key)
        if not spec:
            raise KeyError(f"未知模型: {key}")

        tasks: list[tuple[str, Path, list[str]]] = []
        weight_total = 0
        for name, size in spec.files:
            path = self.model_path(key, name)
            if not self._file_ok(path, size):
                tasks.append((name, path, _file_urls(spec, name)))
                weight_total += size or 1
        if include_aux:
            for aux in AUX:
                base = self.root / aux.dest_subdir if aux.dest_subdir else self.root
                for name, size in aux.files:
                    path = base / name
                    label = f"{aux.key}/{name}" if aux.dest_subdir else name
                    if not self._file_ok(path, size):
                        tasks.append((label, path, _aux_urls(aux, name)))
                        weight_total += size or 1

        if not tasks:
            if log:
                log("模型已就绪，无需下载。")
            return

        total_all = weight_total
        if log:
            log(f"需要下载 {len(tasks)} 个文件，约 {human_size(total_all)}。")

        done_all = 0
        for display_name, dest, urls in tasks:
            if cancel is not None and cancel.is_set():
                raise DownloadCancelled("已取消下载")
            if log:
                log(f"下载 {display_name} …")
            base_done = done_all

            def _progress(done: int, total: int, _name=display_name) -> None:
                if progress:
                    progress(base_done + done, total_all, _name)

            download_from_mirrors(
                urls, dest, progress=_progress, cancel=cancel,
                threads=threads, log=log,
            )
            done_all = base_done + (dest.stat().st_size if dest.exists() else 0)
            if progress:
                progress(done_all, total_all, display_name)

        self._write_manifest()
        if log:
            log("全部模型下载完成。")

    def _write_manifest(self) -> None:
        manifest = {
            "app_version": __version__,
            "models": {
                spec.key: {
                    "title": spec.title,
                    "repo": spec.repo,
                    "files": [
                        {
                            "name": name,
                            "size": (self.model_path(spec.key, name).stat().st_size
                                     if self.model_path(spec.key, name).exists() else 0),
                        }
                        for name, _ in spec.files
                    ],
                }
                for spec in MODELS.values()
            },
        }
        try:
            (self.root / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass


def format_model_line(row: dict) -> str:
    mark = "已就绪" if row["ready"] else "未下载"
    return f'{row["key"]:<18} {mark:<6} {row["approx_mb"]:>4}MB  {row["title"]}'
