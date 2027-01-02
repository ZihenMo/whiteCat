"""Playback reference tap and echo estimation used for full-duplex barge-in."""

from __future__ import annotations

import math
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
_LEGACY_MIN_CORRELATION = 0.15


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
        self._append_seq = 0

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
            self._append_seq += 1
            while self._chunks and self._chunks[0][0] < cutoff:
                self._chunks.popleft()

    @property
    def append_seq(self) -> int:
        with self._lock:
            return self._append_seq

    def last_append_age(self) -> float | None:
        """Seconds elapsed since the most recent append, or None when nothing was appended."""
        with self._lock:
            if not self._chunks:
                return None
            return max(0.0, time.monotonic() - self._chunks[-1][0])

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
    erle_db: float = 0.0
    aec_active: bool = False
    confidence: float = 0.0
    low_confidence: bool = False


def _extract_ref_segment(ref: np.ndarray, length: int, lag: int) -> np.ndarray | None:
    end = ref.size - lag
    start = end - length
    if start < 0 or end > ref.size or length <= 0:
        return None
    return ref[start:end]


def _best_lag_correlation(
    mic: np.ndarray,
    ref: np.ndarray,
    *,
    max_lag: int,
    current_lag: int | None = None,
) -> tuple[int, float, float, float | None] | None:
    """Search microphone/reference alignment with FFT cross-correlation.

    Returns ``(lag, least_squares_gain, normalized_score, current_lag_score)`` where
    lag is the distance from the end of ``ref`` back to the reference sample that
    matches the end of ``mic``.  ``normalized_score`` is in [0, 1]; 1 means the mic
    chunk is fully explained by the scaled aligned reference.
    """
    mic_arr = np.asarray(mic, dtype=np.float32).reshape(-1)
    ref_arr = np.asarray(ref, dtype=np.float32).reshape(-1)
    length = mic_arr.size
    ref_len = ref_arr.size
    if length == 0 or ref_len < length:
        return None
    max_lag_eff = min(int(max_lag), ref_len - length)
    if max_lag_eff < 0:
        return None

    mic64 = mic_arr.astype(np.float64)
    mic_energy = float(np.dot(mic64, mic64))
    if mic_energy <= 1e-12:
        return None

    nfft = 1 << max(1, (max(ref_len, length) - 1).bit_length())
    corr_full = np.fft.irfft(
        np.fft.rfft(ref_arr, nfft) * np.conj(np.fft.rfft(mic_arr, nfft)), nfft
    )
    ref64 = ref_arr.astype(np.float64)
    cumsum = np.concatenate(([0.0], np.cumsum(ref64 * ref64)))
    energies_all = cumsum[length : ref_len + 1] - cumsum[: ref_len - length + 1]

    k0 = (ref_len - length) - max_lag_eff
    k1 = ref_len - length
    corr_lag = corr_full[k0 : k1 + 1][::-1]
    energy_lag = energies_all[k0 : k1 + 1][::-1]
    scores = (corr_lag * corr_lag) / (energy_lag + 1e-12) / mic_energy
    best_lag = int(np.argmax(scores))
    if energy_lag[best_lag] <= 1e-12:
        return None
    gain = float(corr_lag[best_lag] / energy_lag[best_lag])
    current_score: float | None = None
    if current_lag is not None:
        idx = int(current_lag)
        if 0 <= idx <= max_lag_eff:
            current_score = float(scores[idx])
    return best_lag, gain, float(scores[best_lag]), current_score


def _search_best_lag(
    mic: np.ndarray,
    ref: np.ndarray,
    *,
    max_lag: int,
) -> tuple[int, float, float] | None:
    mic_arr = np.asarray(mic, dtype=np.float32).reshape(-1)
    found = _best_lag_correlation(mic_arr, ref, max_lag=max_lag)
    if found is None:
        return None
    lag, gain, score, _ = found
    mic64 = mic_arr.astype(np.float64)
    mic_energy = float(np.dot(mic64, mic64))
    err = mic_energy * max(0.0, 1.0 - min(1.0, score))
    return lag, gain, err


def suppress_playback_echo(
    mic: np.ndarray,
    ref: np.ndarray,
    *,
    max_lag_sec: float = 0.4,
    min_score: float = _LEGACY_MIN_CORRELATION,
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
    found = _best_lag_correlation(mic_arr, ref_arr, max_lag=max_lag)
    if found is None or found[2] < min_score:
        estimate.echo_dominated = ref_rms > 0.008 and mic_rms < max(0.012, ref_rms * 0.6)
        return estimate

    lag, gain, _score, _ = found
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


class AdaptiveEchoCanceller:
    """Streaming block-NLMS echo canceller with tracked reference delay.

    Mic chunks are processed consecutively while ``ref`` is the recent playback
    reference history ending at the current playback position.  Delay is tracked by
    normalized cross-correlation over the recent mic history; the adaptive filter
    then models the residual delay offset plus early room response and cancels the
    echo sample by sample.  The filter only activates once the reference window
    covers the configured delay range, so short start-up history stays on bypass.
    """

    def __init__(
        self,
        *,
        sample_rate: int = REFERENCE_SAMPLE_RATE,
        filter_taps: int = 512,
        max_delay_sec: float = 0.45,
        step_size: float = 0.35,
        delay_margin: int | None = None,
        history_sec: float = 0.256,
        lock_threshold: float = 0.2,
        min_confidence: float = 0.15,
        low_confidence_reset_blocks: int = 6,
    ) -> None:
        self.sample_rate = max(1, int(sample_rate))
        self.filter_taps = max(16, int(filter_taps))
        self.max_delay_samples = max(0, int(round(max_delay_sec * self.sample_rate)))
        self.step_size = float(step_size)
        self.delay_margin = (
            max(8, int(delay_margin))
            if delay_margin is not None
            else max(16, min(self.filter_taps // 8, 64))
        )
        self.delay_margin = min(self.delay_margin, self.filter_taps - 1)
        self.history_samples = max(
            self.filter_taps, int(round(history_sec * self.sample_rate))
        )
        self.lock_threshold = float(lock_threshold)
        self.min_confidence = float(min_confidence)
        self.low_confidence_reset_blocks = max(1, int(low_confidence_reset_blocks))
        self._lock = threading.Lock()
        self._weights = np.zeros(self.filter_taps, dtype=np.float32)
        self._mic_history = np.zeros(0, dtype=np.float32)
        self._lag: int | None = None
        self._gain = 0.0
        self._score = 0.0
        self._low_conf_streak = 0

    @property
    def lag_samples(self) -> int:
        return int(self._lag or 0)

    @property
    def is_locked(self) -> bool:
        return self._lag is not None

    def reset(self) -> None:
        with self._lock:
            self._release_lock_locked()

    def _release_lock_locked(self) -> None:
        self._weights.fill(0.0)
        self._mic_history = np.zeros(0, dtype=np.float32)
        self._lag = None
        self._gain = 0.0
        self._score = 0.0
        self._low_conf_streak = 0

    def process(self, mic: np.ndarray, ref: np.ndarray) -> EchoEstimate:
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

        with self._lock:
            self._mic_history = np.concatenate([self._mic_history, mic_arr])
            if self._mic_history.size > self.history_samples:
                self._mic_history = self._mic_history[-self.history_samples :]

            full_range = (
                ref_arr.size - self._mic_history.size
            ) >= self.max_delay_samples
            found = None
            if self._lag is not None or full_range:
                found = _best_lag_correlation(
                    self._mic_history,
                    ref_arr,
                    max_lag=self.max_delay_samples,
                    current_lag=self._lag,
                )
            if found is not None:
                lag, gain, score, current_score = found
                accept = False
                if score >= self.lock_threshold and abs(gain) <= 20.0:
                    if self._lag is None:
                        accept = full_range
                    elif lag == self._lag:
                        self._gain = float(gain)
                        self._score = float(score)
                    elif current_score is None:
                        accept = score >= self.lock_threshold
                    elif (
                        score >= max(self.lock_threshold, 0.35)
                        and score > current_score * 1.15
                    ):
                        accept = True
                if accept:
                    self._lag = int(lag)
                    self._gain = float(gain)
                    self._score = float(score)

            if self._lag is None or self._lag > self.max_delay_samples:
                self._low_conf_streak = 0
                return estimate

            # Confidence is measured on the current block at the locked lag: a block
            # whose mic energy is mostly voice/silence must never be shaped by a stale
            # gain, even if the recent history still contains old echo.
            seg = _extract_ref_segment(ref_arr, mic_arr.size, self._lag)
            confidence = 0.0
            block_gain = 0.0
            if seg is not None:
                mic64 = mic_arr.astype(np.float64)
                seg64 = seg.astype(np.float64)
                mic_energy = float(np.dot(mic64, mic64))
                seg_energy = float(np.dot(seg64, seg64))
                if mic_energy > 1e-12 and seg_energy > 1e-12:
                    corr = float(np.dot(mic64, seg64))
                    confidence = min(1.0, (corr * corr) / (seg_energy * mic_energy))
                    block_gain = corr / seg_energy
            estimate.confidence = confidence
            if confidence < self.lock_threshold or confidence < self.min_confidence:
                self._low_conf_streak += 1
                estimate.low_confidence = True
                estimate.lag_samples = self._lag
                if self._low_conf_streak >= self.low_confidence_reset_blocks:
                    self._release_lock_locked()
                return estimate
            self._low_conf_streak = 0
            if abs(block_gain) <= 20.0:
                self._gain = float(block_gain)

            margin = self.delay_margin
            align_lag = max(0, self._lag - margin)
            length = mic_arr.size
            ref_len = ref_arr.size
            start = ref_len - length - align_lag - (self.filter_taps - 1)
            if start < 0:
                return estimate
            u_ext = ref_arr[start : start + length + self.filter_taps - 1]
            if u_ext.size != length + self.filter_taps - 1:
                return estimate

            weights = self._weights
            weights[self.filter_taps - 1 - margin] = np.float32(self._gain)
            echo_hat_pre = np.correlate(u_ext, weights, mode="valid").astype(np.float32)
            if echo_hat_pre.size != length:
                return estimate
            residual_pre = (mic_arr - echo_hat_pre).astype(np.float32)
            residual_pre_rms = _rms(residual_pre)
            ratio = residual_pre_rms / max(mic_rms, 1e-9)
            if ratio <= 0.55:
                residual = self._adapt_block(mic_arr, u_ext, length)
            else:
                residual = residual_pre

            residual_rms = _rms(residual)
            echo_rms = _rms((mic_arr - residual).astype(np.float32))
            estimate.residual = residual
            estimate.residual_rms = residual_rms
            estimate.gain = self._gain
            estimate.lag_samples = self._lag
            estimate.aec_active = True
            estimate.erle_db = (
                20.0 * math.log10(mic_rms / max(residual_rms, 1e-9))
                if mic_rms > 0.0
                else 0.0
            )
            cancelled = residual_rms < mic_rms * 0.6
            quiet_residual = residual_rms < max(0.012, ref_rms * 0.08)
            estimate.echo_dominated = bool(
                ref_rms > 0.008
                and echo_rms > 0.004
                and cancelled
                and quiet_residual
            )
            return estimate

    def _adapt_block(
        self, mic_arr: np.ndarray, u_ext: np.ndarray, length: int
    ) -> np.ndarray:
        weights = self._weights
        taps = self.filter_taps
        mu = self.step_size
        residual = np.empty(length, dtype=np.float32)
        for index in range(length):
            frame = u_ext[index : index + taps]
            err = float(mic_arr[index] - np.dot(weights, frame))
            residual[index] = err
            norm = float(np.dot(frame, frame)) + 1e-5
            weights += np.float32(mu * err / norm) * frame
        return residual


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
