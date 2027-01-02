"""Warm synthesized acoustic chimes (kalimba/bell) and cosine fade helpers (zero external files)."""

from __future__ import annotations

import numpy as np


def apply_cosine_fades(
    pcm: np.ndarray,
    sample_rate: int,
    *,
    fade_in_ms: float = 40.0,
    fade_out_ms: float = 200.0,
) -> np.ndarray:
    """Apply smooth half-cosine fade-in and fade-out to eliminate abrupt starts/stops."""
    if pcm.size == 0 or sample_rate <= 0:
        return pcm
    out = pcm.astype(np.float32, copy=True)
    n = out.shape[0]

    fi = min(n // 2, max(0, int(sample_rate * fade_in_ms / 1000.0)))
    if fi > 1:
        ramp = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))).astype(np.float32)
        if out.ndim == 2:
            out[:fi] *= ramp[:, None]
        else:
            out[:fi] *= ramp

    fo = min(n // 2, max(0, int(sample_rate * fade_out_ms / 1000.0)))
    if fo > 1:
        ramp = (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fo, dtype=np.float32)))).astype(np.float32)
        if out.ndim == 2:
            out[-fo:] *= ramp[:, None]
        else:
            out[-fo:] *= ramp

    return out


def _bell_note(freq_hz: float, dur_sec: float, sr: int, amp: float = 0.22) -> np.ndarray:
    t = np.linspace(0.0, dur_sec, int(sr * dur_sec), endpoint=False, dtype=np.float32)
    # Warm fundamental + gentle 2nd harmonic with natural exponential decay
    env = np.exp(-t * (5.5 / max(0.15, dur_sec)))
    attack = np.minimum(1.0, t / 0.012)
    wave = (0.78 * np.sin(2.0 * np.pi * freq_hz * t) + 0.22 * np.sin(4.0 * np.pi * freq_hz * t)) * env * attack
    return (wave * amp).astype(np.float32)


def generate_cue(kind: str, sample_rate: int = 22050) -> tuple[np.ndarray, int]:
    """Generate a gentle ear-safe chime for wake confirmation, poem boundaries, or recording."""
    if kind == "wake":
        # Bright warm rising two-note ding-dong (C5 -> G5)
        n1 = _bell_note(523.25, 0.14, sample_rate, amp=0.22)
        n2 = _bell_note(783.99, 0.24, sample_rate, amp=0.24)
        out = np.concatenate([n1, n2])
    elif kind == "poem_start":
        # Gentle soft wooden/kalimba prelude (E5 -> G5)
        n1 = _bell_note(659.25, 0.18, sample_rate, amp=0.16)
        n2 = _bell_note(783.99, 0.28, sample_rate, amp=0.16)
        out = np.concatenate([n1, n2, np.zeros(int(sample_rate * 0.12), dtype=np.float32)])
    elif kind == "poem_end":
        # Soft resolving lullaby cadence (G5 -> E5 -> C5)
        n1 = _bell_note(783.99, 0.16, sample_rate, amp=0.15)
        n2 = _bell_note(659.25, 0.16, sample_rate, amp=0.15)
        n3 = _bell_note(523.25, 0.36, sample_rate, amp=0.16)
        out = np.concatenate([np.zeros(int(sample_rate * 0.08), dtype=np.float32), n1, n2, n3])
    elif kind == "listen":
        # Soft attentive two-note prompt (G5 -> E5) played whenever BaiMao opens its ears
        n1 = _bell_note(783.99, 0.12, sample_rate, amp=0.18)
        n2 = _bell_note(659.25, 0.22, sample_rate, amp=0.18)
        out = np.concatenate([n1, np.zeros(int(sample_rate * 0.05), dtype=np.float32), n2])
    elif kind == "close":
        # Descending closing two-note (E5 -> C5) marking the end of the hands-free follow-up window
        n1 = _bell_note(659.25, 0.09, sample_rate, amp=0.16)
        n2 = _bell_note(523.25, 0.17, sample_rate, amp=0.16)
        out = np.concatenate([n1, np.zeros(int(sample_rate * 0.025), dtype=np.float32), n2])
    elif kind == "chat_enter":
        # Three-note ascending arpeggio (C5 -> E5 -> G5) opening companion chat mode
        n1 = _bell_note(523.25, 0.13, sample_rate, amp=0.17)
        n2 = _bell_note(659.25, 0.13, sample_rate, amp=0.17)
        n3 = _bell_note(783.99, 0.24, sample_rate, amp=0.19)
        gap = np.zeros(int(sample_rate * 0.03), dtype=np.float32)
        out = np.concatenate([n1, gap, n2, gap, n3])
    elif kind == "chat_exit":
        # Three-note descending cadence (G5 -> E5 -> C5) closing companion chat mode
        n1 = _bell_note(783.99, 0.13, sample_rate, amp=0.15)
        n2 = _bell_note(659.25, 0.13, sample_rate, amp=0.15)
        n3 = _bell_note(523.25, 0.28, sample_rate, amp=0.16)
        gap = np.zeros(int(sample_rate * 0.03), dtype=np.float32)
        out = np.concatenate([n1, gap, n2, gap, n3])
    elif kind == "ack":
        # Very light single soft note acknowledging a wake-only utterance without TTS
        out = _bell_note(880.0, 0.12, sample_rate, amp=0.08)
    elif kind == "rec_start":
        out = _bell_note(698.46, 0.18, sample_rate, amp=0.20)
    elif kind == "rec_stop":
        n1 = _bell_note(698.46, 0.12, sample_rate, amp=0.18)
        n2 = _bell_note(523.25, 0.22, sample_rate, amp=0.18)
        out = np.concatenate([n1, n2])
    elif kind == "game_win":
        # Cheerful bright marimba victory arpeggio (C5 -> E5 -> G5 -> C6)
        n1 = _bell_note(523.25, 0.11, sample_rate, amp=0.22)
        n2 = _bell_note(659.25, 0.11, sample_rate, amp=0.22)
        n3 = _bell_note(783.99, 0.12, sample_rate, amp=0.24)
        n4 = _bell_note(1046.50, 0.30, sample_rate, amp=0.25)
        out = np.concatenate([n1, n2, n3, n4])
    elif kind == "game_try":
        # Gentle encouraging hint chime (E5 -> D5, never a harsh buzzer)
        n1 = _bell_note(659.25, 0.14, sample_rate, amp=0.16)
        n2 = _bell_note(587.33, 0.22, sample_rate, amp=0.16)
        out = np.concatenate([n1, n2])
    else:
        out = _bell_note(587.33, 0.16, sample_rate, amp=0.18)

    return apply_cosine_fades(out, sample_rate, fade_in_ms=10.0, fade_out_ms=60.0), sample_rate
