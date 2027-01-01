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
from app.ai.llm import LLMResponse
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

    async def interrupt(self) -> None:
        self.interrupts += 1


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
    cfg.companion.continuous_conversation_timeout_sec = 60
    cfg.companion.utterance_merge_gap_ms = 0
    cfg.companion.utterance_semantic_endpoint_enabled = False
    cfg.companion.utterance_late_merge_sec = 0.0
    return AudioInputManager(cfg, sm, _FakeKWS(), vad or _FakeVAD())  # type: ignore[arg-type]


def _pcm16(seconds: float = 0.2, sr: int = 16000) -> bytes:
    return (np.ones(int(seconds * sr), dtype=np.int16) * 1200).tobytes()


def test_dismiss_phrases_route_to_fast_conversation_dismiss():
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
        action = route_fast_path(phrase, [])
        assert action is not None, phrase
        assert action.kind == "conversation_dismiss", phrase
    assert route_fast_path("别退下", []) is None


@pytest.mark.asyncio
async def test_dismiss_random_reply_and_ending_without_llm(tmp_path: Path, monkeypatch, caplog):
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

    class _SpyLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def probe_models(self) -> list[str]:
            return ["qwen4-35b-a3b"]

        async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
            self.calls.append(user_text)
            return LLMResponse(reply_text="不应该调用模型")

    repo = Repository(cfg.db_path)
    tts = _StubTTS()
    llm = _SpyLLM()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_FakeASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )

    caplog.set_level(logging.INFO)
    outcomes: list[str] = []
    for choice in [None, "是！", "喵呜～"]:
        monkeypatch.setattr("app.audio.state_machine.random.choice", lambda seq, c=choice: c)
        res = await sm.handle_text_command("退下吧")
        outcomes.append(res["reply"])
        assert res["route"] == "fast"
        assert res["action"] == "conversation_dismiss"
        assert res["dismissed"] is True
        assert res["conversation_continue"] is False
        assert sm.state == "IDLE"

    assert outcomes == ["", "是！", "喵呜～"]
    assert tts.spoken == ["是！", "喵呜～"]
    assert llm.calls == []
    assert cfg.companion.continuous_conversation_enabled is False
    saved = await repo.get_all_settings()
    assert saved["continuous_conversation_enabled"] is False
    assert any("[ROUTE=fast] action=conversation_dismiss" in rec.message for rec in caplog.records)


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
    im._conversation_timeout_sec = lambda: 5.0  # type: ignore[method-assign]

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
    im._conversation_timeout_sec = lambda: 0.03  # type: ignore[method-assign]

    caplog.set_level(logging.INFO)
    await im._arm_conversation("c1", via="ptt")
    assert im.conversation_active is True
    await asyncio.sleep(0.09)

    assert im.conversation_active is False
    assert sm.state == "IDLE"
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
