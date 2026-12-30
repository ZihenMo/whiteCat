"""Acoustic pitch (F0) + linguistic classifier to distinguish Adult vs. ~2-year-old Toddler speech.

Pure NumPy autocorrelation pitch estimator (< 5ms CPU, 0 VRAM, 0 extra dependencies):
- Adult male F0:   ~85 - 175 Hz
- Adult female F0: ~175 - 265 Hz
- ~2yo toddler F0: ~310 - 520 Hz
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

# Adult explanatory / conversational cues that a ~2-year-old does not produce
_ADULT_PHRASING_RE = re.compile(
    r"(?:怎么办|为什么|怎么引导|台词是|就是.*那首|那首歌|请问|帮我|告诉我|推荐|解释|不乖|发脾气|应该|怎么教|如何|播放|搜索|单曲循环|列表循环|关闭循环|音量|录音|随便|都可以|都行|哪首|一首|下一首|上一首|换一首|换个|刚才|刚刚|继续|暂停|停止|重播|版本|歌手|歌词|不是|不对|错了|我说的是)"
)


@dataclass(slots=True)
class SpeakerProfile:
    kind: str  # "adult" | "toddler" | "unknown"
    median_f0_hz: float | None = None
    voiced_frames: int = 0
    reason: str = ""

    @property
    def is_adult(self) -> bool:
        return self.kind == "adult"

    @property
    def is_toddler(self) -> bool:
        return self.kind == "toddler"


def estimate_median_f0_hz(
    pcm_float32: np.ndarray,
    sample_rate: int = 16000,
    *,
    fmin: float = 80.0,
    fmax: float = 560.0,
) -> tuple[float | None, int]:
    """Estimate median voiced fundamental frequency (Hz) via normalized autocorrelation."""
    if pcm_float32 is None or pcm_float32.size < int(sample_rate * 0.12):
        return None, 0

    arr = np.asarray(pcm_float32, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)

    frame_len = int(sample_rate * 0.032)  # 32ms (~512 samples at 16kHz)
    hop = int(sample_rate * 0.016)
    min_lag = max(2, int(sample_rate / fmax))
    max_lag = min(frame_len - 2, int(sample_rate / fmin))
    if max_lag <= min_lag or arr.size < frame_len:
        return None, 0

    window = np.hanning(frame_len).astype(np.float32)
    f0_values: list[float] = []

    for start in range(0, arr.size - frame_len + 1, hop):
        frame = arr[start : start + frame_len]
        frame = frame - float(np.mean(frame))
        rms = float(np.sqrt(np.mean(frame * frame)))
        if rms < 0.015:
            continue

        w = frame * window
        # Fast FFT-based autocorrelation
        n_fft = 1 << (2 * frame_len - 1).bit_length()
        spec = np.fft.rfft(w, n=n_fft)
        acf = np.fft.irfft(spec * np.conj(spec), n=n_fft)[: max_lag + 1]
        energy0 = float(acf[0])
        if energy0 <= 1e-8:
            continue
        norm_acf = acf / energy0

        search = norm_acf[min_lag : max_lag + 1]
        peak_offset = int(np.argmax(search))
        peak_val = float(search[peak_offset])
        if peak_val < 0.42:
            continue

        lag = min_lag + peak_offset
        # Parabolic interpolation around peak for cleaner Hz precision
        if 0 < lag < max_lag:
            y0, y1, y2 = float(norm_acf[lag - 1]), float(norm_acf[lag]), float(norm_acf[lag + 1])
            denom = y0 - 2.0 * y1 + y2
            if abs(denom) > 1e-6:
                shift = 0.5 * (y0 - y2) / denom
                if -0.5 <= shift <= 0.5:
                    lag = lag + shift

        hz = sample_rate / float(lag)
        if fmin <= hz <= fmax:
            f0_values.append(hz)

    if len(f0_values) < 3:
        return None, len(f0_values)
    return round(float(np.median(f0_values)), 1), len(f0_values)


def classify_speaker(
    pcm_float32: np.ndarray | None,
    sample_rate: int,
    transcript: str = "",
) -> SpeakerProfile:
    """Classify speaker as adult, toddler (~2yo), or unknown using acoustic F0 + text cues."""
    cleaned_len = len(re.sub(r"[\s，。！？、；：“”‘’《》.,!?]+", "", transcript or ""))
    has_adult_text = bool(_ADULT_PHRASING_RE.search(transcript or ""))

    median_f0: float | None = None
    voiced_frames = 0
    if pcm_float32 is not None and pcm_float32.size > 0:
        median_f0, voiced_frames = estimate_median_f0_hz(pcm_float32, sample_rate)

    # Strong linguistic override: complex sentences (>10 chars) or explicit adult phrasing are adults
    if has_adult_text or cleaned_len >= 11:
        return SpeakerProfile(
            kind="adult",
            median_f0_hz=median_f0,
            voiced_frames=voiced_frames,
            reason="adult_linguistics",
        )

    if median_f0 is not None:
        if median_f0 < 275.0:
            sub = "adult_male_pitch" if median_f0 < 175.0 else "adult_female_pitch"
            return SpeakerProfile(
                kind="adult",
                median_f0_hz=median_f0,
                voiced_frames=voiced_frames,
                reason=sub,
            )
        if median_f0 >= 320.0 and cleaned_len <= 8:
            return SpeakerProfile(
                kind="toddler",
                median_f0_hz=median_f0,
                voiced_frames=voiced_frames,
                reason="toddler_high_pitch",
            )
        return SpeakerProfile(
            kind="unknown",
            median_f0_hz=median_f0,
            voiced_frames=voiced_frames,
            reason="borderline_pitch",
        )

    return SpeakerProfile(kind="unknown", median_f0_hz=None, voiced_frames=0, reason="no_audio")
