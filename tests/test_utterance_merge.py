"""Verify fragmented stream utterances are merged before being dispatched as separate turns."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest

from app.audio.input_manager import AudioInputManager
from app.config import AppConfig, load_config


class _FakeSnapshot:
    status = "idle"
    duck = 1.0
    current_track = None


class _FakePlayer:
    def __init__(self) -> None:
        self.snapshot = _FakeSnapshot()
        self.playback_reference = None

    def set_duck(self, level: float) -> float:
        self.snapshot.duck = level
        return level


class _FakeKWS:
    is_ready = True

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = 16000) -> str | None:
        return None


class _FakeVAD:
    def __init__(self) -> None:
        self.segments: list[np.ndarray] = []
        self.feed_calls = 0

    def reset(self) -> None:
        pass

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        self.feed_calls += 1
        if self.segments:
            return [self.segments.pop(0)]
        return []

    def flush(self) -> list[np.ndarray]:
        if self.segments:
            return [self.segments.pop(0)]
        return []


class _FakeSM:
    def __init__(self, *, block_first: bool = False) -> None:
        self.state = "IDLE"
        self.is_speaking = False
        self._echo_unlock_at = 0.0
        self._active_turn_has_tool_calls = False
        self.player = _FakePlayer()
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.utterances: list[dict[str, Any]] = []
        self.block_first = block_first
        self.cancelled = 0
        self.first_started = asyncio.Event()

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = 16000, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append({"pcm": pcm, "sample_rate": sample_rate, "source": source})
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


class _FakeTurnDetector:
    def __init__(self, probs: list[float | None]) -> None:
        self.probs = list(probs)
        self.is_ready = True
        self.detail = "fake"
        self.audios: list[np.ndarray] = []

    def predict_complete(self, pcm: np.ndarray) -> float | None:
        self.audios.append(np.array(pcm, copy=True))
        if self.probs:
            return self.probs.pop(0)
        return 0.0


def _manager(
    sm: _FakeSM,
    vad: _FakeVAD,
    *,
    gap_ms: int | None = 60,
    late_sec: float = 0.0,
    semantic: bool = False,
    turn_detector: Any | None = None,
    incomplete_wait_ms: int | None = 600,
) -> AudioInputManager:
    cfg = AppConfig()
    cfg.companion.continuous_conversation_enabled = True
    cfg.companion.continuous_conversation_timeout_sec = 60
    if gap_ms is not None:
        cfg.companion.utterance_merge_gap_ms = gap_ms
    cfg.companion.utterance_late_merge_sec = late_sec
    cfg.companion.utterance_semantic_endpoint_enabled = semantic
    if incomplete_wait_ms is not None:
        cfg.companion.utterance_semantic_incomplete_wait_ms = incomplete_wait_ms
    return AudioInputManager(cfg, sm, _FakeKWS(), vad, turn_detector=turn_detector)  # type: ignore[arg-type]


async def _arm(im: AudioInputManager) -> None:
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="wake")


@pytest.mark.asyncio
async def test_nearby_vad_segments_are_merged_into_one_utterance():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=60)
    await _arm(im)
    seg1 = np.full(3200, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)
    vad.segments.extend([seg1, seg2])

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.015)
    assert sm.utterances == []
    await asyncio.sleep(0.09)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg1.size + seg2.size
    assert np.allclose(sm.utterances[0]["pcm"][: seg1.size], seg1)
    assert np.allclose(sm.utterances[0]["pcm"][seg1.size :], seg2)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_separate_sentences_after_merge_window_stay_separate_turns():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=30)
    await _arm(im)
    seg1 = np.full(2400, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)

    vad.segments.append(seg1)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.07)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg1.size

    vad.segments.append(seg2)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.07)
    assert len(sm.utterances) == 2
    assert sm.utterances[1]["pcm"].size == seg2.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_voice_energy_extends_pending_merge_window():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=120)
    await _arm(im)
    vad.segments.append(np.full(1600, 0.05, dtype=np.float32))

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.06)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.07)
    # Past the original 120ms deadline but still inside the reset window.
    assert sm.utterances == []
    await asyncio.sleep(0.08)
    assert len(sm.utterances) == 1
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_supplement_during_thinking_cancels_and_merges_audio():
    sm = _FakeSM(block_first=True)
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=20, late_sec=3.0)
    await _arm(im)
    seg1 = np.full(3200, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)

    vad.segments.append(seg1)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.wait_for(sm.first_started.wait(), timeout=1.0)
    assert sm.state == "THINKING"

    vad.segments.append(seg2)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.08)
    assert sm.cancelled == 1
    assert len(sm.utterances) == 2
    combined = sm.utterances[-1]["pcm"]
    assert combined.size == seg1.size + seg2.size
    assert np.allclose(combined[: seg1.size], seg1)
    assert np.allclose(combined[seg1.size :], seg2)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_supplement_during_thinking_does_not_merge_after_tool_call():
    sm = _FakeSM(block_first=True)
    sm._active_turn_has_tool_calls = True
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=20, late_sec=3.0)
    await _arm(im)
    seg1 = np.full(3200, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)

    vad.segments.append(seg1)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.wait_for(sm.first_started.wait(), timeout=1.0)

    vad.segments.append(seg2)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.08)
    assert sm.cancelled == 0
    assert len(sm.utterances) == 2
    assert sm.utterances[-1]["pcm"].size == seg2.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_semantic_endpoint_complete_dispatches_without_waiting_gap():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([0.92])
    im = _manager(sm, vad, gap_ms=None, semantic=True, turn_detector=detector, incomplete_wait_ms=None)
    await _arm(im)
    seg = np.full(3200, 0.05, dtype=np.float32)
    vad.segments.append(seg)

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(50):
        if sm.utterances:
            break
        await asyncio.sleep(0.01)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg.size
    assert detector.audios[0].size == seg.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_semantic_incomplete_waits_and_merges_continuation():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([0.18, 0.91])
    im = _manager(
        sm,
        vad,
        gap_ms=None,
        semantic=True,
        turn_detector=detector,
        incomplete_wait_ms=None,
    )
    await _arm(im)
    seg1 = np.full(3200, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)

    vad.segments.append(seg1)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.08)
    assert sm.utterances == []

    vad.segments.append(seg2)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(50):
        if sm.utterances:
            break
        await asyncio.sleep(0.01)
    assert len(sm.utterances) == 1
    combined = sm.utterances[0]["pcm"]
    assert combined.size == seg1.size + seg2.size
    assert len(detector.audios) >= 2
    assert detector.audios[-1].size == seg1.size + seg2.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_semantic_incomplete_flushes_after_wait_timeout():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([0.10])
    im = _manager(
        sm,
        vad,
        gap_ms=None,
        semantic=True,
        turn_detector=detector,
        incomplete_wait_ms=100,
    )
    await _arm(im)
    seg = np.full(3200, 0.05, dtype=np.float32)
    vad.segments.append(seg)

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.04)
    assert sm.utterances == []
    for _ in range(40):
        if sm.utterances:
            break
        await asyncio.sleep(0.01)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_semantic_detector_failure_falls_back_to_gap_wait():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([None])
    im = _manager(sm, vad, gap_ms=100, semantic=True, turn_detector=detector)
    await _arm(im)
    seg = np.full(3200, 0.05, dtype=np.float32)
    vad.segments.append(seg)

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.03)
    assert sm.utterances == []
    for _ in range(40):
        if sm.utterances:
            break
        await asyncio.sleep(0.01)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg.size
    assert im._semantic_ready() is False
    im.stop_continuous_client("c1")


def test_default_endpoint_config_values_and_legacy_yaml(tmp_path: Path):
    cfg = AppConfig()
    assert cfg.companion.utterance_min_silence_ms == 350
    assert cfg.companion.utterance_merge_gap_ms == 400
    assert cfg.companion.utterance_semantic_incomplete_wait_ms == 600

    legacy = tmp_path / "config.yaml"
    legacy.write_text("companion:\n  role_name: 白猫\n", encoding="utf-8")
    loaded = load_config(legacy)
    assert loaded.companion.utterance_min_silence_ms == 350
    assert loaded.companion.utterance_merge_gap_ms == 400
    assert loaded.companion.utterance_semantic_incomplete_wait_ms == 600


@pytest.mark.asyncio
async def test_semantic_complete_commits_immediately_without_gap_or_incomplete_wait():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([0.88])
    im = _manager(
        sm,
        vad,
        gap_ms=None,
        semantic=True,
        turn_detector=detector,
        incomplete_wait_ms=None,
    )
    assert im._merge_gap_sec() == pytest.approx(0.4)
    assert im._semantic_incomplete_wait_sec() == pytest.approx(0.6)
    await _arm(im)
    seg = np.full(3200, 0.05, dtype=np.float32)
    vad.segments.append(seg)

    t0 = time.monotonic()
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(100):
        if sm.utterances:
            break
        await asyncio.sleep(0.005)
    elapsed = time.monotonic() - t0

    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg.size
    assert detector.audios[0].size == seg.size
    assert elapsed < 0.3
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_default_merge_gap_is_single_wait_and_merges_nearby_segments():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _manager(sm, vad, gap_ms=None, semantic=False, incomplete_wait_ms=None)
    assert im._merge_gap_sec() == pytest.approx(0.4)
    await _arm(im)
    seg1 = np.full(3200, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)
    vad.segments.append(seg1)

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.15)
    vad.segments.append(seg2)
    t_voice_end = time.monotonic()
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(300):
        if sm.utterances:
            break
        await asyncio.sleep(0.005)
    elapsed = time.monotonic() - t_voice_end

    assert len(sm.utterances) == 1
    combined = sm.utterances[0]["pcm"]
    assert combined.size == seg1.size + seg2.size
    assert 0.3 <= elapsed < 0.7

    seg3 = np.full(1600, 0.03, dtype=np.float32)
    vad.segments.append(seg3)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(300):
        if len(sm.utterances) == 2:
            break
        await asyncio.sleep(0.005)
    assert len(sm.utterances) == 2
    assert sm.utterances[1]["pcm"].size == seg3.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_semantic_incomplete_default_window_merges_continuation():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([0.15, 0.92])
    im = _manager(
        sm,
        vad,
        gap_ms=None,
        semantic=True,
        turn_detector=detector,
        incomplete_wait_ms=None,
    )
    assert im._semantic_incomplete_wait_sec() == pytest.approx(0.6)
    await _arm(im)
    seg1 = np.full(3200, 0.05, dtype=np.float32)
    seg2 = np.full(1600, 0.04, dtype=np.float32)

    vad.segments.append(seg1)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.12)
    assert sm.utterances == []

    vad.segments.append(seg2)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(100):
        if sm.utterances:
            break
        await asyncio.sleep(0.005)
    assert len(sm.utterances) == 1
    combined = sm.utterances[0]["pcm"]
    assert combined.size == seg1.size + seg2.size
    assert detector.audios[-1].size == combined.size
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_semantic_incomplete_default_wait_flushes_on_timeout():
    sm = _FakeSM()
    vad = _FakeVAD()
    detector = _FakeTurnDetector([0.08])
    im = _manager(
        sm,
        vad,
        gap_ms=None,
        semantic=True,
        turn_detector=detector,
        incomplete_wait_ms=None,
    )
    await _arm(im)
    seg = np.full(3200, 0.05, dtype=np.float32)
    vad.segments.append(seg)

    t0 = time.monotonic()
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.2)
    assert sm.utterances == []
    for _ in range(300):
        if sm.utterances:
            break
        await asyncio.sleep(0.005)
    elapsed = time.monotonic() - t0

    assert len(sm.utterances) == 1
    assert sm.utterances[0]["pcm"].size == seg.size
    assert 0.45 <= elapsed < 0.95
    im.stop_continuous_client("c1")
