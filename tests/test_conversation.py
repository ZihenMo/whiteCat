"""Verify continuous conversation session lifecycle, dismiss command, and non-blocking WS ingest."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest

from app.ai.fast_router import route_fast_path
from app.ai.llm import LLMResponse, ToolInvocation
from app.ai.voiceprint import VoiceprintEngine
from app.audio.input_manager import AudioInputManager
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary


class _FakePlayer:
    def __init__(self) -> None:
        self.interrupts = 0
        self.cues: list[str] = []

    async def interrupt(self) -> None:
        self.interrupts += 1

    async def play_cue(self, kind: str) -> None:
        self.cues.append(kind)


class _FakeASR:
    def __init__(self) -> None:
        self.calls = 0

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls += 1
        return ""


class _FakeKWS:
    is_ready = True

    def __init__(self, hit: str | None = None) -> None:
        self.hit = hit

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = 16000) -> str | None:
        return self.hit


class _FakeVAD:
    def __init__(self, segment: np.ndarray | None = None) -> None:
        self.segment = segment
        self.feed_calls = 0
        self.reset_calls = 0

    def reset(self) -> None:
        self.reset_calls += 1

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        self.feed_calls += 1
        if self.segment is not None:
            out = [self.segment]
            self.segment = None
            return out
        return []

    def flush(self) -> list[np.ndarray]:
        return []


class _FakeSM:
    def __init__(self) -> None:
        self.state = "IDLE"
        self.follow_up_active = False
        self.is_speaking = False
        self._echo_unlock_at = 0.0
        self.player = _FakePlayer()
        self.asr = _FakeASR()
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.state_history: list[str] = []
        self.results: list[dict[str, Any]] = []
        self.utterances: list[dict[str, Any]] = []
        self.barge_ins = 0

    async def interrupt_for_barge_in(self) -> None:
        self.barge_ins += 1
        self.is_speaking = False
        self.state = "LISTENING"

    @property
    def is_listening_suppressed(self) -> bool:
        return self.is_speaking or time.monotonic() < self._echo_unlock_at

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state
        self.state_history.append(state)

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = 16000, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append({"pcm": pcm, "sample_rate": sample_rate, "source": source})
        if self.results:
            return self.results.pop(0)
        return {"route": "llm", "reply": "好的", "conversation_continue": True}


def _make_manager(sm: _FakeSM, *, vad: _FakeVAD | None = None) -> AudioInputManager:
    cfg = AppConfig()
    cfg.companion.continuous_conversation_enabled = True
    # Legacy long timeout must no longer drive the short follow-up window.
    cfg.companion.continuous_conversation_timeout_sec = 60
    cfg.companion.utterance_merge_gap_ms = 0
    cfg.companion.utterance_semantic_endpoint_enabled = False
    cfg.companion.utterance_late_merge_sec = 0.0
    return AudioInputManager(cfg, sm, _FakeKWS(), vad or _FakeVAD())  # type: ignore[arg-type]


def _pcm16(seconds: float = 0.2, sr: int = 16000) -> bytes:
    return (np.ones(int(seconds * sr), dtype=np.int16) * 1200).tobytes()


def test_dismiss_phrases_defer_to_llm_conversation_control():
    for phrase in [
        "退下吧",
        "白猫退下吧",
        "白猫，退下吧。",
        "嗯，退一下吧",
        "退一下",
        "退下去",
        "退下啦",
        "退吧",
        "退下",
        "退下了",
        "休息吧",
        "休息一下",
    ]:
        assert route_fast_path(phrase, []) is None, phrase
    assert route_fast_path("别退下", []) is None


@pytest.mark.asyncio
async def test_dismiss_via_llm_tool_persists_switch_and_returns_to_standby(tmp_path: Path, caplog):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)

    class _StubTTS:
        name = "stub"
        is_ready = True
        detail = "stub"

        def __init__(self) -> None:
            self.spoken: list[str] = []

        async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
            self.spoken.append(text)
            return np.zeros(1600, dtype=np.float32), 16000

    events: list[tuple[str, dict[str, Any]]] = []

    async def _on_event(event: str, data: dict[str, Any]) -> None:
        events.append((event, data))

    class _DismissToolLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def probe_models(self) -> list[str]:
            return ["qwen4-35b-a3b"]

        async def chat_with_tools(self, user_text: str, **kwargs: Any) -> LLMResponse:
            self.calls.append(user_text)
            res = await kwargs["tool_executor"]("conversation_control", {"action": "dismiss"})
            return LLMResponse(
                reply_text="好的，我先退下啦。",
                tool_calls=[
                    ToolInvocation(
                        name="conversation_control",
                        arguments={"action": "dismiss"},
                        result=res,
                        round_index=1,
                    )
                ],
                model_id="test-model",
                tool_rounds=1,
            )

    repo = Repository(cfg.db_path)
    tts = _StubTTS()
    llm = _DismissToolLLM()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_FakeASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
        on_event=_on_event,
    )
    sm.chat_mode_active = True
    sm.follow_up_active = True

    caplog.set_level(logging.INFO)
    res = await sm.handle_text_command("退下吧")
    assert res["route"] == "llm"
    assert res["dismissed"] is True
    assert res["conversation_continue"] is False
    assert sm.chat_mode_active is False
    assert sm.follow_up_active is False
    assert sm.state == "IDLE"
    assert llm.calls == ["退下吧"]
    assert tts.spoken == ["好的，我先退下啦。"]
    assert cfg.companion.continuous_conversation_enabled is False
    saved = await repo.get_all_settings()
    assert saved["continuous_conversation_enabled"] is False
    assert any(
        evt == "settings_updated"
        and data.get("settings", {}).get("continuous_conversation_enabled") is False
        for evt, data in events
    )
    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["route"] == "llm"
    assert logs[0]["transcript"] == "退下吧"


@pytest.mark.asyncio
async def test_dismiss_ends_continuous_session_and_returns_to_wake_standby():
    sm = _FakeSM()
    sm.state = "IDLE"
    im = _make_manager(sm)
    await im._arm_conversation("c1", via="ptt")
    assert im.conversation_active is True

    await im._after_turn_result(
        "c1",
        {"route": "fast", "action": "conversation_dismiss", "dismissed": True, "conversation_continue": False},
        via="stream",
        from_stream=True,
    )
    assert sm.state == "IDLE"
    assert im.conversation_active is False
    assert sm.follow_up_active is False
    assert "close" not in sm.player.cues
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "dismissed"
        for event, data in sm.events
    )

    # Once dismissed, VAD conversation is off: a chunk cannot trigger a turn without wake word.
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    assert sm.utterances == []


@pytest.mark.asyncio
async def test_disabling_continuous_mode_stops_active_session_and_returns_to_standby():
    sm = _FakeSM()
    sm.state = "LISTENING"
    im = _make_manager(sm)
    await im._arm_conversation("c1", via="ptt")
    im.config.companion.continuous_conversation_enabled = False

    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    assert im.conversation_active is False
    assert sm.state == "IDLE"
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "dismissed"
        for event, data in sm.events
    )


@pytest.mark.asyncio
async def test_ptt_silence_is_ignored_without_asr_or_llm():
    sm = _FakeSM()
    im = _make_manager(sm)
    await im.start_ptt("c1")
    im.feed_ptt_chunk("c1", np.zeros(8000, dtype=np.int16).tobytes())
    result = await im.stop_ptt("c1")

    assert result["status"] == "ignored_silence"
    assert sm.utterances == []
    assert sm.state == "IDLE"


@pytest.mark.asyncio
async def test_ptt_turn_rearms_conversation_and_renews_timer():
    sm = _FakeSM()
    sm.results.append({"route": "llm", "reply": "你好呀", "conversation_continue": True})
    im = _make_manager(sm)
    im._follow_up_window_sec = lambda: 5.0  # type: ignore[method-assign]

    await im.start_ptt("c1")
    im.feed_ptt_chunk("c1", _pcm16())
    result = await im.stop_ptt("c1")

    assert result["conversation_continue"] is True
    assert im.conversation_active is True
    assert sm.state == "LISTENING"
    first_deadline = im._conversation_deadline
    assert first_deadline is not None
    assert any(
        event == "conversation_state" and data.get("active") is True for event, data in sm.events
    )

    await asyncio.sleep(0.015)
    await im._after_turn_result(
        "c1", {"status": "ignored_filler"}, via="ptt", from_stream=False
    )
    assert im._conversation_deadline is not None
    assert im._conversation_deadline > first_deadline

    await im._end_conversation(reason="test_cleanup", set_idle=True)
    assert im.conversation_active is False


@pytest.mark.asyncio
async def test_continuous_conversation_times_out_and_returns_idle(caplog):
    sm = _FakeSM()
    im = _make_manager(sm)
    im._follow_up_window_sec = lambda: 0.03  # type: ignore[method-assign]

    caplog.set_level(logging.INFO)
    await im._arm_conversation("c1", via="ptt")
    assert im.conversation_active is True
    await asyncio.sleep(0.09)

    assert im.conversation_active is False
    assert sm.follow_up_active is False
    assert sm.state == "IDLE"
    assert sm.player.cues == ["close"]
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "timeout"
        for event, data in sm.events
    )
    assert any("[CONV] ended" in rec.message and "reason=timeout" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_media_turn_ends_conversation_without_auto_listening():
    sm = _FakeSM()
    im = _make_manager(sm)
    await im._arm_conversation("c1", via="ptt")
    sm.state = "PLAYING_MEDIA"

    await im._after_turn_result(
        "c1",
        {"route": "fast", "action": "play_track", "conversation_continue": False},
        via="ptt",
        from_stream=False,
    )
    assert im.conversation_active is False
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "media"
        for event, data in sm.events
    )


@pytest.mark.asyncio
async def test_conversation_keeps_vad_for_thinking_but_requires_wake_during_speaking():
    segment = np.full(8000, 0.05, dtype=np.float32)
    sm = _FakeSM()
    sm.results.append({"route": "llm", "reply": "继续聊", "conversation_continue": True})
    vad = _FakeVAD(segment)
    im = _make_manager(sm, vad=vad)
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="ptt")

    sm.state = "THINKING"
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.02)
    assert vad.feed_calls == 1
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["source"] == "c1"

    # While TTS is speaking, own voice/echo must never be captured into VAD/ASR.
    sm.state = "SPEAKING"
    sm.is_speaking = True
    vad.segment = np.full(8000, 0.05, dtype=np.float32)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.02)
    assert vad.feed_calls == 1
    assert len(sm.utterances) == 1

    # An explicit wake word still interrupts speaking and re-arms listening.
    im.kws.hit = "白猫白猫"
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    assert sm.barge_ins == 1
    assert sm.state == "LISTENING"
    assert im.conversation_active is True

    await im._end_conversation(reason="test_cleanup", set_idle=True)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_submit_stream_bytes_captures_during_thinking_and_speaking_but_pauses_for_ptt():
    sm = _FakeSM()
    im = _make_manager(sm)
    calls = 0

    async def _fake_feed(client_id: str, pcm: np.ndarray) -> None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)

    im.feed_continuous_chunk = _fake_feed  # type: ignore[method-assign]
    raw = _pcm16(0.02)

    im.mark_ptt_processing("c1")
    im.submit_stream_bytes("c1", raw)
    await asyncio.sleep(0.02)
    assert calls == 0
    im.clear_ptt_processing("c1")

    for state in ("THINKING", "SPEAKING"):
        sm.state = state
        im.submit_stream_bytes("c1", raw)
        await asyncio.sleep(0.02)
    assert calls == 2

    # Ingest is serialized per client through a bounded FIFO: a burst while busy is preserved.
    sm.state = "LISTENING"
    im.submit_stream_bytes("c1", raw)
    im.submit_stream_bytes("c1", raw)
    await asyncio.sleep(0.03)
    assert calls == 4


@pytest.mark.asyncio
async def test_submit_stream_bytes_queues_fifo_and_drops_oldest_on_overflow(caplog):
    sm = _FakeSM()
    im = _make_manager(sm)
    seen: list[int] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def _blocking_feed(client_id: str, pcm: np.ndarray) -> None:
        seen.append(int(round(float(np.max(np.abs(pcm))) * 32768)))
        if len(seen) == 1:
            started.set()
            await release.wait()

    im.feed_continuous_chunk = _blocking_feed  # type: ignore[method-assign]
    im._stream_ingest_queue_limit = 3
    caplog.set_level(logging.WARNING)

    def _chunk(level: int) -> bytes:
        return (np.ones(320, dtype=np.int16) * level).tobytes()

    im.submit_stream_bytes("c1", _chunk(100))
    await asyncio.wait_for(started.wait(), timeout=1.0)
    for level in (200, 300, 400, 500, 600):
        im.submit_stream_bytes("c1", _chunk(level))

    release.set()
    for _ in range(100):
        if len(seen) >= 4:
            break
        await asyncio.sleep(0.005)

    assert seen == [100, 400, 500, 600]
    overflow_logs = [
        rec.message for rec in caplog.records if "ingest queue overflow" in rec.message
    ]
    assert len(overflow_logs) == 2
    assert any("total_dropped=2" in msg and "limit=3" in msg for msg in overflow_logs)
    im.stop_continuous_client("c1")


def test_follow_up_window_defaults_to_short_configurable_value():
    cfg = AppConfig()
    assert cfg.companion.follow_up_window_sec == 8
    assert 6 <= cfg.companion.follow_up_window_sec <= 8
    # Legacy long timeout remains parseable for old config files but is not the follow-up window.
    assert cfg.companion.continuous_conversation_timeout_sec == 60
    cfg.companion.follow_up_window_sec = 5
    im = AudioInputManager(cfg, _FakeSM(), _FakeKWS(), _FakeVAD())  # type: ignore[arg-type]
    assert im._follow_up_window_sec() == 5.0
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AppConfig(companion={"follow_up_window_sec": 2})
    with pytest.raises(ValidationError):
        AppConfig(companion={"follow_up_window_sec": 16})


@pytest.mark.asyncio
async def test_reply_enters_follow_up_plays_listen_cue_and_accepts_speech_without_wake():
    segment = np.full(8000, 0.05, dtype=np.float32)
    sm = _FakeSM()
    sm.results.append({"route": "llm", "reply": "好的", "conversation_continue": False})
    vad = _FakeVAD(segment)
    im = _make_manager(sm, vad=vad)
    im.start_continuous_client("c1")

    await im._after_turn_result(
        "c1",
        {"route": "llm", "reply": "第一句", "conversation_continue": True},
        via="wake",
        from_stream=True,
    )
    assert im.conversation_active is True
    assert im.follow_up_active is True
    assert sm.follow_up_active is True
    assert sm.player.cues == ["listen"]
    assert sm.state == "LISTENING"

    # Speaking inside the window needs no wake word and is handed to the state machine.
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(100):
        if sm.utterances:
            break
        await asyncio.sleep(0.01)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["source"] == "c1"
    assert vad.feed_calls == 1
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_listen_cue_playback_holds_first_sentence_instead_of_dropping_it():
    cue_started = asyncio.Event()
    cue_gate = asyncio.Event()

    class _GatedCuePlayer(_FakePlayer):
        async def play_cue(self, kind: str) -> None:
            await super().play_cue(kind)
            if kind == "listen":
                cue_started.set()
                await cue_gate.wait()

    sm = _FakeSM()
    sm.player = _GatedCuePlayer()
    sm.results.append({"route": "llm", "reply": "好的", "conversation_continue": False})
    vad = _FakeVAD(np.full(8000, 0.05, dtype=np.float32))
    im = _make_manager(sm, vad=vad)
    im.start_continuous_client("c1")

    arming = asyncio.create_task(
        im._after_turn_result(
            "c1",
            {"route": "llm", "reply": "第一句", "conversation_continue": True},
            via="wake",
            from_stream=True,
        )
    )
    await asyncio.wait_for(cue_started.wait(), timeout=1.0)
    im.submit_stream_bytes("c1", _pcm16(0.02))
    await asyncio.sleep(0.03)
    assert sm.utterances == []
    assert any(im._cue_held_chunks.values())

    cue_gate.set()
    await arming
    for _ in range(100):
        if sm.utterances:
            break
        await asyncio.sleep(0.01)
    assert len(sm.utterances) == 1
    assert sm.utterances[0]["source"] == "c1"
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_stopped_stream_during_cue_does_not_replay_held_audio_into_wake_listening():
    cue_started = asyncio.Event()
    cue_gate = asyncio.Event()

    class _GatedCuePlayer(_FakePlayer):
        async def play_cue(self, kind: str) -> None:
            await super().play_cue(kind)
            if kind == "listen":
                cue_started.set()
                await cue_gate.wait()

    sm = _FakeSM()
    sm.player = _GatedCuePlayer()
    vad = _FakeVAD(np.full(8000, 0.05, dtype=np.float32))
    im = _make_manager(sm, vad=vad)
    im.start_continuous_client("c1")

    arming = asyncio.create_task(
        im._after_turn_result(
            "c1",
            {"route": "llm", "reply": "第一句", "conversation_continue": True},
            via="wake",
            from_stream=True,
        )
    )
    await asyncio.wait_for(cue_started.wait(), timeout=1.0)
    im.submit_stream_bytes("c1", _pcm16(0.02))
    await asyncio.sleep(0.03)
    assert im._cue_held_chunks.get("c1")

    im.stop_continuous_client("c1")
    cue_gate.set()
    await arming
    await asyncio.sleep(0.03)

    assert im._active_stream_client is None
    assert im._cue_held_chunks == {}
    assert sm.utterances == []
    assert vad.feed_calls == 0


@pytest.mark.asyncio
async def test_valid_speech_in_follow_up_window_renews_deadline():
    sm = _FakeSM()
    sm.results.append({"route": "llm", "reply": "好", "conversation_continue": True})
    vad = _FakeVAD(np.full(8000, 0.05, dtype=np.float32))
    im = _make_manager(sm, vad=vad)
    im._follow_up_window_sec = lambda: 0.30  # type: ignore[method-assign]
    im.start_continuous_client("c1")

    await im._after_turn_result(
        "c1",
        {"route": "llm", "reply": "第一句", "conversation_continue": True},
        via="wake",
        from_stream=True,
    )
    first_deadline = im._conversation_deadline
    assert first_deadline is not None

    await asyncio.sleep(0.10)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(150):
        if im._conversation_deadline is not None and im._conversation_deadline > first_deadline:
            break
        await asyncio.sleep(0.01)
    renewed = im._conversation_deadline
    assert renewed is not None
    assert renewed > first_deadline
    assert im.conversation_active is True

    # Past the original deadline but before the renewed one the window must still be open.
    delay = max(0.0, first_deadline + 0.05 - time.monotonic())
    await asyncio.sleep(delay)
    assert time.monotonic() >= first_deadline
    assert im.conversation_active is True
    assert "close" not in sm.player.cues

    await im._end_conversation(reason="test_cleanup", set_idle=True)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_follow_up_window_slides_on_voice_before_turn_completion():
    sm = _FakeSM()
    im = _make_manager(sm, vad=_FakeVAD())
    im._follow_up_window_sec = lambda: 0.30  # type: ignore[method-assign]
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="wake")
    first_deadline = im._conversation_deadline
    assert first_deadline is not None

    await asyncio.sleep(0.15)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    slid = im._conversation_deadline
    assert slid is not None
    assert slid > first_deadline
    assert sm.utterances == []

    # The already-running timer must honour the slid deadline instead of firing at the first one.
    await asyncio.sleep(max(0.0, first_deadline + 0.05 - time.monotonic()))
    assert time.monotonic() >= first_deadline
    assert im.conversation_active is True
    assert sm.player.cues.count("close") == 0

    await im._end_conversation(reason="test_cleanup", set_idle=True)
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_follow_up_expiry_plays_close_cue_once_and_requires_rewake():
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _make_manager(sm, vad=vad)
    im._follow_up_window_sec = lambda: 0.03  # type: ignore[method-assign]
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="wake")

    await asyncio.sleep(0.09)
    assert im.conversation_active is False
    assert sm.state == "IDLE"
    assert sm.player.cues.count("close") == 1
    await asyncio.sleep(0.05)
    assert sm.player.cues.count("close") == 1

    # Speech after expiry must not become a command without a fresh wake word.
    vad.segment = np.full(8000, 0.05, dtype=np.float32)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.02)
    assert sm.utterances == []
    assert im.conversation_active is False
    assert im._stream_woken.get("c1") is False
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_disabled_continuous_mode_skips_follow_up_and_listen_cue():
    sm = _FakeSM()
    im = _make_manager(sm)
    im.config.companion.continuous_conversation_enabled = False

    await im._after_turn_result(
        "c1",
        {"route": "llm", "reply": "好的", "conversation_continue": True},
        via="wake",
        from_stream=True,
    )
    assert im.conversation_active is False
    assert sm.follow_up_active is False
    assert sm.state == "IDLE"
    assert "listen" not in sm.player.cues
    assert "close" not in sm.player.cues


def test_should_continue_conversation_policy(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    sm = InteractionStateMachine(
        config=cfg,
        repo=None,  # type: ignore[arg-type]
        library=None,  # type: ignore[arg-type]
        fetcher=None,  # type: ignore[arg-type]
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_FakeASR(),  # type: ignore[arg-type]
        tts=object(),  # type: ignore[arg-type]
        llm=object(),  # type: ignore[arg-type]
    )
    assert sm._should_continue_conversation({"route": "llm", "reply": "宝宝真棒"}) is True
    assert sm._should_continue_conversation({"route": "llm", "reply": ""}) is False
    assert (
        sm._should_continue_conversation(
            {"route": "llm", "reply": "好呀", "tools": [{"tool": "play_track", "result": {}}]}
        )
        is False
    )
    assert sm._should_continue_conversation({"route": "fast", "action": "playback:volume_up"}) is True
    assert (
        sm._should_continue_conversation({"route": "fast", "action": "conversation_dismiss"})
        is False
    )
    assert (
        sm._should_continue_conversation({"route": "fast", "action": "start_recording"})
        is False
    )
    # LLM conversation_control lifecycle flags and new action tools.
    assert (
        sm._should_continue_conversation(
            {"route": "llm", "reply": "", "chat_mode": True, "conversation_mode": "chat"}
        )
        is True
    )
    assert (
        sm._should_continue_conversation(
            {"route": "llm", "reply": "", "dismissed": True, "conversation_exit": True}
        )
        is False
    )
    assert (
        sm._should_continue_conversation(
            {
                "route": "llm",
                "reply": "",
                "tools": [
                    {
                        "tool": "conversation_control",
                        "result": {"ok": True, "action": "enter_chat", "chat_mode": True},
                    }
                ],
            }
        )
        is True
    )
    assert (
        sm._should_continue_conversation(
            {
                "route": "llm",
                "reply": "好的",
                "tools": [{"tool": "stop_recording_mode", "result": {"ok": True}}],
            }
        )
        is False
    )
    assert (
        sm._should_continue_conversation(
            {
                "route": "llm",
                "reply": "好的",
                "tools": [{"tool": "stop_animal_game", "result": {"ok": True}}],
            }
        )
        is False
    )


def test_chat_mode_timeout_config_default_and_range():
    """AC-3: chat mode idle timeout defaults to 90s and is configurable within 30-300s."""
    cfg = AppConfig()
    assert cfg.companion.chat_mode_timeout_sec == 90
    cfg.companion.chat_mode_timeout_sec = 120
    im = AudioInputManager(cfg, _FakeSM(), _FakeKWS(), _FakeVAD())  # type: ignore[arg-type]
    assert im._chat_mode_timeout_sec() == 120.0
    assert im._conversation_window_sec("chat") == 120.0
    assert im._conversation_window_sec("follow_up") == float(cfg.companion.follow_up_window_sec)

    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AppConfig(companion={"chat_mode_timeout_sec": 20})
    with pytest.raises(ValidationError):
        AppConfig(companion={"chat_mode_timeout_sec": 301})


@pytest.mark.asyncio
async def test_chat_mode_enters_wake_free_with_dedicated_cues_and_renews_timeout():
    """AC-2/AC-3: CHAT mode uses chat_enter/chat_exit cues, stays wake-free and renews on speech."""
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _make_manager(sm, vad=vad)
    im.start_continuous_client("c1")

    await im._after_turn_result(
        "c1",
        {
            "route": "fast",
            "action": "conversation_enter_chat",
            "chat_mode": True,
            "conversation_mode": "chat",
            "conversation_continue": True,
        },
        via="wake",
        from_stream=True,
    )
    assert im.conversation_active is True
    assert im.conversation_mode == "chat"
    assert sm.chat_mode_active is True
    assert sm.player.cues == ["chat_enter"]
    assert sm.state == "LISTENING"
    assert im._conversation_deadline is not None
    remaining = im._conversation_deadline - time.monotonic()
    assert 85.0 <= remaining <= 91.0
    assert any(
        event == "conversation_state"
        and data.get("active") is True
        and data.get("mode") == "chat"
        for event, data in sm.events
    )

    # Explicit chat mode stays active even when the optional follow-up switch is off.
    im.config.companion.continuous_conversation_enabled = False
    first_deadline = im._conversation_deadline
    await asyncio.sleep(0.02)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    assert im.conversation_active is True
    assert im._conversation_deadline is not None
    assert im._conversation_deadline > first_deadline

    # A normal chat reply keeps CHAT mode running without replaying enter/listen cues.
    await im._after_turn_result(
        "c1",
        {"route": "llm", "reply": "好呀", "conversation_continue": True},
        via="wake",
        from_stream=True,
    )
    assert im.conversation_mode == "chat"
    assert sm.player.cues == ["chat_enter"]

    # Exit phrase is handled fast, plays the dedicated chat_exit cue and returns to standby.
    await im._after_turn_result(
        "c1",
        {
            "route": "fast",
            "action": "conversation_exit_chat",
            "dismissed": True,
            "conversation_exit": True,
            "conversation_continue": False,
        },
        via="wake",
        from_stream=True,
    )
    assert im.conversation_active is False
    assert im.conversation_mode == "follow_up"
    assert sm.state == "IDLE"
    assert sm.chat_mode_active is False
    assert sm.player.cues == ["chat_enter", "chat_exit"]
    assert "listen" not in sm.player.cues and "close" not in sm.player.cues
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "chat_exit"
        and data.get("mode") == "chat"
        for event, data in sm.events
    )
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_after_turn_result_honors_nested_conversation_control_tool_flags():
    sm = _FakeSM()
    im = _make_manager(sm)
    im.start_continuous_client("c1")

    await im._after_turn_result(
        "c1",
        {
            "route": "llm",
            "reply": "好呀，我们聊聊天。",
            "conversation_continue": True,
            "tools": [
                {
                    "tool": "conversation_control",
                    "result": {
                        "ok": True,
                        "action": "enter_chat",
                        "chat_mode": True,
                        "conversation_mode": "chat",
                        "conversation_continue": True,
                    },
                }
            ],
        },
        via="wake",
        from_stream=True,
    )
    assert im.conversation_active is True
    assert im.conversation_mode == "chat"
    assert sm.chat_mode_active is True
    assert sm.player.cues == ["chat_enter"]

    await im._after_turn_result(
        "c1",
        {
            "route": "llm",
            "reply": "",
            "conversation_continue": False,
            "tools": [
                {
                    "tool": "conversation_control",
                    "result": {
                        "ok": True,
                        "action": "dismiss",
                        "dismissed": True,
                        "conversation_continue": False,
                    },
                }
            ],
        },
        via="wake",
        from_stream=True,
    )
    assert im.conversation_active is False
    assert sm.chat_mode_active is False
    assert sm.follow_up_active is False
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_chat_mode_timeout_plays_chat_exit_once_and_requires_rewake():
    """AC-3: chat mode timeout plays its dedicated closing cue once and returns to wake standby."""
    sm = _FakeSM()
    vad = _FakeVAD()
    im = _make_manager(sm, vad=vad)
    im._chat_mode_timeout_sec = lambda: 0.03  # type: ignore[method-assign]
    im.start_continuous_client("c1")

    await im._arm_conversation("c1", via="wake", mode="chat", play_cue=True)
    assert im.conversation_mode == "chat"
    assert sm.player.cues == ["chat_enter"]
    await asyncio.sleep(0.09)

    assert im.conversation_active is False
    assert sm.state == "IDLE"
    assert sm.player.cues == ["chat_enter", "chat_exit"]
    assert sm.player.cues.count("chat_exit") == 1
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "timeout"
        and data.get("mode") == "chat"
        for event, data in sm.events
    )
    await asyncio.sleep(0.05)
    assert sm.player.cues.count("chat_exit") == 1

    # Speech after timeout must not become a command without a fresh wake word.
    vad.segment = np.full(8000, 0.05, dtype=np.float32)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.02)
    assert sm.utterances == []
    assert im.conversation_active is False
    assert im._stream_woken.get("c1") is False
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_empty_ptt_in_chat_mode_rearms_timer_even_when_follow_up_disabled():
    """CHAT keeps its timeout after an empty PTT turn regardless of the follow-up switch."""
    sm = _FakeSM()
    im = _make_manager(sm)
    im._chat_mode_timeout_sec = lambda: 0.06  # type: ignore[method-assign]
    im.config.companion.continuous_conversation_enabled = False
    im.start_continuous_client("c1")

    await im._arm_conversation("c1", via="wake", mode="chat", play_cue=True)
    assert sm.player.cues == ["chat_enter"]
    await im.start_ptt("c1")
    assert im._conversation_deadline is None  # paused while PTT is held
    res = await im.stop_ptt("c1")
    assert res == {"status": "empty"}
    assert im.conversation_active is True
    assert im.conversation_mode == "chat"
    assert im._conversation_deadline is not None
    assert im._conversation_timer_task is not None

    await asyncio.sleep(0.15)
    assert im.conversation_active is False
    assert im.conversation_mode == "follow_up"
    assert sm.state == "IDLE"
    assert sm.player.cues == ["chat_enter", "chat_exit"]
    assert sm.player.cues.count("chat_exit") == 1
    assert any(
        event == "conversation_state"
        and data.get("active") is False
        and data.get("reason") == "timeout"
        and data.get("mode") == "chat"
        for event, data in sm.events
    )
    im.stop_continuous_client("c1")


@pytest.mark.asyncio
async def test_empty_ptt_rebuilds_deadline_with_default_follow_up_window():
    """With the default switch on, an empty PTT release still rebuilds the follow-up deadline."""
    sm = _FakeSM()
    im = _make_manager(sm)
    im._follow_up_window_sec = lambda: 1.5  # type: ignore[method-assign]
    await im._arm_conversation("c1", via="ptt")
    first = im._conversation_deadline
    assert first is not None

    await im.start_ptt("c1")
    assert im._conversation_deadline is None
    await asyncio.sleep(0.01)
    res = await im.stop_ptt("c1")
    assert res == {"status": "empty"}
    assert im.conversation_active is True
    assert im.conversation_mode == "follow_up"
    assert im._conversation_deadline is not None
    assert im._conversation_deadline > first
    assert im._conversation_timer_task is not None
    await im._end_conversation(reason="test_cleanup", set_idle=True)


@pytest.mark.asyncio
async def test_dropped_and_wake_only_results_renew_active_window():
    """AC-4: dropped/wake-only utterances renew the active window instead of ending it."""
    sm = _FakeSM()
    im = _make_manager(sm)
    im._follow_up_window_sec = lambda: 0.30  # type: ignore[method-assign]
    await im._arm_conversation("c1", via="ptt")
    first = im._conversation_deadline
    assert first is not None
    await asyncio.sleep(0.03)
    await im._after_turn_result(
        "c1",
        {
            "status": "ignored_wake_only",
            "dropped": True,
            "reason": "wake_only",
            "conversation_continue": True,
        },
        via="ptt",
        from_stream=False,
    )
    assert im.conversation_active is True
    assert im._conversation_deadline is not None
    assert im._conversation_deadline > first

    second = im._conversation_deadline
    await asyncio.sleep(0.03)
    await im._after_turn_result(
        "c1",
        {
            "status": "ignored_repeat",
            "dropped": True,
            "reason": "noise_repeat",
            "conversation_continue": True,
        },
        via="ptt",
        from_stream=False,
    )
    assert im.conversation_active is True
    assert im._conversation_deadline is not None
    assert im._conversation_deadline > second
    await im._end_conversation(reason="test_cleanup", set_idle=True)


# ---------------------------------------------------------------------------
# Voiceprint identity, role-aware LLM tone, and per-identity dedupe
# ---------------------------------------------------------------------------


class _ToneVoiceprintProvider:
    is_ready = True
    detail = "fake-tone-provider"

    def embed(self, pcm: np.ndarray) -> np.ndarray | None:
        arr = np.asarray(pcm, dtype=np.float32).ravel()
        if arr.size == 0:
            return None
        windowed = arr * np.hanning(arr.size).astype(np.float32)
        spec = np.abs(np.fft.rfft(windowed))
        peak = float(np.fft.rfftfreq(arr.size, 1.0 / 16000.0)[int(np.argmax(spec))])
        if abs(peak - 220.0) <= 40.0:
            return np.array([1.0, 0.0, 0.0], dtype=np.float32)
        if abs(peak - 440.0) <= 40.0:
            return np.array([0.0, 1.0, 0.0], dtype=np.float32)
        return np.array([0.0, 0.0, 1.0], dtype=np.float32)


class _VoiceStubTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.spoken.append(text)
        return np.zeros(1600, dtype=np.float32), 16000


class _ScriptedTextASR:
    is_ready = True
    detail = "stub"

    def __init__(self, text: str) -> None:
        self.text = text

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return self.text


def _tone(freq: float, seconds: float = 1.0, sr: int = 16000) -> np.ndarray:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False, dtype=np.float32)
    return (0.25 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class _CapturingLLM:
    def __init__(self, replies: list[str] | None = None) -> None:
        self.kwargs: list[dict[str, Any]] = []
        self.replies = list(replies or ["好的，知道了。"])

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **kwargs: Any) -> LLMResponse:
        self.kwargs.append(dict(kwargs))
        reply = self.replies.pop(0) if self.replies else "好的，知道了。"
        return LLMResponse(reply_text=reply, model_id="stub")


class _CapturingASR:
    is_ready = True
    detail = "stub"

    def __init__(self, text: str) -> None:
        self.text = text
        self.pcms: list[np.ndarray] = []

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        self.pcms.append(np.array(pcm, copy=True))
        return self.text


async def _make_voiceprint_sm(
    tmp_path: Path,
    llm: Any,
    asr_text: str,
    *,
    with_provider: bool = True,
    asr: Any | None = None,
    configure: Any = None,
):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    if configure is not None:
        configure(cfg)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    tts = _VoiceStubTTS()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=asr or _ScriptedTextASR(asr_text),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )
    if with_provider:
        sm.voiceprint = VoiceprintEngine(cfg, provider=_ToneVoiceprintProvider())
    return sm, repo, tts


@pytest.mark.asyncio
async def test_voiceprint_identity_flows_to_llm_logs_and_dialogues(tmp_path: Path):
    """AC-4: voiceprint match passes speaker id/name/role to LLM and persists them in dialogue_logs."""
    llm = _CapturingLLM()
    sm, repo, _ = await _make_voiceprint_sm(tmp_path, llm, "讲个笑话")
    mom = await repo.create_speaker(name="妈妈", role="adult_female", embedding=[1.0, 0.0, 0.0])
    dad = await repo.create_speaker(name="爸爸", role="elderly", embedding=[0.0, 1.0, 0.0])

    res = await sm.handle_audio_utterance(_tone(220.0), sample_rate=16000, source="ptt")
    assert res["route"] == "llm"
    assert res["speaker"] == "adult"
    assert res["speaker_id"] == mom["id"]
    assert res["speaker_role"] == "adult_female"
    assert res["speaker_name"] == "妈妈"
    assert llm.kwargs[0]["speaker_kind"] == "adult"
    assert llm.kwargs[0]["speaker_role"] == "adult_female"
    assert llm.kwargs[0]["speaker_name"] == "妈妈"
    assert "妈妈" in llm.kwargs[0]["speaker_hint"]
    assert sm.last_speaker_info["speaker_id"] == mom["id"]

    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["speaker_id"] == mom["id"]
    assert logs[0]["speaker_role"] == "adult_female"
    assert logs[0]["speaker_name"] == "妈妈"
    assert logs[0]["speaker_kind"] == "adult"

    # Elderly enrolled member gets the respectful/slow tone role and stays adult-kind.
    sm.asr = _ScriptedTextASR("为什么天空是蓝色的")  # type: ignore[assignment]
    res2 = await sm.handle_audio_utterance(_tone(440.0), sample_rate=16000, source="ptt")
    assert res2["route"] == "llm"
    assert res2["speaker"] == "adult"
    assert res2["speaker_id"] == dad["id"]
    assert res2["speaker_role"] == "elderly"
    assert llm.kwargs[1]["speaker_role"] == "elderly"
    assert "放慢" in llm.kwargs[1]["speaker_hint"]
    assert "尊重" in llm.kwargs[1]["speaker_hint"]
    logs2 = await repo.list_dialogues(limit=5)
    assert logs2[0]["speaker_role"] == "elderly"
    assert logs2[0]["speaker_name"] == "爸爸"


@pytest.mark.asyncio
async def test_voiceprint_child_role_passes_child_tone_and_caps_reply(tmp_path: Path):
    llm = _CapturingLLM(["第一句。第二句！第三句？"])
    sm, repo, tts = await _make_voiceprint_sm(tmp_path, llm, "鹅鹅鹅")
    child = await repo.create_speaker(name="宝宝", role="child", embedding=[1.0, 0.0, 0.0])

    res = await sm.handle_audio_utterance(_tone(220.0), sample_rate=16000, source="ptt")
    assert res["route"] == "llm"
    assert res["speaker"] == "toddler"
    assert res["speaker_id"] == child["id"]
    assert res["speaker_role"] == "child"
    assert llm.kwargs[0]["speaker_role"] == "child"
    assert "1到2句" in llm.kwargs[0]["speaker_hint"]
    assert tts.spoken[-1] == "第一句。第二句！"
    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["speaker_id"] == child["id"]
    assert logs[0]["speaker_role"] == "child"
    assert logs[0]["speaker_kind"] == "toddler"


@pytest.mark.asyncio
async def test_dedupe_cache_is_isolated_by_speaker_identity(tmp_path: Path):
    llm = _CapturingLLM(["好的，今天晴。"])
    sm, repo, _ = await _make_voiceprint_sm(tmp_path, llm, "今天天气怎么样")
    mom = await repo.create_speaker(name="妈妈", role="adult_female", embedding=[1.0, 0.0, 0.0])
    dad = await repo.create_speaker(name="爸爸", role="adult_male", embedding=[0.0, 1.0, 0.0])

    first = await sm.handle_audio_utterance(_tone(220.0), sample_rate=16000, source="web_ptt")
    assert first["route"] == "llm"
    assert len(llm.kwargs) == 1

    # Same sentence from a different family member must NOT hit the first member's dedupe cache.
    dad_res = await sm.handle_audio_utterance(_tone(440.0), sample_rate=16000, source="web_ptt")
    assert dad_res["route"] == "llm"
    assert dad_res["speaker_id"] == dad["id"]
    assert len(llm.kwargs) == 2

    # Repeating within the window as the same member is still deduped.
    repeat = await sm.handle_audio_utterance(_tone(220.0), sample_rate=16000, source="web_ptt")
    assert repeat["dropped"] is True
    assert repeat["reason"] == "noise_repeat"
    assert len(llm.kwargs) == 2

    dropped = await repo.list_dialogues(limit=5, status="dropped")
    assert dropped[0]["speaker_id"] == mom["id"]
    assert dropped[0]["speaker_role"] == "adult_female"
    assert dropped[0]["speaker_name"] == "妈妈"


@pytest.mark.asyncio
async def test_interleaved_speaker_is_dropped_before_asr_in_conversation_stream(tmp_path: Path):
    """AC-2/AC-3: A speaks, B interjects; ASR only receives A's audio and never A+B concatenated."""
    llm = _CapturingLLM(["好的，知道了。"])
    asr = _CapturingASR("讲个笑话")

    def _configure(cfg: AppConfig) -> None:
        cfg.companion.utterance_merge_gap_ms = 120
        cfg.companion.utterance_semantic_endpoint_enabled = False
        cfg.companion.utterance_late_merge_sec = 0.0

    sm, _, _ = await _make_voiceprint_sm(
        tmp_path, llm, "讲个笑话", asr=asr, configure=_configure
    )
    vad = _FakeVAD()
    im = AudioInputManager(sm.config, sm, _FakeKWS(), vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="wake")

    seg_a = _tone(220.0, 0.72)
    seg_b = _tone(440.0, 0.72)
    vad.segment = seg_a
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.02)
    vad.segment = seg_b
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))

    deadline = time.monotonic() + 2.0
    while not asr.pcms and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert len(asr.pcms) == 1
    assert asr.pcms[0].size == seg_a.size
    assert np.allclose(asr.pcms[0], seg_a)
    await asyncio.sleep(0.1)
    assert len(asr.pcms) == 1
    assert im._stream_owners.get("c1") is not None
    im.stop_continuous_client("c1")
    await sm.shutdown()


@pytest.mark.asyncio
async def test_missing_voiceprint_model_degrades_to_legacy_f0_without_crash(tmp_path: Path):
    """AC-3: missing model keeps startup/flow working, is_ready=False, falls back to classify_speaker."""
    llm = _CapturingLLM()
    sm, repo, _ = await _make_voiceprint_sm(
        tmp_path, llm, "讲个笑话", with_provider=False
    )
    assert sm.voiceprint.is_ready is False
    assert sm.voiceprint.detail

    res = await sm.handle_audio_utterance(_tone(135.0), sample_rate=16000, source="ptt")
    assert res["route"] == "llm"
    assert res["speaker"] == "adult"
    assert res["speaker_id"] is None
    assert res["speaker_role"] == "adult"
    assert llm.kwargs[0]["speaker_role"] == "adult"
    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["speaker_kind"] == "adult"
    assert logs[0]["speaker_id"] is None
    assert logs[0]["speaker_role"] == "adult"
