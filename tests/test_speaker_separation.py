"""Verify per-segment speaker attribution prevents cross-speaker concatenation."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest

from app.ai.voiceprint import VoiceprintEngine, identify_segment
from app.audio.input_manager import AudioInputManager
from app.config import AppConfig


class _ToneProvider:
    """Deterministic fake voiceprint provider mapping tone frequency to a fixed embedding."""

    is_ready = True
    detail = "fake-tone-provider"
    _VECTORS = {
        220.0: np.array([1.0, 0.0, 0.0], dtype=np.float32),
        440.0: np.array([0.4, 0.916515, 0.0], dtype=np.float32),
        660.0: np.array([0.0, 0.0, 1.0], dtype=np.float32),
    }

    def embed(self, pcm: np.ndarray) -> np.ndarray | None:
        arr = np.asarray(pcm, dtype=np.float32).ravel()
        if arr.size == 0:
            return None
        windowed = arr * np.hanning(arr.size).astype(np.float32)
        spec = np.abs(np.fft.rfft(windowed))
        peak = float(np.fft.rfftfreq(arr.size, 1.0 / 16000.0)[int(np.argmax(spec))])
        nearest = min(self._VECTORS, key=lambda freq: abs(peak - freq))
        return self._VECTORS[nearest].copy()


def _tone(
    freq: float,
    seconds: float = 0.72,
    amplitude: float = 0.2,
    sr: int = 16000,
    *,
    clip: bool = False,
) -> np.ndarray:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False, dtype=np.float32)
    wave = amplitude * np.sin(2 * np.pi * freq * t)
    if clip:
        wave = np.clip(wave, -1.0, 1.0)
    return wave.astype(np.float32)


class _FakeSnapshot:
    status = "idle"
    duck = 1.0
    current_track = None


class _FakePlayer:
    def __init__(self) -> None:
        self.snapshot = _FakeSnapshot()
        self.playback_reference = None
        self.cues: list[str] = []

    def set_duck(self, level: float) -> float:
        self.snapshot.duck = level
        return level

    async def play_cue(self, kind: str) -> None:
        self.cues.append(kind)


class _FakeKWS:
    is_ready = True

    def __init__(self, hit: str | None = None) -> None:
        self.hit = hit

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = 16000) -> str | None:
        return self.hit


class _FakeVAD:
    def __init__(self) -> None:
        self.segments: list[np.ndarray] = []

    def reset(self) -> None:
        pass

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        if self.segments:
            return [self.segments.pop(0)]
        return []

    def flush(self) -> list[np.ndarray]:
        if self.segments:
            return [self.segments.pop(0)]
        return []


class _FakeSM:
    def __init__(self, *, repo: Any = None) -> None:
        self.state = "IDLE"
        self.is_speaking = False
        self._echo_unlock_at = 0.0
        self._active_turn_has_tool_calls = False
        self.player = _FakePlayer()
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.utterances: list[dict[str, Any]] = []
        self.repo = repo

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = 16000, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append(
            {"pcm": np.array(pcm, copy=True), "sample_rate": sample_rate, "source": source}
        )
        return {"route": "llm", "reply": "好的", "conversation_continue": True}


class _FakeRepo:
    def __init__(self, profiles: list[dict[str, Any]]) -> None:
        self.profiles = profiles

    async def list_speakers(self) -> list[dict[str, Any]]:
        return list(self.profiles)


def _manager(
    sm: _FakeSM,
    vad: _FakeVAD,
    *,
    gap_ms: int = 100,
    configure: Any = None,
    voiceprint_engine: Any = None,
) -> AudioInputManager:
    cfg = AppConfig()
    cfg.companion.continuous_conversation_enabled = True
    cfg.companion.utterance_merge_gap_ms = gap_ms
    cfg.companion.utterance_semantic_endpoint_enabled = False
    cfg.companion.utterance_late_merge_sec = 0.0
    if configure is not None:
        configure(cfg)
    engine = voiceprint_engine or VoiceprintEngine(cfg, provider=_ToneProvider())
    return AudioInputManager(  # type: ignore[arg-type]
        cfg, sm, _FakeKWS(), vad, voiceprint_engine=engine
    )


async def _arm(im: AudioInputManager, client_id: str = "c1") -> None:
    im.start_continuous_client(client_id)
    await im._arm_conversation(client_id, via="wake")


async def _feed_segment(
    im: AudioInputManager, vad: _FakeVAD, segment: np.ndarray, client_id: str = "c1"
) -> None:
    vad.segments.append(segment)
    await im.feed_continuous_chunk(client_id, np.full(682, 0.05, dtype=np.float32))


async def _wait_utterances(sm: _FakeSM, count: int, timeout: float = 1.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while len(sm.utterances) < count and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_same_speaker_segments_merge_with_attribution_enabled(caplog):
    caplog.set_level(logging.INFO)
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=120)
    await _arm(im)
    seg1 = _tone(220.0, 0.72)
    seg2 = _tone(220.0, 0.72)

    await _feed_segment(im, vad, seg1)
    await asyncio.sleep(0.02)
    assert sm.utterances == []
    await _feed_segment(im, vad, seg2)
    await _wait_utterances(sm, 1)

    assert len(sm.utterances) == 1
    merged = sm.utterances[0]["pcm"]
    assert merged.size == seg1.size + seg2.size
    assert np.allclose(merged[: seg1.size], seg1)
    assert np.allclose(merged[seg1.size :], seg2)
    assert im._stream_owners.get("c1") == "cluster:1"
    assert any("[SPEAKER][SEG]" in rec.message for rec in caplog.records)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_different_speakers_are_not_concatenated_and_owner_keeps_turn(caplog):
    caplog.set_level(logging.INFO)
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=120)
    await _arm(im)
    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)

    await _feed_segment(im, vad, seg_a)
    await asyncio.sleep(0.02)
    assert sm.utterances == []
    await _feed_segment(im, vad, seg_b)
    await _wait_utterances(sm, 1)
    await asyncio.sleep(0.15)

    assert len(sm.utterances) == 1
    committed = sm.utterances[0]["pcm"]
    assert committed.size == seg_a.size
    assert np.allclose(committed, seg_a)
    assert any("reason=non_owner" in rec.message for rec in caplog.records)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_different_speakers_become_separate_turns_when_discard_disabled():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(
        sm,
        vad,
        gap_ms=80,
        configure=lambda cfg: setattr(cfg.speaker, "discard_non_owner_segments", False),
    )
    await _arm(im)
    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)

    await _feed_segment(im, vad, seg_a)
    await asyncio.sleep(0.02)
    await _feed_segment(im, vad, seg_b)
    await _wait_utterances(sm, 2)

    assert len(sm.utterances) == 2
    first = sm.utterances[0]["pcm"]
    second = sm.utterances[1]["pcm"]
    assert first.size == seg_a.size
    assert second.size == seg_b.size
    assert np.allclose(first, seg_a)
    assert np.allclose(second, seg_b)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_enrolled_owner_voiceprint_drops_interrupting_speaker():
    profile = {
        "id": 1,
        "name": "妈妈",
        "role": "adult_female",
        "embedding": np.array([1.0, 0.0, 0.0], dtype=np.float32),
    }
    sm = _FakeSM(repo=_FakeRepo([profile]))
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=120)
    await _arm(im)
    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)

    await _feed_segment(im, vad, seg_a)
    await asyncio.sleep(0.02)
    await _feed_segment(im, vad, seg_b)
    await _wait_utterances(sm, 1)
    await asyncio.sleep(0.15)

    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg_a.size
    assert np.allclose(sm.utterances[0]["pcm"], seg_a)
    assert im._stream_owners.get("c1") == "speaker:1"
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_explicit_wake_switches_owner_to_next_speaker():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=100)
    await _arm(im)
    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)

    await _feed_segment(im, vad, seg_a)
    assert im._stream_owners.get("c1") == "cluster:1"
    await im._handle_wake_detected("c1", "白猫白猫")
    assert im._stream_owners.get("c1") is None

    await _feed_segment(im, vad, seg_b)
    await _wait_utterances(sm, 1)
    assert im._stream_owners.get("c1") == "cluster:1"
    assert np.allclose(sm.utterances[0]["pcm"], seg_b)

    await _feed_segment(im, vad, seg_a)
    await asyncio.sleep(0.15)
    assert len(sm.utterances) == 1
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_overlap_segment_is_dropped_while_owner_segments_are_kept(caplog):
    caplog.set_level(logging.INFO)
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=140)
    await _arm(im)
    seg_a1 = _tone(220.0, 0.72)
    overlap = _tone(660.0, 0.72, amplitude=1.5, clip=True)
    seg_a2 = _tone(220.0, 0.72)

    await _feed_segment(im, vad, seg_a1)
    await asyncio.sleep(0.02)
    await _feed_segment(im, vad, overlap)
    await asyncio.sleep(0.05)
    assert sm.utterances == []
    await _feed_segment(im, vad, seg_a2)
    await _wait_utterances(sm, 1)

    assert len(sm.utterances) == 1
    committed = sm.utterances[0]["pcm"]
    assert committed.size == seg_a1.size + seg_a2.size
    assert np.allclose(committed[: seg_a1.size], seg_a1)
    assert np.allclose(committed[seg_a1.size :], seg_a2)
    assert any("reason=overlap" in rec.message for rec in caplog.records)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_no_profiles_embedding_difference_splits_speakers_and_threshold_applies():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(
        sm,
        vad,
        gap_ms=80,
        configure=lambda cfg: setattr(cfg.speaker, "discard_non_owner_segments", False),
    )
    await _arm(im)
    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)

    await _feed_segment(im, vad, seg_a)
    await asyncio.sleep(0.02)
    await _feed_segment(im, vad, seg_b)
    await _wait_utterances(sm, 2)
    assert len(sm.utterances) == 2
    assert sm.utterances[0]["pcm"].size == seg_a.size
    assert sm.utterances[1]["pcm"].size == seg_b.size
    assert set(im._speaker_caches["c1"].keys()) >= {"cluster:1", "cluster:2"}
    im.stop_continuous_client("c1")

    low_threshold_sm = _FakeSM()
    low_threshold_vad = _FakeVAD()
    low_im = _manager(
        low_threshold_sm,
        low_threshold_vad,
        gap_ms=120,
        configure=lambda cfg: (
            setattr(cfg.speaker, "discard_non_owner_segments", False),
            setattr(cfg.speaker, "speaker_change_threshold", 0.30),
        ),
    )
    await _arm(low_im)
    await _feed_segment(low_im, low_threshold_vad, seg_a)
    await asyncio.sleep(0.02)
    await _feed_segment(low_im, low_threshold_vad, seg_b)
    await _wait_utterances(low_threshold_sm, 1)
    await asyncio.sleep(0.1)
    assert len(low_threshold_sm.utterances) == 1
    assert low_threshold_sm.utterances[0]["pcm"].size == seg_a.size + seg_b.size
    low_im.stop_continuous_client("c1")


class _NullFor660Provider(_ToneProvider):
    def embed(self, pcm: np.ndarray) -> np.ndarray | None:
        arr = np.asarray(pcm, dtype=np.float32).ravel()
        if arr.size == 0:
            return None
        windowed = arr * np.hanning(arr.size).astype(np.float32)
        spec = np.abs(np.fft.rfft(windowed))
        peak = float(np.fft.rfftfreq(arr.size, 1.0 / 16000.0)[int(np.argmax(spec))])
        if abs(peak - 660.0) <= 40.0:
            return None
        return super().embed(pcm)


@pytest.mark.asyncio
async def test_low_confidence_segment_without_embedding_is_dropped(caplog):
    caplog.set_level(logging.INFO)
    cfg = AppConfig()
    engine = VoiceprintEngine(cfg, provider=_NullFor660Provider())
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=140, voiceprint_engine=engine)
    await _arm(im)
    seg_a1 = _tone(220.0, 0.72)
    noisy = _tone(660.0, 0.72)
    seg_a2 = _tone(220.0, 0.72)

    await _feed_segment(im, vad, seg_a1)
    await asyncio.sleep(0.02)
    await _feed_segment(im, vad, noisy)
    await asyncio.sleep(0.05)
    assert sm.utterances == []
    await _feed_segment(im, vad, seg_a2)
    await _wait_utterances(sm, 1)

    assert len(sm.utterances) == 1
    committed = sm.utterances[0]["pcm"]
    assert committed.size == seg_a1.size + seg_a2.size
    assert np.allclose(committed[: seg_a1.size], seg_a1)
    assert np.allclose(committed[seg_a1.size :], seg_a2)
    assert any("reason=low_confidence" in rec.message for rec in caplog.records)
    im.stop_continuous_client("c1")


class _BlockingFakeSM(_FakeSM):
    """Fake state machine that holds the first turn in THINKING until cancelled."""

    def __init__(self, *, repo: Any = None) -> None:
        super().__init__(repo=repo)
        self.cancelled = 0
        self.first_started = asyncio.Event()
        self.block_first = True

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = 16000, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append(
            {"pcm": np.array(pcm, copy=True), "sample_rate": sample_rate, "source": source}
        )
        if self.block_first:
            self.block_first = False
            self.state = "THINKING"
            self.first_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        return {"route": "llm", "reply": "好的", "conversation_continue": True}


@pytest.mark.asyncio
async def test_short_unattributed_segment_never_joins_owner_turn(caplog):
    """B-1: a too_short segment with no attributed buffer must not be absorbed by the owner."""
    caplog.set_level(logging.INFO)
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=100)
    await _arm(im)
    seg_a1 = _tone(220.0, 0.72)
    seg_b_short = _tone(440.0, 0.35)
    seg_a2 = _tone(220.0, 0.72)

    await _feed_segment(im, vad, seg_a1)
    await _wait_utterances(sm, 1)
    assert im._stream_owners.get("c1") == "cluster:1"
    assert len(sm.utterances) == 1

    await _feed_segment(im, vad, seg_b_short)
    await asyncio.sleep(0.15)
    assert len(sm.utterances) == 1
    assert im._merge_speakers.get("c1") is None

    await _feed_segment(im, vad, seg_a2)
    await _wait_utterances(sm, 2)
    await asyncio.sleep(0.1)

    assert len(sm.utterances) == 2
    committed = sm.utterances[1]["pcm"]
    assert committed.size == seg_a2.size
    assert np.allclose(committed, seg_a2)
    assert any("reason=unattributed_short" in rec.message for rec in caplog.records)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_short_unattributed_segment_during_thinking_does_not_restart_owner_turn(caplog):
    """B-2: a too_short interjection must not be late-merged into the owner's in-flight turn."""
    caplog.set_level(logging.INFO)
    sm = _BlockingFakeSM()
    vad = _FakeVAD()
    im = _manager(
        sm,
        vad,
        gap_ms=20,
        configure=lambda cfg: setattr(cfg.companion, "utterance_late_merge_sec", 4.0),
    )
    await _arm(im)
    seg_a = _tone(220.0, 0.72)
    seg_b_short = _tone(440.0, 0.35)

    await _feed_segment(im, vad, seg_a)
    await asyncio.wait_for(sm.first_started.wait(), timeout=1.0)
    assert sm.state == "THINKING"

    await _feed_segment(im, vad, seg_b_short)
    await asyncio.sleep(0.1)

    assert sm.cancelled == 0
    assert len(sm.utterances) == 1
    assert np.allclose(sm.utterances[0]["pcm"], seg_a)
    assert any("reason=unattributed_short" in rec.message for rec in caplog.records)

    for task in list(im._stream_turn_tasks.get("c1", set())):
        task.cancel()
    await asyncio.gather(*im._stream_turn_tasks.get("c1", set()), return_exceptions=True)
    im.stop_continuous_client("c1")


def test_identify_segment_short_segments_return_unknown_low_confidence():
    cfg = AppConfig()
    engine = VoiceprintEngine(cfg, provider=_ToneProvider())
    cache: dict[str, Any] = {}
    short = _tone(220.0, 0.25)
    result = identify_segment(short, 16000, engine=engine, profiles=None, cache=cache)
    assert result.speaker_key == ""
    assert result.is_low_confidence is True
    assert result.is_overlap is False
    assert result.reason == "too_short"
    assert cache == {}


def test_identify_segment_marks_overlap_and_respects_change_threshold():
    cfg = AppConfig()
    engine = VoiceprintEngine(cfg, provider=_ToneProvider())
    cache: dict[str, Any] = {}
    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)
    first = identify_segment(seg_a, 16000, engine=engine, cache=cache)
    assert first.speaker_key == "cluster:1"
    assert first.reason == "new_speaker"

    same = identify_segment(seg_a, 16000, engine=engine, cache=cache)
    assert same.speaker_key == "cluster:1"
    assert same.reason == "same_speaker"

    split = identify_segment(seg_b, 16000, engine=engine, cache=cache)
    assert split.speaker_key == "cluster:2"
    assert split.reason == "speaker_change"

    merged_by_threshold = identify_segment(
        seg_b,
        16000,
        engine=engine,
        cache={"cluster:1": np.array([1.0, 0.0, 0.0])},
        change_threshold=0.30,
    )
    assert merged_by_threshold.speaker_key == "cluster:1"
    assert merged_by_threshold.reason == "same_speaker"

    overlap_cache = {"cluster:1": np.array([1.0, 0.0, 0.0])}
    overlap = identify_segment(
        _tone(660.0, 0.72, amplitude=1.5, clip=True),
        16000,
        engine=engine,
        cache=overlap_cache,
    )
    assert overlap.is_overlap is True
    assert overlap.is_low_confidence is True
    assert overlap.reason == "overlap_low_similarity"
    assert overlap.speaker_key == ""
