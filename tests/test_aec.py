"""Verify software AEC: ERLE, delay tracking, wake barge-in, bypass and config fallback."""

# ruff: noqa: E402

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest

from app.audio.echo_gate import (
    AdaptiveEchoCanceller,
    PlaybackReference,
    suppress_playback_echo,
)
from app.audio.input_manager import AudioInputManager
from app.config import AppConfig

SR = 16000
AEC_MIN_ERLE_DB = 12.0
_EPS = 1e-12


def _rms(arr: np.ndarray) -> float:
    if arr is None or arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(arr, dtype=np.float64))))


def _shift(arr: np.ndarray, delay: int) -> np.ndarray:
    out = np.zeros_like(arr)
    if delay <= 0:
        return arr.copy()
    if delay < arr.size:
        out[delay:] = arr[:-delay]
    return out


def _music_reference(
    samples: int, *, seed: int = 5, target_rms: float = 0.1
) -> np.ndarray:
    """Broadband amplitude-modulated signal resembling music playback."""
    rng = np.random.default_rng(seed)
    t = np.arange(samples, dtype=np.float64) / float(SR)
    raw = rng.standard_normal(samples)
    smooth = np.convolve(raw, np.ones(12, dtype=np.float64) / 12.0, mode="same")
    sig = 0.7 * smooth + 0.3 * raw
    sig += 0.25 * np.sin(2.0 * np.pi * 180.0 * t) * np.sin(2.0 * np.pi * 0.4 * t)
    sig *= 0.85 + 0.15 * np.sin(2.0 * np.pi * 0.8 * t)
    sig *= target_rms / max(_rms(sig.astype(np.float32)), _EPS)
    return sig.astype(np.float32)


def _normal_voice(
    samples: int, *, seed: int = 9, target_rms: float = 0.05
) -> np.ndarray:
    """Near-field speaking voice with a distinct high band from the music reference."""
    rng = np.random.default_rng(seed)
    t = np.arange(samples, dtype=np.float64) / float(SR)
    sig = (
        0.5 * np.sin(2.0 * np.pi * 900.0 * t)
        + 0.3 * np.sin(2.0 * np.pi * 1400.0 * t)
        + 0.2 * rng.standard_normal(samples)
    )
    sig *= target_rms / max(_rms(sig.astype(np.float32)), _EPS)
    return sig.astype(np.float32)


def _echo_from_ref(
    ref: np.ndarray,
    *,
    delay_samples: int,
    gain: float = 0.45,
    reverb: bool = True,
) -> np.ndarray:
    echo = gain * _shift(ref, delay_samples)
    if reverb:
        echo = echo + 0.12 * gain * _shift(ref, delay_samples + 17)
        echo = echo + 0.06 * gain * _shift(ref, delay_samples + 29)
    return echo.astype(np.float32)


def _stream_aec(
    ref: np.ndarray,
    mic: np.ndarray,
    *,
    chunk: int = 512,
    ref_window: int = SR,
    canceller: AdaptiveEchoCanceller | None = None,
) -> tuple[np.ndarray, list[Any], AdaptiveEchoCanceller]:
    aec = canceller or AdaptiveEchoCanceller(
        sample_rate=SR,
        filter_taps=512,
        max_delay_sec=0.45,
        step_size=0.35,
    )
    residual = np.zeros_like(mic, dtype=np.float32)
    estimates: list[Any] = []
    for start in range(0, mic.size - chunk + 1, chunk):
        end = start + chunk
        ref_hist = ref[max(0, end - ref_window) : end]
        estimate = aec.process(mic[start:end], ref_hist)
        residual[start:end] = estimate.residual
        estimates.append(estimate)
    return residual, estimates, aec


def _erle_db(mic: np.ndarray, residual: np.ndarray) -> float:
    mic_power = float(np.mean(np.square(mic, dtype=np.float64)))
    res_power = float(np.mean(np.square(residual, dtype=np.float64)))
    return float(10.0 * np.log10(max(mic_power, _EPS) / max(res_power, _EPS)))


@pytest.mark.parametrize("delay_ms", [100, 200, 300])
def test_aec_synthetic_echo_erle_for_bluetooth_delays(delay_ms: int) -> None:
    samples = SR * 3
    ref = _music_reference(samples, seed=100 + delay_ms, target_rms=0.1)
    delay = int(round(delay_ms * SR / 1000.0))
    echo = _echo_from_ref(ref, delay_samples=delay)
    rng = np.random.default_rng(300 + delay_ms)
    mic = (echo + rng.standard_normal(samples) * 0.0025).astype(np.float32)

    residual, estimates, aec = _stream_aec(ref, mic, chunk=512)

    warm = int(1.5 * SR)
    used = samples - 512 + 1
    erle_db = _erle_db(mic[warm:used], residual[warm:used])
    assert erle_db >= AEC_MIN_ERLE_DB, f"ERLE {erle_db:.2f}dB below {AEC_MIN_ERLE_DB}dB"
    assert estimates[-1].aec_active is True
    assert abs(aec.lag_samples - delay) <= 8


def test_aec_tracks_reference_delay_step_change() -> None:
    samples = SR * 4
    rng = np.random.default_rng(77)
    ref = (rng.standard_normal(samples) * 0.1).astype(np.float32)
    delay_a = int(0.12 * SR)
    delay_b = int(0.28 * SR)
    gain = 0.45
    mid = samples // 2
    echo = np.zeros(samples, dtype=np.float32)
    echo_a = _echo_from_ref(ref, delay_samples=delay_a, gain=gain, reverb=False)
    echo_b = _echo_from_ref(ref, delay_samples=delay_b, gain=gain, reverb=False)
    echo[:mid] = echo_a[:mid]
    echo[mid:] = echo_b[mid:]
    mic = (echo + rng.standard_normal(samples) * 0.0025).astype(np.float32)

    aec = AdaptiveEchoCanceller(
        sample_rate=SR, filter_taps=512, max_delay_sec=0.45, step_size=0.35
    )
    residual = np.zeros_like(mic, dtype=np.float32)
    chunk = 512
    timeline: list[tuple[int, int]] = []
    for start in range(0, samples - chunk + 1, chunk):
        end = start + chunk
        ref_hist = ref[max(0, end - SR) : end]
        estimate = aec.process(mic[start:end], ref_hist)
        residual[start:end] = estimate.residual
        timeline.append((end, estimate.lag_samples))

    before = [lag for end, lag in timeline if int(1.5 * SR) <= end <= mid]
    assert before and all(abs(lag - delay_a) <= 16 for lag in before)
    settled_at = mid + int(0.35 * SR)
    after = [lag for end, lag in timeline if end >= settled_at]
    assert after and all(abs(lag - delay_b) <= 64 for lag in after)
    post_erle = _erle_db(mic[mid + SR : samples - chunk + 1], residual[mid + SR : samples - chunk + 1])
    assert post_erle >= AEC_MIN_ERLE_DB


def test_config_switch_disables_aec_and_falls_back_to_legacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.audio import input_manager as input_manager_module

    calls = {"legacy": 0}
    original = input_manager_module.suppress_playback_echo

    def _spy(*args: Any, **kwargs: Any) -> Any:
        calls["legacy"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(input_manager_module, "suppress_playback_echo", _spy)

    rng = np.random.default_rng(7)
    ref_sig = (rng.standard_normal(16000) * 0.1).astype(np.float32)
    mic_len, lag = 680, 400
    seg = ref_sig[ref_sig.size - lag - mic_len : ref_sig.size - lag]
    pure_echo = (0.5 * seg).astype(np.float32)
    voice = (rng.standard_normal(mic_len) * 0.35).astype(np.float32)

    default_cfg = AppConfig()
    assert default_cfg.audio.echo_cancellation_enabled is True
    assert default_cfg.audio.aec_filter_taps == 512
    assert default_cfg.audio.aec_erle_db > 0

    enabled_player = _StubPlayer()
    enabled_player.playback_reference.append(ref_sig, SR, 1)
    enabled_sm = _StubSM(enabled_player)
    enabled_im = AudioInputManager(default_cfg, enabled_sm, _StubKWS(), _SilentVAD())
    assert enabled_im._condition_echo(pure_echo) is None
    enabled_residual = enabled_im._condition_echo((pure_echo + voice).astype(np.float32))
    assert enabled_residual is not None
    assert _rms(enabled_residual) > 0.2
    assert enabled_im._aec is not None
    assert calls["legacy"] == 0

    disabled_cfg = AppConfig()
    disabled_cfg.audio.echo_cancellation_enabled = False
    disabled_player = _StubPlayer()
    disabled_player.playback_reference.append(ref_sig, SR, 1)
    disabled_sm = _StubSM(disabled_player)
    disabled_im = AudioInputManager(disabled_cfg, disabled_sm, _StubKWS(), _SilentVAD())
    assert disabled_im._ensure_aec() is None
    assert disabled_im._condition_echo(pure_echo) is None
    disabled_mixed = disabled_im._condition_echo((pure_echo + voice).astype(np.float32))
    assert disabled_mixed is not None
    assert calls["legacy"] >= 2
    assert disabled_im._aec is None


def test_aec_bypasses_when_no_playback_reference() -> None:
    rng = np.random.default_rng(11)
    mic = (rng.standard_normal(640) * 0.05).astype(np.float32)
    aec = AdaptiveEchoCanceller(sample_rate=SR)
    empty_ref = np.zeros(0, dtype=np.float32)
    estimate = aec.process(mic, empty_ref)
    assert estimate.aec_active is False
    assert np.array_equal(estimate.residual, mic)

    player = _StubPlayer()
    sm = _StubSM(player)
    im = AudioInputManager(AppConfig(), sm, _StubKWS(), _SilentVAD())
    conditioned = im._condition_echo(mic)
    assert conditioned is mic
    assert np.array_equal(conditioned, mic)

    player.playback_reference.append(np.zeros(1024, dtype=np.float32), SR, 1)
    conditioned_silent_ref = im._condition_echo(mic)
    assert np.array_equal(conditioned_silent_ref, mic)


def test_legacy_suppress_playback_echo_contract_unchanged() -> None:
    rng = np.random.default_rng(7)
    ref_sig = (rng.standard_normal(3000) * 0.1).astype(np.float32)
    mic_len, lag = 680, 400
    seg = ref_sig[ref_sig.size - lag - mic_len : ref_sig.size - lag]
    mic_echo = (0.5 * seg).astype(np.float32)
    est = suppress_playback_echo(mic_echo, ref_sig)
    assert est.echo_dominated is True
    assert abs(est.lag_samples - lag) <= 4
    assert abs(est.gain - 0.5) < 0.05
    assert est.residual_rms < est.mic_rms * 0.2

    voice = (rng.standard_normal(mic_len) * 0.35).astype(np.float32)
    mixed = suppress_playback_echo((mic_echo + voice).astype(np.float32), ref_sig)
    assert mixed.echo_dominated is False


class _Snapshot:
    def __init__(self, status: str = "playing") -> None:
        self.status = status
        self.duck = 1.0
        self.current_track = None


class _StubPlayer:
    def __init__(self, status: str = "playing") -> None:
        self.snapshot = _Snapshot(status)
        self.playback_reference = PlaybackReference()
        self.cues: list[str] = []

    def set_duck(self, level: float) -> float:
        self.snapshot.duck = level
        return level

    async def play_cue(self, name: str, **_kwargs: Any) -> None:
        self.cues.append(name)


class _StubASR:
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.calls = 0
        self.texts: list[str] = []

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = SR) -> str:
        self.calls += 1
        return "播放音乐"


class _StubSM:
    def __init__(
        self,
        player: _StubPlayer | None = None,
        *,
        state: str = "PLAYING_MEDIA",
        is_speaking: bool = False,
    ) -> None:
        self.state = state
        self.is_speaking = is_speaking
        self._echo_unlock_at = 0.0
        self.player = player or _StubPlayer()
        self.asr = _StubASR()
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.utterances: list[np.ndarray] = []
        self.barge_ins = 0

    @property
    def is_listening_suppressed(self) -> bool:
        return self.is_speaking or time.monotonic() < self._echo_unlock_at

    async def interrupt_for_barge_in(self) -> None:
        self.barge_ins += 1
        self.player.snapshot.status = "idle"
        self.is_speaking = False

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = SR, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append(pcm)
        return {"route": "fast", "action": "none", "conversation_continue": False}


class _StubKWS:
    is_ready = True

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = SR) -> str | None:
        return None


class _ResidualKWS:
    """Voice detector: fires only when the conditioned chunk is loud enough to be a user."""

    is_ready = True

    def __init__(self, threshold: float = 0.02) -> None:
        self.threshold = threshold
        self.fed: list[np.ndarray] = []
        self.hits = 0

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = SR) -> str | None:
        self.fed.append(np.array(pcm, copy=True))
        if _rms(pcm) >= self.threshold:
            self.hits += 1
            return "白猫白猫"
        return None


class _SilentVAD:
    def reset(self) -> None:
        pass

    def has_speech(self, pcm: np.ndarray) -> bool:
        return pcm is not None and pcm.size > 0 and bool(np.max(np.abs(pcm)) > 0.01)

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        return []

    def flush(self) -> list[np.ndarray]:
        return []


@pytest.mark.asyncio
async def test_music_playback_wake_barge_in_positive_and_negative() -> None:
    cfg = AppConfig()
    sm = _StubSM(state="PLAYING_MEDIA")
    kws = _ResidualKWS(threshold=0.02)
    im = AudioInputManager(cfg, sm, kws, _SilentVAD())
    im.start_continuous_client("c1")

    samples = SR * 3
    ref_full = _music_reference(samples, seed=5, target_rms=0.07)
    delay = int(0.2 * SR)
    echo_full = _echo_from_ref(ref_full, delay_samples=delay, gain=0.5)
    noise = (np.random.default_rng(21).standard_normal(samples) * 0.001).astype(np.float32)
    voice = _normal_voice(samples, seed=9, target_rms=0.05)
    chunk = 512
    ref = sm.player.playback_reference

    negative_chunks = 58
    for index in range(negative_chunks):
        start = index * chunk
        ref.append(ref_full[start : start + chunk], SR, 1)
        mic = (echo_full[start : start + chunk] + noise[start : start + chunk]).astype(np.float32)
        await im.feed_continuous_chunk("c1", mic)

    assert _rms(echo_full[: negative_chunks * chunk]) > kws.threshold
    assert sm.barge_ins == 0
    assert kws.hits == 0
    assert sm.utterances == []
    assert sm.asr.calls == 0
    assert sm.player.snapshot.status == "playing"
    assert sm.state == "PLAYING_MEDIA"

    hit = False
    hit_index = -1
    start_base = negative_chunks * chunk
    for index in range(3):
        start = start_base + index * chunk
        ref.append(ref_full[start : start + chunk], SR, 1)
        mic = (
            echo_full[start : start + chunk]
            + noise[start : start + chunk]
            + voice[start : start + chunk]
        ).astype(np.float32)
        await im.feed_continuous_chunk("c1", mic)
        if sm.barge_ins:
            hit = True
            hit_index = index
            break

    assert hit is True
    assert sm.barge_ins == 1
    assert sm.state == "LISTENING"
    assert im._stream_woken["c1"] is True
    assert any(event == "wake_detected" for event, _ in sm.events)

    # Playback is interrupted: stale reference stays in the fresh window while the
    # user keeps talking / pauses. Residual audio must pass through unchanged, not
    # as "user speech minus stale-gain playback echo".
    conditioned_pairs: list[tuple[np.ndarray, np.ndarray | None]] = []
    original_condition = im._condition_echo

    def _spy_condition(pcm: np.ndarray) -> np.ndarray | None:
        result = original_condition(pcm)
        conditioned_pairs.append(
            (np.array(pcm, copy=True), None if result is None else np.array(result, copy=True))
        )
        return result

    im._condition_echo = _spy_condition  # type: ignore[method-assign]
    assert ref.recent_rms(0.6) > 0.006
    hits_before = kws.hits
    continuation_base = start_base + (hit_index + 1) * chunk
    for offset in range(16):
        chunk_start = continuation_base + offset * chunk
        if offset % 2 == 0:
            probe = voice[chunk_start : chunk_start + chunk]
        else:
            probe = np.zeros(chunk, dtype=np.float32)
        await im.feed_continuous_chunk("c1", np.array(probe, copy=True))

    assert len(conditioned_pairs) == 16
    for chunk_in, chunk_out in conditioned_pairs:
        assert chunk_out is not None
        assert np.allclose(chunk_out, chunk_in, atol=1e-5)
    assert kws.hits == hits_before
    assert sm.barge_ins == 1
    assert sm.utterances == []
    assert sm.asr.calls == 0
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_speaking_playback_echo_never_reaches_asr_or_commands() -> None:
    cfg = AppConfig()
    sm = _StubSM(state="SPEAKING", is_speaking=True)
    sm.player.snapshot.status = "speaking"
    kws = _ResidualKWS(threshold=0.02)
    im = AudioInputManager(cfg, sm, kws, _SilentVAD())
    im.start_continuous_client("c1")

    samples = SR * 3
    ref_full = _music_reference(samples, seed=15, target_rms=0.07)
    echo_full = _echo_from_ref(ref_full, delay_samples=int(0.25 * SR), gain=0.5)
    noise = (np.random.default_rng(31).standard_normal(samples) * 0.001).astype(np.float32)
    chunk = 512
    ref = sm.player.playback_reference

    for index in range(58):
        start = index * chunk
        ref.append(ref_full[start : start + chunk], SR, 1)
        mic = (echo_full[start : start + chunk] + noise[start : start + chunk]).astype(np.float32)
        await im.feed_continuous_chunk("c1", mic)

    assert sm.barge_ins == 0
    assert kws.hits == 0
    assert sm.utterances == []
    assert sm.asr.calls == 0
    assert sm.state == "SPEAKING"
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_all_playback_paths_feed_playback_reference() -> None:
    from app.audio.player import AudioPlayer, NullAudioSink

    player = AudioPlayer(AppConfig(), sink=NullAudioSink())

    await player.play_cue("wake", lead_in_ms=0)
    assert player.playback_reference.recent_samples(5.0).size > 0
    player.playback_reference.clear()

    await player.play_tts_pcm(
        np.full(4000, 0.05, dtype=np.float32), SR, lead_in_ms=0, tail_ms=0
    )
    assert player.playback_reference.recent_samples(5.0).size > 0
    player.playback_reference.clear()

    def _stream() -> Any:
        yield (np.full(2000, 0.05, dtype=np.float32), SR)

    await player.play_tts_stream(_stream(), lead_in_ms=0, tail_ms=0)
    assert player.playback_reference.recent_samples(5.0).size > 0


@pytest.mark.asyncio
async def test_aec_stale_reference_does_not_amplify_silence_after_playback_stops() -> None:
    cfg = AppConfig()
    sm = _StubSM(state="PLAYING_MEDIA")
    kws = _ResidualKWS(threshold=0.02)
    im = AudioInputManager(cfg, sm, kws, _SilentVAD())
    im.start_continuous_client("c1")

    samples = SR * 3
    ref_full = _music_reference(samples, seed=25, target_rms=0.07)
    delay = int(0.2 * SR)
    echo_full = _echo_from_ref(ref_full, delay_samples=delay, gain=0.5)
    noise = (np.random.default_rng(41).standard_normal(samples) * 0.001).astype(np.float32)
    chunk = 512
    ref = sm.player.playback_reference

    play_chunks = 32
    for index in range(play_chunks):
        start = index * chunk
        ref.append(ref_full[start : start + chunk], SR, 1)
        mic = (echo_full[start : start + chunk] + noise[start : start + chunk]).astype(np.float32)
        await im.feed_continuous_chunk("c1", mic)
    assert im._aec is not None and im._aec.is_locked
    assert abs(im._aec._gain) > 0.2

    assert ref.recent_rms(0.6) > 0.006
    silent = np.zeros(chunk, dtype=np.float32)
    for _ in range(12):
        conditioned = im._condition_echo(silent)
        assert conditioned is not None
        assert _rms(conditioned) < 0.015
        assert _rms(conditioned) <= _rms(silent) + 1e-6
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_aec_stale_reference_preserves_user_speech_after_playback_stops() -> None:
    cfg = AppConfig()
    sm = _StubSM(state="LISTENING")
    kws = _ResidualKWS(threshold=0.02)
    im = AudioInputManager(cfg, sm, kws, _SilentVAD())
    im.start_continuous_client("c1")

    samples = SR * 3
    ref_full = _music_reference(samples, seed=35, target_rms=0.07)
    delay = int(0.2 * SR)
    echo_full = _echo_from_ref(ref_full, delay_samples=delay, gain=0.5)
    noise = (np.random.default_rng(51).standard_normal(samples) * 0.001).astype(np.float32)
    chunk = 512
    ref = sm.player.playback_reference

    play_chunks = 32
    for index in range(play_chunks):
        start = index * chunk
        ref.append(ref_full[start : start + chunk], SR, 1)
        mic = (echo_full[start : start + chunk] + noise[start : start + chunk]).astype(np.float32)
        await im.feed_continuous_chunk("c1", mic)
    assert im._aec is not None and im._aec.is_locked

    assert ref.recent_rms(0.6) > 0.006
    voice_full = _normal_voice(samples, seed=19, target_rms=0.05)
    base = play_chunks * chunk
    for offset in range(12):
        start = base + offset * chunk
        voice = voice_full[start : start + chunk]
        conditioned = im._condition_echo(voice)
        assert conditioned is not None
        assert _rms(conditioned) == pytest.approx(_rms(voice), abs=0.005)
        assert _rms(conditioned - voice) < 0.005
        assert im._chunk_has_voice(conditioned) is True
        assert im._chunk_has_voice(conditioned) == im._chunk_has_voice(voice)
    im.stop_continuous_client("c1")


def test_aec_confidence_gate_bypasses_stale_reference_then_releases_lock() -> None:
    samples = SR * 3
    ref = _music_reference(samples, seed=61, target_rms=0.1)
    delay = int(0.2 * SR)
    echo = _echo_from_ref(ref, delay_samples=delay, gain=0.5)
    noise = (np.random.default_rng(62).standard_normal(samples) * 0.0025).astype(np.float32)
    mic = (echo + noise).astype(np.float32)
    aec = AdaptiveEchoCanceller(
        sample_rate=SR,
        filter_taps=512,
        max_delay_sec=0.45,
        step_size=0.35,
        low_confidence_reset_blocks=4,
    )
    chunk = 512
    locked = False
    for start in range(0, SR, chunk):
        end = start + chunk
        estimate = aec.process(mic[start:end], ref[max(0, end - SR) : end])
        if estimate.aec_active and abs(estimate.gain) > 0.2:
            locked = True
    assert locked is True
    assert aec.is_locked is True
    assert abs(aec._gain) > 0.2

    silent = np.zeros(chunk, dtype=np.float32)
    stale_ref = ref[:SR]
    voice = _normal_voice(SR, seed=63, target_rms=0.05)[:chunk]
    for index in range(4):
        probe = silent if index % 2 == 0 else voice
        estimate = aec.process(probe, stale_ref)
        assert estimate.aec_active is False
        assert estimate.low_confidence is True
        assert np.array_equal(estimate.residual, probe)
    assert aec.is_locked is False

    for index in range(4):
        probe = voice if index % 2 == 0 else silent
        estimate = aec.process(probe, stale_ref)
        assert estimate.aec_active is False
        assert np.array_equal(estimate.residual, probe)
