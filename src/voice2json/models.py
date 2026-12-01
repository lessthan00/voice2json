"""离线模型清单与下载/校验。

模型来源：sherpa-onnx 官方发布的 ONNX 模型（HuggingFace 仓库），
默认走 hf-mirror，失败再回退 huggingface.co；VAD 走 GitHub Release（含镜像回退）。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import __version__
from .download import DownloadCancelled, DownloadError, download_from_mirrors, human_size
from .paths import models_dir

HF_ENDPOINT = os.environ.get("VOICE2JSON_HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
HF_FALLBACK = "https://huggingface.co"
GH_PROXY = os.environ.get("VOICE2JSON_GH_PROXY", "https://gh-proxy.com/").rstrip("/") + "/"

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int, str], None]


@dataclass(frozen=True)
class ModelSpec:
    key: str
    title: str
    description: str
    repo: str
    kind: str
    files: tuple[tuple[str, int], ...]
    approx_mb: int
    recommended: bool = False

    def dest_dir(self, root: Path) -> Path:
        return Path(root) / self.key


@dataclass(frozen=True)
class AuxSpec:
    key: str
    title: str
    dest_subdir: str
    files: tuple[tuple[str, int], ...]
    repo: str = ""
    urls: tuple[str, ...] = field(default_factory=tuple)


PARAFORMER = ModelSpec(
    key="paraformer-zh",
    title="Paraformer 中文大模型",
    description="阿里达摩院 Paraformer-large 中文模型，精度高、标点自然，支持实时转写与文件转写。",
    repo="csukuangfj/sherpa-onnx-paraformer-zh-2023-09-14",
    kind="paraformer",
    files=(("model.int8.onnx", 243371218), ("tokens.txt", 75756)),
    approx_mb=243,
    recommended=True,
)

SENSE_VOICE = ModelSpec(
    key="sense-voice-small",
    title="SenseVoice 小模型（更快·中英粤）",
    description="支持中英日韩粤，速度约为大模型的 2-3 倍，实时延迟更低；中文专业术语略逊于 Paraformer。",
    repo="csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
    kind="sense_voice",
    files=(("model.int8.onnx", 0), ("tokens.txt", 0)),
    approx_mb=234,
)

MODELS: dict[str, ModelSpec] = {
    PARAFORMER.key: PARAFORMER,
    SENSE_VOICE.key: SENSE_VOICE,
}

PUNCT = AuxSpec(
    key="punct",
    title="中文标点恢复",
    dest_subdir="punct",
    repo="csukuangfj/sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12",
    files=(("model.onnx", 294372519), ("tokens.json", 4207480)),
)

_VAD_GH_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
VAD = AuxSpec(
    key="vad",
    title="语音活动检测 Silero VAD",
    dest_subdir="",
    files=(("silero_vad.onnx", 0),),
    urls=(
        f"{HF_ENDPOINT}/csukuangfj/silero-vad/resolve/main/silero_vad.onnx",
        _VAD_GH_URL,
        f"{GH_PROXY}{_VAD_GH_URL}",
    ),
)

AUX: tuple[AuxSpec, ...] = (VAD, PUNCT)


def default_model_key() -> str:
    return PARAFORMER.key


def _file_urls(spec: ModelSpec, filename: str) -> list[str]:
    urls = [f"{HF_ENDPOINT}/{spec.repo}/resolve/main/{filename}"]
    if HF_ENDPOINT != HF_FALLBACK:
        urls.append(f"{HF_FALLBACK}/{spec.repo}/resolve/main/{filename}")
    return urls


def _aux_urls(spec: AuxSpec, filename: str) -> list[str]:
    if spec.urls:
        return list(spec.urls)
    urls = [f"{HF_ENDPOINT}/{spec.repo}/resolve/main/{filename}"]
    if HF_ENDPOINT != HF_FALLBACK:
        urls.append(f"{HF_FALLBACK}/{spec.repo}/resolve/main/{filename}")
    return urls


class ModelStore:
    """管理 models 目录下的模型文件。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else models_dir()
        self.root.mkdir(parents=True, exist_ok=True)

    def model_dir(self, key: str) -> Path:
        return MODELS[key].dest_dir(self.root)

    def model_path(self, key: str, filename: str) -> Path:
        return self.model_dir(key) / filename

    @staticmethod
    def _file_ok(path: Path, expected: int) -> bool:
        try:
            if not path.is_file():
                return False
            st = path.stat().st_size
            if st <= 0:
                return False
            if expected > 0 and abs(st - expected) > max(4096, int(expected * 0.05)):
                return False
            return True
        except OSError:
            return False

    def is_model_ready(self, key: str) -> bool:
        spec = MODELS.get(key)
        if not spec:
            return False
        if not all(self._file_ok(self.model_path(key, fn), exp) for fn, exp in spec.files):
            return False
        # 实时和文件转写均依赖 VAD
        return self.is_aux_ready("vad")

    def is_aux_ready(self, key: str) -> bool:
        for aux in AUX:
            if aux.key == key:
                base = (self.root / aux.dest_subdir) if aux.dest_subdir else self.root
                return all(self._file_ok(base / fn, exp) for fn, exp in aux.files)
        return False

    def missing(self, key: str, include_aux: bool = True) -> list[str]:
        """返回缺失/损坏的文件路径（相对 models 根目录）。"""
        spec = MODELS.get(key)
        if not spec:
            raise KeyError(f"未知模型: {key}")
        miss: list[str] = []
        for fn, exp in spec.files:
            if not self._file_ok(self.model_path(key, fn), exp):
                miss.append(f"{key}/{fn}")
        for aux in AUX:
            if aux.key != "vad" and not include_aux:
                continue
            base = (self.root / aux.dest_subdir) if aux.dest_subdir else self.root
            for fn, exp in aux.files:
                if not self._file_ok(base / fn, exp):
                    miss.append(f"{aux.dest_subdir}/{fn}" if aux.dest_subdir else fn)
        return miss

    def status(self) -> list[dict]:
        rows: list[dict] = []
        for spec in MODELS.values():
            rows.append(
                {
                    "key": spec.key,
                    "title": spec.title,
                    "ready": self.is_model_ready(spec.key),
                    "approx_mb": spec.approx_mb,
                    "path": str(self.model_dir(spec.key)),
                }
            )
        return rows

    def install(
        self,
        key: str,
        progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
        include_aux: bool = True,
        log: LogFn | None = None,
        threads: int = 8,
    ) -> None:
        """确保模型（以及 VAD/标点）就绪，缺什么下什么。"""
        spec = MODELS.get(key)
        if not spec:
            raise KeyError(f"未知模型: {key}")

        tasks: list[tuple[str, Path, list[str], int]] = []
        for fn, exp in spec.files:
            dst = self.model_path(key, fn)
            if not self._file_ok(dst, exp):
                tasks.append((f"{spec.key}/{fn}", dst, _file_urls(spec, fn), exp))

        for aux in AUX:
            if aux.key != "vad" and not include_aux:
                continue
            base = (self.root / aux.dest_subdir) if aux.dest_subdir else self.root
            for fn, exp in aux.files:
                dst = base / fn
                if not self._file_ok(dst, exp):
                    label = f"{aux.dest_subdir}/{fn}" if aux.dest_subdir else fn
                    tasks.append((label, dst, _aux_urls(aux, fn), exp))

        if not tasks:
            if log:
                log("模型已就绪，无需下载。")
            return

        approx_bytes = sum(t[3] or (200 * 1024 * 1024 if "onnx" in t[0] else 1024 * 1024) for t in tasks)
        if log:
            log(f"需要下载 {len(tasks)} 个文件，约 {human_size(approx_bytes)}。")

        done_before = 0
        for idx, (label, dst, urls, exp) in enumerate(tasks, start=1):
            if cancel and cancel.is_set():
                raise DownloadCancelled("已取消下载")
            if log:
                log(f"[{idx}/{len(tasks)}] 下载 {label} …")

            def _progress(done: int, total: int, _label: str = label) -> None:
                if progress:
                    overall_total = max(approx_bytes, done_before + (total or done))
                    progress(done_before + done, overall_total, _label)

            actual = download_from_mirrors(
                urls,
                dst,
                progress=_progress,
                cancel=cancel,
                threads=threads,
                expected_size=exp,
                log=log,
            )
            done_before += actual

        self._write_manifest()
        if log:
            log("全部模型下载完成。")

    def _write_manifest(self) -> None:
        try:
            payload = {
                "app_version": __version__,
                "models": {
                    spec.key: {
                        "title": spec.title,
                        "repo": spec.repo,
                        "files": [
                            {
                                "name": fn,
                                "size": self.model_path(spec.key, fn).stat().st_size
                                if self.model_path(spec.key, fn).exists()
                                else 0,
                            }
                            for fn, _ in spec.files
                        ],
                    }
                    for spec in MODELS.values()
                },
            }
            (self.root / "manifest.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass


def format_model_line(row: dict) -> str:
    state = "已就绪" if row.get("ready") else "未下载"
    return f"{row['key']:<18} {state:<6} {row['approx_mb']:>4}MB  {row['title']}"
