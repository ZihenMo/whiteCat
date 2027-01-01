"""Verify hands-free wake keyword variants, immediate UI events, and ASR fallback detection."""

# ruff: noqa: E402

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import asyncio
import time
from typing import Any

import numpy as np
import pytest

from app.ai.wake_vad import VadEngine, build_kws_keywords_lines, transcript_matches_wake_word
from app.audio.echo_gate import PlaybackReference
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


def test_close_cue_is_distinct_descending_short_chime():
    from app.audio.chimes import generate_cue

    def _dominant_freq(samples: np.ndarray, sr: int) -> float:
        spec = np.abs(np.fft.rfft(samples))
        freqs = np.fft.rfftfreq(samples.size, 1.0 / sr)
        return float(freqs[int(np.argmax(spec))])

    close_pcm, sr = generate_cue("close")
    wake_pcm, _ = generate_cue("wake")
    listen_pcm, _ = generate_cue("listen")

    assert sr == 22050
    assert int(sr * 0.2) < close_pcm.size < int(sr * 0.5)
    assert float(np.max(np.abs(close_pcm))) > 0.05
    assert close_pcm.size != listen_pcm.size
    assert close_pcm.size != wake_pcm.size

    # First note (E5) is clearly higher than the closing note (C5): a descending "window closed" cue.
    first_freq = _dominant_freq(close_pcm[: int(sr * 0.10)], sr)
    second_freq = _dominant_freq(close_pcm[int(sr * 0.13) :], sr)
    assert 620.0 <= first_freq <= 700.0
    assert 490.0 <= second_freq <= 550.0
    assert first_freq > second_freq * 1.15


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


class _FlowSnap:
    status = "idle"
    duck = 1.0
    current_track = None


class _FlowPlayer:
    def __init__(self, cue_gate: asyncio.Event | None = None) -> None:
        self.snapshot = _FlowSnap()
        self.playback_reference: PlaybackReference | None = None
        self.cue_gate = cue_gate
        self.cues: list[str] = []

    async def interrupt(self) -> None:
        self.snapshot.status = "idle"

    async def play_cue(self, name: str) -> None:
        self.cues.append(name)
        if self.cue_gate is not None and name == "wake":
            await self.cue_gate.wait()

    def set_duck(self, level: float) -> float:
        self.snapshot.duck = level
        return level


class _FlowSM:
    def __init__(
        self, *, asr_text: str = "", cue_gate: asyncio.Event | None = None, hold_turn: bool = False
    ) -> None:
        self.state = "IDLE"
        self.is_speaking = False
        self._echo_unlock_at = 0.0
        self.player = _FlowPlayer(cue_gate)
        self.asr = _FakeASR(asr_text)
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.utterances: list[dict[str, Any]] = []
        self.transcripts: list[str] = []
        self.hold_turn = hold_turn
        self.turn_started = asyncio.Event()
        self.release_turn = asyncio.Event()

    @property
    def is_listening_suppressed(self) -> bool:
        return self.is_speaking or time.monotonic() < self._echo_unlock_at

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = 16000, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append({"pcm": pcm, "sample_rate": sample_rate, "source": source})
        transcript = await self.asr.transcribe(pcm, sample_rate)
        self.transcripts.append(transcript)
        self.turn_started.set()
        if self.hold_turn:
            await self.release_turn.wait()
        return {"route": "fast", "action": "none", "conversation_continue": False}


class _OneShotKWS:
    is_ready = True

    def __init__(self, hit: str = "白猫白猫") -> None:
        self.hit = hit
        self.calls = 0

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = 16000) -> str | None:
        self.calls += 1
        if self.calls == 1:
            return self.hit
        return None


class _EnergyVAD:
    def __init__(self, threshold: float = 0.02) -> None:
        self.threshold = threshold
        self.fed: list[np.ndarray] = []
        self.feed_calls = 0
        self.reset_count = 0
        self._speech: list[np.ndarray] = []
        self._silence_samples = 0

    def reset(self) -> None:
        self.reset_count += 1
        self._speech.clear()
        self._silence_samples = 0

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        self.feed_calls += 1
        self.fed.append(np.array(pcm, copy=True))
        if pcm is None or pcm.size == 0:
            return []
        rms = float(np.sqrt(np.mean(np.square(pcm))))
        if rms >= self.threshold:
            self._speech.append(pcm.copy())
            self._silence_samples = 0
            return []
        if self._speech:
            self._speech.append(pcm.copy())
            self._silence_samples += int(pcm.size)
            if self._silence_samples >= 512:
                segment = np.concatenate(self._speech)
                self._speech.clear()
                self._silence_samples = 0
                return [segment]
        return []

    def flush(self) -> list[np.ndarray]:
        if self._speech:
            segment = np.concatenate(self._speech)
            self._speech.clear()
            self._silence_samples = 0
            return [segment]
        return []


def _flow_config() -> AppConfig:
    cfg = AppConfig()
    cfg.companion.continuous_conversation_enabled = True
    cfg.companion.continuous_conversation_timeout_sec = 60
    cfg.companion.utterance_merge_gap_ms = 0
    cfg.companion.utterance_semantic_endpoint_enabled = False
    cfg.companion.utterance_late_merge_sec = 0.0
    return cfg


def _tone_bytes(samples: int, amplitude: int) -> bytes:
    return (np.ones(samples, dtype=np.int16) * amplitude).tobytes()


@pytest.mark.asyncio
async def test_wake_same_breath_command_chunks_during_chime_are_preserved():
    cue_gate = asyncio.Event()
    sm = _FlowSM(asr_text="播放音乐", cue_gate=cue_gate, hold_turn=True)
    vad = _EnergyVAD()
    im = AudioInputManager(_flow_config(), sm, _OneShotKWS("白猫白猫"), vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")

    im.submit_stream_bytes("c1", _tone_bytes(512, 1200))
    await asyncio.sleep(0.01)
    assert im._stream_woken["c1"] is True
    assert sm.player.cues == ["wake"]

    # Command chunks arrive while the wake chime is still playing (ingest blocked on play_cue).
    for _ in range(4):
        im.submit_stream_bytes("c1", _tone_bytes(512, 1600))
    assert len(im._stream_ingest_queues["c1"]) == 4

    cue_gate.set()
    await asyncio.sleep(0.01)
    im.submit_stream_bytes("c1", _tone_bytes(512, 0))

    await asyncio.wait_for(sm.turn_started.wait(), timeout=1.0)
    recent = im._recent_stream_turn.get("c1")
    assert recent is not None
    assert recent["via"] == "wake"
    sm.release_turn.set()
    await asyncio.sleep(0.02)

    assert sm.asr.calls == 1
    assert sm.transcripts == ["播放音乐"]
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["source"] == "c1"
    assert int(sm.utterances[0]["pcm"].size) >= 4 * 512
    assert sum(int(chunk.size) for chunk in vad.fed) >= 4 * 512
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_woken_echo_gate_filters_wake_chime_echo_but_keeps_user_speech():
    sm = _FlowSM(asr_text="暂停")
    ref = PlaybackReference()
    sm.player.playback_reference = ref
    rng = np.random.default_rng(7)
    ref_sig = (rng.standard_normal(3000) * 0.1).astype(np.float32)
    original_play_cue = sm.player.play_cue

    async def _play_cue_with_chime(name: str) -> None:
        await original_play_cue(name)
        ref.append(ref_sig, 16000, 1, gain=1.0)

    sm.player.play_cue = _play_cue_with_chime  # type: ignore[method-assign]
    vad = _EnergyVAD(threshold=0.02)
    im = AudioInputManager(_flow_config(), sm, _OneShotKWS("白猫白猫"), vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")

    await im.feed_continuous_chunk("c1", np.full(512, 0.05, dtype=np.float32))
    assert sm.state == "LISTENING"
    vad_calls = vad.feed_calls

    mic_len, lag = 680, 400
    seg = ref_sig[ref_sig.size - lag - mic_len : ref_sig.size - lag]
    mic_echo = (0.5 * seg).astype(np.float32)
    await im.feed_continuous_chunk("c1", mic_echo)
    assert vad.feed_calls == vad_calls
    assert sm.utterances == []
    assert sm.asr.calls == 0

    user_voice = (rng.standard_normal(mic_len) * 0.35).astype(np.float32)
    await im.feed_continuous_chunk("c1", (mic_echo + user_voice).astype(np.float32))
    assert vad.feed_calls == vad_calls + 1
    ref.clear()
    await im.feed_continuous_chunk("c1", np.zeros(512, dtype=np.float32))
    await asyncio.sleep(0.02)

    assert sm.asr.calls == 1
    assert sm.transcripts == ["暂停"]
    assert len(sm.utterances) == 1
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_wake_only_silence_does_not_call_asr_and_times_out_to_idle():
    sm = _FlowSM(asr_text="不应该被调用")
    vad = _EnergyVAD()
    im = AudioInputManager(_flow_config(), sm, _OneShotKWS("白猫白猫"), vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")

    await im.feed_continuous_chunk("c1", np.full(512, 0.05, dtype=np.float32))
    assert im._stream_woken["c1"] is True
    assert sm.state == "LISTENING"

    for _ in range(3):
        await im.feed_continuous_chunk("c1", np.zeros(512, dtype=np.float32))
    assert sm.utterances == []
    assert sm.asr.calls == 0

    im._stream_woken_at["c1"] = time.monotonic() - 11.0
    await im.feed_continuous_chunk("c1", np.zeros(512, dtype=np.float32))
    assert im._stream_woken["c1"] is False
    assert sm.state == "IDLE"
    assert sm.asr.calls == 0
    assert sm.utterances == []
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_wake_then_followup_command_still_recognized():
    sm = _FlowSM(asr_text="播放音乐")
    vad = _EnergyVAD()
    im = AudioInputManager(_flow_config(), sm, _OneShotKWS("白猫白猫"), vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")

    await im.feed_continuous_chunk("c1", np.full(512, 0.05, dtype=np.float32))
    await im.feed_continuous_chunk("c1", np.zeros(512, dtype=np.float32))
    assert sm.utterances == []
    assert sm.asr.calls == 0

    await im.feed_continuous_chunk("c1", np.full(512, 0.05, dtype=np.float32))
    await im.feed_continuous_chunk("c1", np.zeros(512, dtype=np.float32))
    await asyncio.sleep(0.02)

    assert sm.asr.calls == 1
    assert sm.transcripts == ["播放音乐"]
    assert len(sm.utterances) == 1
    im.stop_continuous_client("c1")


def test_vad_min_silence_default_and_configurable(tmp_path: Path):
    cfg = AppConfig()
    cfg.voice_models.vad_model_path = str(tmp_path / "missing_vad.onnx")
    assert cfg.companion.utterance_min_silence_ms == 350

    default_vad = VadEngine(cfg)
    assert default_vad._vad is None
    assert default_vad.min_silence_sec == pytest.approx(0.35)

    speech = np.full(4000, 0.05, dtype=np.float32)
    silence = np.zeros(1600, dtype=np.float32)
    assert default_vad.feed(speech) == []
    for _ in range(3):
        assert default_vad.feed(silence) == []
    segments = default_vad.feed(silence)
    assert len(segments) == 1
    assert segments[0].size == speech.size + 4 * silence.size

    cfg.companion.utterance_min_silence_ms = 100
    fast_vad = VadEngine(cfg)
    assert fast_vad.min_silence_sec == pytest.approx(0.1)
    assert fast_vad.feed(speech) == []
    fast_segments = fast_vad.feed(silence)
    assert len(fast_segments) == 1
    assert fast_segments[0].size == speech.size + silence.size

    explicit_vad = VadEngine(cfg, min_silence_sec=0.2)
    assert explicit_vad.min_silence_sec == pytest.approx(0.2)


def test_runtime_wires_vad_min_silence_from_companion_config(tmp_path: Path, monkeypatch):
    from app import runtime as runtime_mod

    captured: list[dict[str, Any]] = []

    class _FakeVad:
        def __init__(self, config: AppConfig, **kwargs: Any) -> None:
            captured.append({"config": config, **kwargs})

    class _FakePlayer:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.playback_reference = None

    class _FakeStateMachine:
        def __init__(self, **kwargs: Any) -> None:
            self.player = kwargs.get("player")

    class _FakeTTS:
        name = "stub"
        detail = "stub"

    monkeypatch.setattr(runtime_mod, "Repository", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "MediaLibrary", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "BilibiliFetcher", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "SfxLibrary", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "AudioPlayer", _FakePlayer)
    monkeypatch.setattr(runtime_mod, "WakeWordEngine", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "VadEngine", _FakeVad)
    monkeypatch.setattr(runtime_mod, "SenseVoiceASR", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "create_tts_engine", lambda *a, **k: _FakeTTS())
    monkeypatch.setattr(runtime_mod, "LMStudioClient", lambda *a, **k: object())
    monkeypatch.setattr(runtime_mod, "InteractionStateMachine", _FakeStateMachine)
    monkeypatch.setattr(runtime_mod, "AudioInputManager", lambda *a, **k: object())

    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    runtime = runtime_mod.AppRuntime(cfg)
    assert runtime.config is cfg
    assert captured[-1]["min_silence_sec"] == pytest.approx(0.35)

    cfg.companion.utterance_min_silence_ms = 200
    runtime_mod.AppRuntime(cfg)
    assert captured[-1]["min_silence_sec"] == pytest.approx(0.2)
