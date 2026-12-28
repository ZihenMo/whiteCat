"""Playback reference tap and echo estimation used for full-duplex barge-in."""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

import numpy as np

REFERENCE_SAMPLE_RATE = 16000
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def _to_mono16k(data: np.ndarray, sample_rate: int, channels: int) -> np.ndarray:
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 1:
        if channels > 1 and arr.size % channels == 0:
            arr = arr.reshape(-1, channels)
        elif channels > 1:
            arr = arr[::channels]
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    if arr.size == 0:
        return np.zeros(0, dtype=np.float32)
    if sample_rate != REFERENCE_SAMPLE_RATE:
        out_len = max(1, int(round(arr.size * REFERENCE_SAMPLE_RATE / float(sample_rate))))
        src_x = np.linspace(0.0, 1.0, arr.size, dtype=np.float32)
        dst_x = np.linspace(0.0, 1.0, out_len, dtype=np.float32)
        arr = np.interp(dst_x, src_x, arr).astype(np.float32)
    return arr.astype(np.float32, copy=False)


def _rms(arr: np.ndarray) -> float:
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(arr, dtype=np.float64))))


class PlaybackReference:
    """Thread-safe short ring buffer of what was just sent to the speaker."""

    def __init__(self, *, max_age_sec: float = 2.0) -> None:
        self.max_age_sec = max_age_sec
        self._chunks: deque[tuple[float, np.ndarray]] = deque()
        self._lock = threading.Lock()

    def append(
        self,
        data: Any,
        sample_rate: int,
        channels: int = 1,
        *,
        gain: float = 1.0,
    ) -> None:
        arr = _to_mono16k(np.asarray(data, dtype=np.float32), sample_rate, channels)
        if arr.size == 0:
            return
        if gain != 1.0:
            arr = arr * float(gain)
        now = time.monotonic()
        cutoff = now - self.max_age_sec
        with self._lock:
            self._chunks.append((now, arr))
            while self._chunks and self._chunks[0][0] < cutoff:
                self._chunks.popleft()

    def recent_rms(self, window_sec: float = 0.6) -> float:
        merged = self.recent_samples(window_sec)
        if merged.size == 0:
            return 0.0
        return _rms(merged)

    def recent_samples(self, window_sec: float = 0.25) -> np.ndarray:
        cutoff = time.monotonic() - max(0.02, window_sec)
        with self._lock:
            chunks = [arr for ts, arr in self._chunks if ts >= cutoff]
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks).astype(np.float32, copy=False)

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()


@dataclass
class EchoEstimate:
    residual: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    mic_rms: float = 0.0
    ref_rms: float = 0.0
    residual_rms: float = 0.0
    gain: float = 0.0
    lag_samples: int = 0
    echo_dominated: bool = False


def _extract_ref_segment(ref: np.ndarray, length: int, lag: int) -> np.ndarray | None:
    end = ref.size - lag
    start = end - length
    if start < 0 or end > ref.size or length <= 0:
        return None
    return ref[start:end]


def _search_best_lag(
    mic: np.ndarray,
    ref: np.ndarray,
    *,
    max_lag: int,
) -> tuple[int, float, float] | None:
    length = mic.size
    if length == 0 or ref.size < length:
        return None

    coarse_step = max(1, length // 160)
    mic_c = mic[::coarse_step]
    ref_c = ref[::coarse_step]
    len_c = mic_c.size
    max_lag_c = max(0, min(max_lag, ref.size - length) // coarse_step)
    mic_energy = float(np.dot(mic_c, mic_c))
    if mic_energy <= 1e-12:
        return None
    best_coarse_lag = 0
    best_err = mic_energy
    step_c = max(1, 4 // coarse_step)
    for lag_c in range(0, max_lag_c + 1, step_c):
        seg = _extract_ref_segment(ref_c, len_c, lag_c)
        if seg is None:
            continue
        seg_energy = float(np.dot(seg, seg))
        if seg_energy <= 1e-12:
            continue
        dot = float(np.dot(mic_c, seg))
        err = mic_energy - (dot * dot) / seg_energy
        if err < best_err:
            best_err = err
            best_coarse_lag = lag_c

    center = best_coarse_lag * coarse_step
    best: tuple[int, float, float] | None = None
    best_full_err = mic_energy
    max_lag_full = max(0, min(max_lag, ref.size - length))
    for lag in range(max(0, center - 2 * coarse_step), min(max_lag_full, center + 2 * coarse_step) + 1):
        seg = _extract_ref_segment(ref, length, lag)
        if seg is None:
            continue
        seg_energy = float(np.dot(seg, seg))
        if seg_energy <= 1e-12:
            continue
        dot = float(np.dot(mic, seg))
        gain = dot / seg_energy
        res = mic - gain * seg
        err = float(np.dot(res, res))
        if err < best_full_err:
            best_full_err = err
            best = (lag, gain, err)
    if best is None:
        return None
    return best


def suppress_playback_echo(
    mic: np.ndarray,
    ref: np.ndarray,
    *,
    max_lag_sec: float = 0.28,
) -> EchoEstimate:
    """Estimate speaker echo inside a mic chunk and return the echo-cancelled residual."""
    mic_arr = np.asarray(mic, dtype=np.float32).reshape(-1)
    ref_arr = np.asarray(ref, dtype=np.float32).reshape(-1)
    mic_rms = _rms(mic_arr)
    ref_rms = _rms(ref_arr)
    estimate = EchoEstimate(
        residual=mic_arr,
        mic_rms=mic_rms,
        ref_rms=ref_rms,
        residual_rms=mic_rms,
    )
    if mic_arr.size == 0 or ref_arr.size == 0:
        return estimate

    max_lag = max(0, int(round(max_lag_sec * REFERENCE_SAMPLE_RATE)))
    found = _search_best_lag(mic_arr, ref_arr, max_lag=max_lag)
    if found is None:
        estimate.echo_dominated = ref_rms > 0.008 and mic_rms < max(0.012, ref_rms * 0.6)
        return estimate

    lag, gain, _ = found
    seg = _extract_ref_segment(ref_arr, mic_arr.size, lag)
    if seg is None:
        return estimate
    residual = (mic_arr - gain * seg).astype(np.float32)
    residual_rms = _rms(residual)
    echo_rms = abs(gain) * _rms(seg)
    estimate.residual = residual
    estimate.residual_rms = residual_rms
    estimate.gain = float(gain)
    estimate.lag_samples = int(lag)
    # Dominated when playback is audible, cancellation strongly reduced energy, and
    # what remains is below a normal near-field speaking level.
    cancelled = residual_rms < mic_rms * 0.65
    quiet_residual = residual_rms < max(0.014, ref_rms * 0.42)
    estimate.echo_dominated = bool(
        ref_rms > 0.008 and echo_rms > 0.004 and cancelled and quiet_residual
    )
    return estimate


def _normalize_text(text: str) -> str:
    return _PUNCT_RE.sub("", (text or "").strip().lower())


def looks_like_self_echo(transcript: str, spoken_text: str, *, threshold: float = 0.72) -> bool:
    """Return True when an ASR transcript is plausibly the assistant's own TTS echoing back."""
    tr = _normalize_text(transcript)
    sp = _normalize_text(spoken_text)
    if len(tr) < 2 or len(sp) < 2:
        return False
    if tr == sp:
        return True
    if len(tr) >= 4 and (tr in sp or sp in tr):
        return True
    if len(sp) >= 4 and len(tr) >= 3 and sp in tr:
        return True
    ratio = SequenceMatcher(None, tr, sp).ratio()
    return ratio >= threshold
