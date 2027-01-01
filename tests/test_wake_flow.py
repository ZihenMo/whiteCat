"""Verify hands-free wake keyword variants, immediate UI events, and ASR fallback detection."""

from __future__ import annotations

import time
from typing import Any

import numpy as np
import pytest

from app.ai.wake_vad import build_kws_keywords_lines, transcript_matches_wake_word
from app.audio.input_manager import AudioInputManager
from app.config import AppConfig


def test_build_kws_keywords_lines_accepts_doubled_and_short_variants():
    lines = build_kws_keywords_lines("白猫白猫")
    labels = [line.split("@", 1)[1] for line in lines]
    assert labels == ["白猫白猫", "白猫", "小白猫"]
    assert all("@" in line and line.split("@", 1)[0].strip() for line in lines)


def test_transcript_matches_wake_word_handles_punctuation_and_variants():
    assert transcript_matches_wake_word("白猫白猫", "白猫白猫") is True
    assert transcript_matches_wake_word("白猫，白猫。", "白猫白猫") is True
    assert transcript_matches_wake_word("小白猫 今天天气怎么样", "白猫白猫") is True
    assert transcript_matches_wake_word("白猫", "白猫白猫") is True
    assert transcript_matches_wake_word("今天天气怎么样", "白猫白猫") is False
    assert transcript_matches_wake_word("", "白猫白猫") is False


class _FakePlayer:
    def __init__(self, timeline: list[str]) -> None:
        self.timeline = timeline

    async def interrupt(self) -> None:
        self.timeline.append("interrupt")

    async def play_cue(self, name: str) -> None:
        self.timeline.append(f"cue:{name}")


class _FakeStateMachine:
    def __init__(self, timeline: list[str], *, asr_text: str = "") -> None:
        self.timeline = timeline
        self.state = "IDLE"
        self.is_speaking = False
        self._echo_unlock_at = 0.0
        self.player = _FakePlayer(timeline)
        self.asr = _FakeASR(asr_text)

    @property
    def is_listening_suppressed(self) -> bool:
        return self.is_speaking or time.monotonic() < self._echo_unlock_at

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.timeline.append(f"emit:{event}:{data.get('keyword', '')}")

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state
        self.timeline.append(f"state:{state}")


class _FakeASR:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls += 1
        return self.text


class _FakeKWS:
    def __init__(self, hit: str | None) -> None:
        self.hit = hit
        self.is_ready = True

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = 16000) -> str | None:
        return self.hit


class _FakeVAD:
    def __init__(self, segments: list[np.ndarray] | None = None) -> None:
        self.segments = segments or []
        self.reset_count = 0
        self.feed_calls = 0

    def reset(self) -> None:
        self.reset_count += 1

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        self.feed_calls += 1
        return self.segments


@pytest.mark.asyncio
async def test_kws_wake_emits_ui_events_before_playing_chime():
    timeline: list[str] = []
    sm = _FakeStateMachine(timeline)
    kws = _FakeKWS("白猫白猫")
    vad = _FakeVAD()
    im = AudioInputManager(AppConfig(), sm, kws, vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))

    assert im._stream_woken["c1"] is True
    assert sm.state == "LISTENING"
    assert sm.is_speaking is False
    assert sm._echo_unlock_at > time.monotonic() - 1.0
    assert timeline.index("emit:wake_detected:白猫白猫") < timeline.index("state:LISTENING")
    assert timeline.index("state:LISTENING") < timeline.index("cue:wake")
    assert vad.reset_count >= 2


@pytest.mark.asyncio
async def test_continued_conversation_plays_listening_cue_after_reply():
    timeline: list[str] = []
    sm = _FakeStateMachine(timeline)
    im = AudioInputManager(AppConfig(), sm, _FakeKWS(None), _FakeVAD())  # type: ignore[arg-type]
    im.start_continuous_client("c1")

    await im._after_turn_result(
        "c1",
        {"route": "llm", "reply": "好的", "conversation_continue": True},
        via="wake",
        from_stream=True,
    )
    assert sm.state == "LISTENING"
    assert "cue:listen" in timeline
    assert sm.is_speaking is False

    await im._end_conversation(reason="test_cleanup", set_idle=True)
    im.stop_continuous_client("c1")


def test_listen_cue_is_distinct_audible_chime():
    from app.audio.chimes import generate_cue

    pcm, sr = generate_cue("listen")
    assert sr == 22050
    assert pcm.size > int(sr * 0.2)
    assert float(np.max(np.abs(pcm))) > 0.05


@pytest.mark.asyncio
async def test_asr_wake_fallback_recovers_phrase_missed_by_kws():
    timeline: list[str] = []
    sm = _FakeStateMachine(timeline, asr_text="白猫白猫。")
    kws = _FakeKWS(None)
    vad = _FakeVAD([np.full(8000, 0.05, dtype=np.float32)])
    im = AudioInputManager(AppConfig(), sm, kws, vad)  # type: ignore[arg-type]
    im.start_continuous_client("c2")

    await im.feed_continuous_chunk("c2", np.full(682, 0.05, dtype=np.float32))

    assert sm.asr.calls == 1
    assert im._stream_woken["c2"] is True
    assert sm.state == "LISTENING"
    assert "emit:wake_detected:白猫白猫" in timeline
    assert "cue:wake" in timeline


@pytest.mark.asyncio
async def test_stale_stream_client_chunks_are_ignored():
    timeline: list[str] = []
    sm = _FakeStateMachine(timeline)
    kws = _FakeKWS("白猫")
    vad = _FakeVAD()
    im = AudioInputManager(AppConfig(), sm, kws, vad)  # type: ignore[arg-type]
    im.start_continuous_client("current")
    im.start_continuous_client("newer")

    await im.feed_continuous_chunk("current", np.full(682, 0.05, dtype=np.float32))

    assert im._stream_woken.get("current") is False
    assert im._stream_woken.get("newer") is False
    assert sm.state == "IDLE"
    assert timeline == []


@pytest.mark.asyncio
async def test_asr_wake_fallback_ignores_ordinary_speech():
    timeline: list[str] = []
    sm = _FakeStateMachine(timeline, asr_text="今天天气怎么样")
    kws = _FakeKWS(None)
    vad = _FakeVAD([np.full(8000, 0.05, dtype=np.float32)])
    im = AudioInputManager(AppConfig(), sm, kws, vad)  # type: ignore[arg-type]
    im.start_continuous_client("c3")

    await im.feed_continuous_chunk("c3", np.full(682, 0.05, dtype=np.float32))

    assert sm.asr.calls == 1
    assert im._stream_woken.get("c3") is False
    assert sm.state == "IDLE"
    assert timeline == []
