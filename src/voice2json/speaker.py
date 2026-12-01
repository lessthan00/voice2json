"""轻量级本地对话主体初筛（A/B/C/D）与说话人管理模块。

原理（纯 NumPy 离线运算，单段耗时 < 3ms，无需额外大模型）：
1. 声音频率特征：提取有声帧的基频 Pitch (F0, 75~420Hz)、频谱质心（音色明亮度）与梅尔倒谱包络（声道共振峰特征）。
2. 说话规律特征：结合语速能量包络节律，以及句间停顿时长（短停顿倾向同人续说，明显停顿+基频/共振峰跳变判定对话轮换）。
3. 实时在线记忆：若用户在录音中途已将 A 改名为具体人名（如“张律师”），后续识别为 A 声纹的新段落会自动填入“张律师”。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
from typing import Any

import numpy as np

from .audio import SAMPLE_RATE

SPEAKER_LETTERS = ("A", "B", "C", "D", "E", "F")


def _hz_to_mel(hz: np.ndarray | float) -> np.ndarray | float:
    return 2595.0 * np.log10(1.0 + np.asarray(hz) / 700.0)


def _mel_to_hz(mel: np.ndarray | float) -> np.ndarray | float:
    return 700.0 * (10.0 ** (np.asarray(mel) / 2595.0) - 1.0)


def _build_mel_And_dct(n_fft: int = 512, sr: int = SAMPLE_RATE, n_mels: int = 20, n_mfcc: int = 12):
    n_freqs = n_fft // 2 + 1
    mel_pts = np.linspace(_hz_to_mel(80.0), _hz_to_mel(sr / 2.0 - 200.0), n_mels + 2)
    hz_pts = _mel_to_hz(mel_pts)
    bins = np.floor((n_fft + 1) * hz_pts / sr).astype(int)

    fb = np.zeros((n_mels, n_freqs), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for k in range(left, min(center, n_freqs)):
            fb[m - 1, k] = (k - left) / float(center - left)
        for k in range(center, min(right, n_freqs)):
            fb[m - 1, k] = (right - k) / float(right - center)

    # DCT-II 正交基
    n = np.arange(n_mels, dtype=np.float32)
    k = np.arange(1, n_mfcc + 1, dtype=np.float32)[:, None]
    dct = np.cos(math.pi / n_mels * (n + 0.5) * k).astype(np.float32)
    freqs = np.linspace(0.0, sr / 2.0, n_freqs, dtype=np.float32)
    return fb, dct, freqs


_MEL_FB, _DCT_MAT, _FFT_FREQS = _build_mel_And_dct()


@dataclass
class VoiceSignature:
    pitch_hz: float          # 中位基频 F0 (Hz)，0 表示清音/过短未知
    centroid_hz: float       # 频谱质心 (Hz)
    syllable_rate: float     # 能量调制节律（近似语速特征）
    cepstrum: np.ndarray     # 归一化声道倒谱向量 (12维)
    voiced_sec: float        # 有效发声时长（秒），决定置信权重


def extract_voice_signature(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> VoiceSignature:
    """从一段单声道语音提取基频、频谱质心、语速节律与声道共振峰特征。"""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size < int(sample_rate * 0.12):
        return VoiceSignature(0.0, 0.0, 0.0, np.zeros(12, dtype=np.float32), 0.0)

    # 去除直流偏置并做预加重提升共振峰清晰度
    arr = arr - float(np.mean(arr))
    peak = float(np.max(np.abs(arr)))
    if peak > 1e-5:
        arr = arr / peak
    pre = np.empty_like(arr)
    pre[0] = arr[0]
    pre[1:] = arr[1:] - 0.95 * arr[:-1]

    frame_len = int(0.025 * sample_rate)  # 400
    hop = int(0.010 * sample_rate)        # 160
    if pre.size < frame_len:
        return VoiceSignature(0.0, 0.0, 0.0, np.zeros(12, dtype=np.float32), 0.0)

    n_frames = 1 + (pre.size - frame_len) // hop
    shape = (n_frames, frame_len)
    strides = (pre.strides[0] * hop, pre.strides[0])
    raw_frames = np.lib.stride_tricks.as_strided(arr, shape=shape, strides=strides)
    pre_frames = np.lib.stride_tricks.as_strided(pre, shape=shape, strides=strides)

    rms = np.sqrt(np.mean(raw_frames * raw_frames, axis=1) + 1e-9)
    thresh = max(0.03, float(np.percentile(rms, 35)))
    voiced_mask = rms >= thresh
    if not np.any(voiced_mask):
        voiced_mask[:] = True

    v_raw = raw_frames[voiced_mask]
    v_pre = pre_frames[voiced_mask]
    voiced_sec = float(v_raw.shape[0] * hop) / float(sample_rate)

    # 1. 频谱质心与梅尔倒谱 (MFCC 1..12)
    win = np.hanning(frame_len).astype(np.float32)
    spec = np.abs(np.fft.rfft(v_pre * win, n=512, axis=1)).astype(np.float32)
    power = spec * spec + 1e-8
    spec_sum = np.sum(spec, axis=1) + 1e-8
    centroid_hz = float(np.median(np.sum(spec * _FFT_FREQS[None, :], axis=1) / spec_sum))

    mel_e = np.log(np.maximum(power @ _MEL_FB.T, 1e-8))
    mfcc = mel_e @ _DCT_MAT.T  # (N, 12)
    cep_mean = np.mean(mfcc, axis=0)
    norm = float(np.linalg.norm(cep_mean))
    cep_unit = (cep_mean / norm).astype(np.float32) if norm > 1e-6 else np.zeros(12, dtype=np.float32)

    # 2. 基频 F0 估计（自相关峰值法，覆盖男声 80Hz ~ 女声 400Hz）
    min_lag = int(sample_rate / 400.0)  # 40
    max_lag = int(sample_rate / 80.0)   # 200
    f0_list: list[float] = []
    step_f = max(1, v_raw.shape[0] // 30)  # 最多抽样 30 个高能量帧保持极速
    for frame in v_raw[::step_f]:
        w = frame * win
        ac = np.fft.irfft(np.abs(np.fft.rfft(w, n=1024)) ** 2)[: max_lag + 1]
        if ac[0] <= 1e-6:
            continue
        ac_norm = ac / ac[0]
        sub = ac_norm[min_lag : max_lag + 1]
        best_rel = int(np.argmax(sub))
        best_val = float(sub[best_rel])
        if best_val >= 0.32:
            lag = min_lag + best_rel
            f0_list.append(float(sample_rate) / float(lag))
    pitch_hz = float(np.median(f0_list)) if len(f0_list) >= 2 else 0.0

    # 3. 说话节律（能量包络过均值交变率 -> 音节快慢特征）
    if rms.size >= 8:
        centered = rms - float(np.mean(rms))
        crossings = int(np.sum((centered[:-1] <= 0) & (centered[1:] > 0)))
        dur_total = max(0.2, float(arr.size) / float(sample_rate))
        syllable_rate = round(crossings / dur_total, 2)
    else:
        syllable_rate = 0.0

    return VoiceSignature(
        pitch_hz=round(pitch_hz, 1),
        centroid_hz=round(centroid_hz, 1),
        syllable_rate=syllable_rate,
        cepstrum=cep_unit,
        voiced_sec=round(voiced_sec, 2),
    )


@dataclass
class _SpeakerCluster:
    code: str  # "A", "B", "C", "D"...
    pitch_hz: float
    centroid_hz: float
    syllable_rate: float
    cepstrum: np.ndarray
    total_weight: float = 1.0
    source_tag: str = ""  # 可选通道先验（如双录下 mic vs loopback）


class SpeakerTracker:
    """在线/批量对话主体跟踪器：输出初步主体代号 A/B/C/D 及映射后的真实人名。"""

    def __init__(self, max_speakers: int = 4, sensitivity: float = 0.44) -> None:
        self._lock = threading.RLock()
        self.max_speakers = max(2, min(len(SPEAKER_LETTERS), int(max_speakers)))
        self.sensitivity = sensitivity
        self._clusters: list[_SpeakerCluster] = []
        self._last_code: str = ""
        self._last_end_sec: float = 0.0
        # 代号 -> 用户填写的具体人名（如 {"A": "张律师", "B": "当事人李某"}）
        self._alias_map: dict[str, str] = {}
        # 用户历史填写过的人名列表（最优先排最近使用过的人！）
        self._recent_names: list[str] = []

    def reset(self, keep_recent_names: bool = True) -> None:
        with self._lock:
            self._clusters.clear()
            self._last_code = ""
            self._last_end_sec = 0.0
            self._alias_map.clear()
            if not keep_recent_names:
                self._recent_names.clear()

    def record_used_name(self, name: str) -> None:
        cleaned = str(name or "").strip()
        if not cleaned or cleaned in SPEAKER_LETTERS:
            return
        with self._lock:
            if cleaned in self._recent_names:
                self._recent_names.remove(cleaned)
            self._recent_names.insert(0, cleaned)
            if len(self._recent_names) > 24:
                self._recent_names = self._recent_names[:24]

    def set_cluster_alias(self, code: str, real_name: str) -> None:
        c = str(code or "").strip().upper()
        r = str(real_name or "").strip()
        with self._lock:
            if r:
                self._alias_map[c] = r
                self.record_used_name(r)
            else:
                self._alias_map.pop(c, None)

    def display_name_for(self, code: str) -> str:
        with self._lock:
            return self._alias_map.get(code, code)

    def get_speaker_state(self, segments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """汇总当前会话中已出现的主体统计与优先推荐人名列表（已填过的人排最前）。"""
        with self._lock:
            seen_in_segs: list[str] = []
            counts: dict[str, int] = {}
            cluster_counts: dict[str, int] = {}
            if segments:
                # 逆序扫描使最近刚填过的人排在最前，或保留首次填表顺序——优先把已填真实人名排在 A/B/C/D 之前！
                for s in reversed(segments):
                    spk = str(s.get("speaker") or "").strip()
                    cl = str(s.get("speaker_cluster") or "").strip()
                    if spk:
                        counts[spk] = counts.get(spk, 0) + 1
                        if spk not in seen_in_segs:
                            seen_in_segs.append(spk)
                    if cl:
                        cluster_counts[cl] = cluster_counts.get(cl, 0) + 1

            # 构建最优先候选列表：1) 当前文档刚填过的自定义人名 -> 2) 历史填过的人名 -> 3) A/B/C/D 代号
            priority_names: list[str] = []
            for spk in seen_in_segs:
                if spk not in SPEAKER_LETTERS and spk not in priority_names:
                    priority_names.append(spk)
            for name in self._recent_names:
                if name not in priority_names:
                    priority_names.append(name)
            for spk in seen_in_segs:
                if spk in SPEAKER_LETTERS and spk not in priority_names:
                    priority_names.append(spk)
            for letter in SPEAKER_LETTERS[:4]:
                if letter not in priority_names:
                    priority_names.append(letter)

            clusters_info = []
            all_codes = list(dict.fromkeys([c.code for c in self._clusters] + sorted(cluster_counts.keys())))
            for code in all_codes:
                clusters_info.append(
                    {
                        "code": code,
                        "alias": self._alias_map.get(code, ""),
                        "display": self._alias_map.get(code, code),
                        "count": cluster_counts.get(code, 0),
                    }
                )

            return {
                "priority_speakers": priority_names,
                "speaker_counts": counts,
                "clusters": clusters_info,
                "alias_map": dict(self._alias_map),
            }

    @staticmethod
    def _distance(sig: VoiceSignature, cl: _SpeakerCluster) -> float:
        # 1) 声道共振峰倒谱余弦距离 (0 ~ 2)
        if np.any(sig.cepstrum) and np.any(cl.cepstrum):
            cos_sim = float(np.dot(sig.cepstrum, cl.cepstrum))
            cep_dist = max(0.0, 1.0 - cos_sim)
        else:
            cep_dist = 0.35

        # 2) 基频 Pitch 相对八度差（区分男女声、高低音极具辨识度）
        if sig.pitch_hz > 0 and cl.pitch_hz > 0:
            oct_diff = abs(math.log2(sig.pitch_hz / cl.pitch_hz))
            pitch_dist = min(1.2, oct_diff * 1.45)
        else:
            pitch_dist = 0.25

        # 3) 频谱质心差异
        if sig.centroid_hz > 0 and cl.centroid_hz > 0:
            cent_dist = min(0.8, abs(sig.centroid_hz - cl.centroid_hz) / 1400.0)
        else:
            cent_dist = 0.15

        # 4) 说话语速节律微调
        rate_dist = min(0.4, abs(sig.syllable_rate - cl.syllable_rate) / 6.0)

        return 0.44 * cep_dist + 0.36 * pitch_dist + 0.14 * cent_dist + 0.06 * rate_dist

    def assign(
        self,
        samples: np.ndarray,
        start_sec: float,
        end_sec: float,
        source_tag: str = "",
    ) -> tuple[str, str]:
        """为一段语音分配 (cluster_code, display_speaker)。"""
        sig = extract_voice_signature(samples)
        with self._lock:
            # 双录模式下若提供了明确的物理声道标签（mic=己方, loopback=远端），优先按物理声源隔离！
            if source_tag in {"mic", "loopback"}:
                same_src = [c for c in self._clusters if c.source_tag == source_tag]
                if not same_src and len(self._clusters) < self.max_speakers:
                    code = SPEAKER_LETTERS[len(self._clusters)]
                    self._clusters.append(
                        _SpeakerCluster(
                            code=code,
                            pitch_hz=sig.pitch_hz,
                            centroid_hz=sig.centroid_hz,
                            syllable_rate=sig.syllable_rate,
                            cepstrum=sig.cepstrum.copy(),
                            total_weight=max(0.5, sig.voiced_sec),
                            source_tag=source_tag,
                        )
                    )
                    self._last_code = code
                    self._last_end_sec = end_sec
                    return code, self._alias_map.get(code, code)

            if not self._clusters:
                code = SPEAKER_LETTERS[0]
                self._clusters.append(
                    _SpeakerCluster(
                        code=code,
                        pitch_hz=sig.pitch_hz,
                        centroid_hz=sig.centroid_hz,
                        syllable_rate=sig.syllable_rate,
                        cepstrum=sig.cepstrum.copy(),
                        total_weight=max(0.5, sig.voiced_sec),
                        source_tag=source_tag,
                    )
                )
                self._last_code = code
                self._last_end_sec = end_sec
                return code, self._alias_map.get(code, code)

            gap = max(0.0, float(start_sec) - float(self._last_end_sec))
            # 极短语气词（< 0.42s 如“嗯”、“好”）声纹不够稳：若紧跟上一句（< 0.7s）则沿用上一说话人，若间隔明显且已有 B 则不新建新字母
            is_very_short = sig.voiced_sec < 0.42

            candidates = (
                [c for c in self._clusters if c.source_tag == source_tag]
                if source_tag in {"mic", "loopback"}
                else self._clusters
            ) or self._clusters

            scored: list[tuple[float, _SpeakerCluster]] = []
            for cl in candidates:
                d = self._distance(sig, cl)
                # 对话规律修正：连续短停顿（< 0.8s）呼吸换气大概率仍是同一人发言
                if cl.code == self._last_code and gap < 0.80:
                    d -= 0.08
                # 典型对话轮换间隔（0.6s ~ 3.5s）且声纹已有差异时，稍微降低切到另一已知对话人的阻力
                elif cl.code != self._last_code and 0.55 <= gap <= 4.0:
                    d -= 0.03
                scored.append((d, cl))

            scored.sort(key=lambda x: x[0])
            best_dist, best_cl = scored[0]

            # 判断是否开辟新主体 B / C / D
            spawn_thresh = self.sensitivity + (0.12 if gap < 0.5 else 0.0)
            if (
                not is_very_short
                and best_dist > spawn_thresh
                and len(self._clusters) < self.max_speakers
            ):
                new_code = SPEAKER_LETTERS[len(self._clusters)]
                self._clusters.append(
                    _SpeakerCluster(
                        code=new_code,
                        pitch_hz=sig.pitch_hz,
                        centroid_hz=sig.centroid_hz,
                        syllable_rate=sig.syllable_rate,
                        cepstrum=sig.cepstrum.copy(),
                        total_weight=max(0.5, sig.voiced_sec),
                        source_tag=source_tag,
                    )
                )
                self._last_code = new_code
                self._last_end_sec = end_sec
                return new_code, self._alias_map.get(new_code, new_code)

            # 更新命中的主体声纹中心（按有效时长加权滑动更新）
            if not is_very_short:
                w_new = min(2.5, max(0.3, sig.voiced_sec))
                alpha = w_new / (best_cl.total_weight + w_new)
                if sig.pitch_hz > 0:
                    best_cl.pitch_hz = (
                        (1.0 - alpha) * best_cl.pitch_hz + alpha * sig.pitch_hz
                        if best_cl.pitch_hz > 0
                        else sig.pitch_hz
                    )
                if sig.centroid_hz > 0:
                    best_cl.centroid_hz = (1.0 - alpha) * best_cl.centroid_hz + alpha * sig.centroid_hz
                best_cl.syllable_rate = (1.0 - alpha) * best_cl.syllable_rate + alpha * sig.syllable_rate
                if np.any(sig.cepstrum):
                    merged = (1.0 - alpha) * best_cl.cepstrum + alpha * sig.cepstrum
                    nrm = float(np.linalg.norm(merged))
                    if nrm > 1e-6:
                        best_cl.cepstrum = (merged / nrm).astype(np.float32)
                best_cl.total_weight = min(25.0, best_cl.total_weight + w_new)

            chosen = best_cl.code
            self._last_code = chosen
            self._last_end_sec = end_sec
            return chosen, self._alias_map.get(chosen, chosen)
