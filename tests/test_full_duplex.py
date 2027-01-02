"""Verify full-duplex priority queueing, P0 preemption, media breakpoints, and background tasks."""

from __future__ import annotations

import asyncio
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.ai.fast_router import FastAction, action_priority, route_fast_path
from app.ai.llm import LLMResponse
from app.audio.echo_gate import PlaybackReference, looks_like_self_echo, suppress_playback_echo
from app.audio.input_manager import AudioInputManager
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.audio.work_queue import (
    PRIORITY_CONTROL,
    PRIORITY_DIALOGUE,
    PRIORITY_FAST,
    PriorityTurnGate,
    WorkingMemory,
)
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary


class _StubTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(
        self, text: str, *, speed: float | None = None, poetic: bool = False
    ) -> tuple[np.ndarray, int]:
        self.spoken.append(text)
        return np.full(1600, 0.05, dtype=np.float32), 16000


class _StubASR:
    is_ready = True
    detail = "stub"

    def __init__(self, text: str = "你好") -> None:
        self.text = text
        self.calls = 0

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls += 1
        return self.text


class _ScriptedLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.first_entered = asyncio.Event()
        self.release_first = asyncio.Event()

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
        self.calls.append(user_text)
        if len(self.calls) == 1:
            self.first_entered.set()
            await self.release_first.wait()
        return LLMResponse(reply_text=f"答复：{user_text}")


class _SimpleLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
        self.calls.append(user_text)
        return LLMResponse(reply_text=f"答复：{user_text}")


class _StubFetcher:
    def __init__(self, track: dict[str, Any] | None) -> None:
        self.track = track
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def search_and_cache(self, query: str, *, category: str = "song") -> dict[str, Any] | None:
        self.started.set()
        await self.release.wait()
        return self.track


def _write_wav(path: Path, duration_sec: float = 3.0, sr: int = 16000) -> None:
    samples = (np.sin(np.linspace(0, 400, int(duration_sec * sr))) * 8000).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


async def _build_sm(
    tmp_path: Path,
    *,
    llm: Any = None,
    asr: Any = None,
    tts: Any = None,
    player: AudioPlayer | None = None,
    fetcher: Any = None,
    events: list[tuple[str, dict[str, Any]]] | None = None,
    seed_poems: bool = False,
) -> tuple[InteractionStateMachine, Repository, AppConfig]:
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=seed_poems)
    repo = Repository(cfg.db_path)

    async def _on_event(event: str, data: dict[str, Any]) -> None:
        if events is not None:
            events.append((event, data))

    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=fetcher or BilibiliFetcher(cfg, repo),
        player=player or AudioPlayer(cfg, sink=NullAudioSink()),
        asr=asr or _StubASR(),
        tts=tts or _StubTTS(),
        llm=llm or _SimpleLLM(),
        on_event=_on_event,
    )
    return sm, repo, cfg


def test_fast_router_priority_and_pending_resume_confirmation():
    assert action_priority(None) == PRIORITY_DIALOGUE
    assert action_priority(FastAction(kind="playback_control")) == PRIORITY_CONTROL
    assert action_priority(FastAction(kind="play_track")) == PRIORITY_FAST

    resume = route_fast_path("继续播放刚才的音乐", [])
    assert resume is not None and resume.kind == "resume_suspended_media"
    assert action_priority(resume) == PRIORITY_CONTROL

    assert route_fast_path("继续播放", []).params["action"] == "resume"

    confirm = route_fast_path("放吧", [], has_pending_action=True)
    assert confirm is not None and confirm.kind == "confirm_pending_action"
    cancel = route_fast_path("算了", [], has_pending_action=True)
    assert cancel is not None and cancel.kind == "cancel_pending_action"

    # Plain "好的" must not resume suspended media; explicit playback phrasing does.
    assert route_fast_path("好的", [], has_suspended_media=True) is None
    resumed = route_fast_path("播放", [], has_suspended_media=True)
    assert resumed is not None and resumed.kind == "resume_suspended_media"


def test_working_memory_ttl_and_notifications():
    memory = WorkingMemory(media_ttl_sec=0.02, pending_ttl_sec=0.02)
    memory.set_suspended_media({"current_track": {"title": "小燕子"}, "position_sec": 12.5})
    memory.set_pending_action({"kind": "play_track", "title": "孤勇者"})
    memory.add_notification({"kind": "search_ready", "text": "找到了"})
    assert memory.get_suspended_media()["position_sec"] == 12.5
    assert memory.get_pending_action()["title"] == "孤勇者"
    assert memory.peek_notifications()[0]["text"] == "找到了"
    popped = memory.pop_notifications()
    assert len(popped) == 1 and memory.peek_notifications() == []

    memory.remember_turn("你好", "你好呀")
    assert memory.recent_turns[0]["reply"] == "你好呀"

    time.sleep(0.04)
    assert memory.get_suspended_media() is None
    assert memory.get_pending_action() is None


@pytest.mark.asyncio
async def test_priority_turn_gate_orders_p1_before_p2_and_fifo_within_p2():
    gate = PriorityTurnGate()
    order: list[str] = []

    async def _hold() -> None:
        await gate.acquire(PRIORITY_DIALOGUE)
        order.append("active")
        await asyncio.sleep(0.05)
        await gate.release()

    async def _waiter(name: str, prio: int) -> None:
        await gate.acquire(prio)
        try:
            order.append(name)
        finally:
            await gate.release()

    active = asyncio.create_task(_hold())
    await asyncio.sleep(0.005)
    w1 = asyncio.create_task(_waiter("p2-first", PRIORITY_DIALOGUE))
    await asyncio.sleep(0)
    w2 = asyncio.create_task(_waiter("p1", PRIORITY_FAST))
    await asyncio.sleep(0)
    w3 = asyncio.create_task(_waiter("p2-second", PRIORITY_DIALOGUE))
    await asyncio.sleep(0.01)
    assert gate.pending_count == 3
    priorities = [item["priority"] for item in gate.queue_snapshot]
    assert priorities == sorted(priorities)
    await asyncio.gather(active, w1, w2, w3)
    assert order == ["active", "p1", "p2-first", "p2-second"]


@pytest.mark.asyncio
async def test_priority_turn_gate_cancel_waiters_clears_pending_queue():
    gate = PriorityTurnGate()
    await gate.acquire(PRIORITY_DIALOGUE)

    async def _waiter() -> None:
        await gate.acquire(PRIORITY_DIALOGUE)

    waiter = asyncio.create_task(_waiter())
    await asyncio.sleep(0)
    assert gate.pending_count == 1
    assert gate.cancel_waiters() == 1
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert gate.pending_count == 0
    await gate.release()
    assert gate.locked is False


def test_echo_gate_reference_and_text_filtering():
    ref = PlaybackReference()
    tone = np.full(800, 0.05, dtype=np.float32)
    ref.append(tone, 16000, 1, gain=0.5)
    assert ref.recent_samples(1.0).size == 800
    assert ref.recent_rms(1.0) > 0.01

    rng = np.random.default_rng(7)
    ref_sig = (rng.standard_normal(3000) * 0.1).astype(np.float32)
    mic_len = 680
    lag = 400
    seg = ref_sig[ref_sig.size - lag - mic_len : ref_sig.size - lag]
    mic_echo = (0.5 * seg).astype(np.float32)
    est = suppress_playback_echo(mic_echo, ref_sig)
    assert est.echo_dominated is True
    assert abs(est.lag_samples - lag) <= 4
    assert abs(est.gain - 0.5) < 0.05
    assert est.residual_rms < est.mic_rms * 0.2

    user_voice = (rng.standard_normal(mic_len) * 0.35).astype(np.float32)
    est_mixed = suppress_playback_echo(mic_echo + user_voice, ref_sig)
    assert est_mixed.echo_dominated is False

    assert looks_like_self_echo("床前明月光疑是地上霜", "床前明月光，疑是地上霜。") is True
    assert looks_like_self_echo("疑是地上霜", "床前明月光，疑是地上霜。") is True
    assert looks_like_self_echo("暂停", "好的，那我们先暂停一下故事吧") is False
    assert looks_like_self_echo("今天天气怎么样", "床前明月光，疑是地上霜。") is False


@pytest.mark.asyncio
async def test_state_machine_queues_p2_and_lets_p1_fast_action_run_first(tmp_path: Path):
    events: list[tuple[str, dict[str, Any]]] = []
    llm = _ScriptedLLM()
    player = AudioPlayer(AppConfig(), sink=NullAudioSink())
    sm, _, _ = await _build_sm(
        tmp_path, llm=llm, player=player, events=events, seed_poems=True
    )
    preempt_calls = 0
    original_preempt = sm._preempt_active_turn

    async def _count_preempt() -> None:
        nonlocal preempt_calls
        preempt_calls += 1
        await original_preempt()

    sm._preempt_active_turn = _count_preempt  # type: ignore[method-assign]

    first = asyncio.create_task(sm.handle_text_command("今天天气怎么样"))
    await asyncio.wait_for(llm.first_entered.wait(), timeout=1.0)

    second = asyncio.create_task(sm.handle_text_command("讲个故事吧"))
    await asyncio.sleep(0.02)
    third = asyncio.create_task(sm.handle_text_command("鹅鹅鹅"))
    await asyncio.sleep(0.05)

    queued = sm.memory.get_pending_turns()
    transcripts = [item["transcript"] for item in queued]
    assert "讲个故事吧" in transcripts and "鹅鹅鹅" in transcripts
    assert any(event == "task_queued" for event, _ in events)

    llm.release_first.set()
    res1, res2, res3 = await asyncio.gather(first, second, third)
    assert res1["route"] == "llm"
    assert res2["route"] == "llm"
    assert res3["route"] == "fast" and res3["action"] == "toddler_utterance"
    assert llm.calls == ["今天天气怎么样", "讲个故事吧"]
    assert preempt_calls == 0

    started = [data["transcript"] for event, data in events if event == "task_started"]
    assert started == ["鹅鹅鹅", "讲个故事吧"]
    assert player.snapshot.duck == pytest.approx(1.0)
    await player.interrupt()
    await sm.shutdown()


@pytest.mark.asyncio
async def test_barge_in_cancels_queued_turns_so_stale_speech_never_replays(tmp_path: Path):
    llm = _ScriptedLLM()
    sm, _, _ = await _build_sm(tmp_path, llm=llm)
    active = asyncio.create_task(sm.handle_text_command("今天天气怎么样"))
    await asyncio.wait_for(llm.first_entered.wait(), timeout=1.0)
    queued = asyncio.create_task(sm.handle_text_command("讲个故事吧"))
    for _ in range(50):
        if sm._gate.pending_count:
            break
        await asyncio.sleep(0.01)
    assert sm._gate.pending_count == 1

    await sm.interrupt_for_barge_in()
    for task in (active, queued):
        with pytest.raises(asyncio.CancelledError):
            await task
    assert llm.calls == ["今天天气怎么样"]
    assert sm.memory.get_pending_turns() == []
    assert sm._gate.locked is False
    await sm.shutdown()


@pytest.mark.asyncio
async def test_interrupt_all_cancels_active_and_queued_turns_and_returns_idle(tmp_path: Path):
    llm = _ScriptedLLM()
    sm, _, _ = await _build_sm(tmp_path, llm=llm)
    active = asyncio.create_task(sm.handle_text_command("今天天气怎么样"))
    await asyncio.wait_for(llm.first_entered.wait(), timeout=1.0)
    queued = asyncio.create_task(sm.handle_text_command("讲个故事吧"))
    for _ in range(50):
        if sm._gate.pending_count:
            break
        await asyncio.sleep(0.01)

    await sm.interrupt_all()
    for task in (active, queued):
        with pytest.raises(asyncio.CancelledError):
            await task
    assert sm.state == "IDLE"
    assert sm.is_speaking is False
    assert sm.memory.get_pending_turns() == []
    assert sm._gate.locked is False
    await sm.shutdown()


@pytest.mark.asyncio
async def test_p0_control_preempts_active_turn_and_cancels_it(tmp_path: Path):
    llm = _ScriptedLLM()
    sm, _, _ = await _build_sm(tmp_path, llm=llm)
    active = asyncio.create_task(sm.handle_text_command("今天天气怎么样"))
    await asyncio.wait_for(llm.first_entered.wait(), timeout=1.0)

    p0 = await asyncio.wait_for(sm.handle_text_command("暂停"), timeout=1.0)
    assert p0["route"] == "fast"
    assert p0["action"] == "playback:pause"
    assert llm.calls == ["今天天气怎么样"]

    with pytest.raises(asyncio.CancelledError):
        await active
    await sm.shutdown()


@pytest.mark.asyncio
async def test_music_suspends_on_answer_and_resumes_from_breakpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import app.audio.player as player_mod

    monkeypatch.setattr(player_mod, "get_ffmpeg_exe", lambda: None)
    wav_path = tmp_path / "song.wav"
    _write_wav(wav_path, duration_sec=3.0)
    events: list[tuple[str, dict[str, Any]]] = []
    player = AudioPlayer(AppConfig(), sink=NullAudioSink(simulate_realtime=True))
    sm, _, _ = await _build_sm(tmp_path, player=player, events=events)
    track = {
        "id": 1,
        "title": "小燕子",
        "category": "song",
        "audio_path": str(wav_path),
        "duration_sec": 3.0,
    }
    await player.play_queue([track], prefer_mode="audio")
    deadline = time.monotonic() + 2.0
    while player.snapshot.position_sec < 0.18 and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    saved_pos = player.snapshot.position_sec
    assert saved_pos >= 0.18
    assert player.snapshot.status == "playing"

    result = await sm.handle_text_command("你好")
    assert result["route"] == "llm"
    assert player.snapshot.status == "suspended"
    suspended = sm.memory.get_suspended_media()
    assert suspended is not None
    assert suspended["current_track"]["title"] == "小燕子"
    assert suspended["position_sec"] >= saved_pos - 0.05
    assert any(event == "media_suspended" for event, _ in events)
    assert sm.memory.recent_turns

    resumed = await sm.handle_text_command("继续播放刚才的音乐")
    assert resumed["route"] == "fast"
    assert resumed["action"] == "resume_suspended_media"
    assert resumed["ok"] is True
    assert sm.memory.get_suspended_media() is None
    assert player.snapshot.status == "playing"
    deadline = time.monotonic() + 2.0
    while player.snapshot.position_sec <= saved_pos + 0.05 and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert player.snapshot.position_sec > saved_pos + 0.05
    assert sm.memory.get_pending_turns() == []
    await player.interrupt()
    await sm.shutdown()


@pytest.mark.asyncio
async def test_explicit_new_play_clears_old_suspended_snapshot(tmp_path: Path):
    wav_old = tmp_path / "old.wav"
    wav_new = tmp_path / "new.wav"
    _write_wav(wav_old, duration_sec=2.0)
    _write_wav(wav_new, duration_sec=2.0)
    player = AudioPlayer(AppConfig(), sink=NullAudioSink())
    sm, _, _ = await _build_sm(tmp_path, player=player)
    old_track = {
        "id": 1,
        "title": "旧歌",
        "category": "song",
        "audio_path": str(wav_old),
        "duration_sec": 2.0,
    }
    new_track = {
        "id": 2,
        "title": "新歌",
        "category": "song",
        "audio_path": str(wav_new),
        "duration_sec": 2.0,
    }
    player.restore_suspended_media({"current_track": old_track, "position_sec": 1.0})
    sm.memory.set_suspended_media({"current_track": old_track, "position_sec": 1.0})

    await sm._execute_fast_action(
        FastAction(kind="play_track", params={"track": new_track, "prefer_mode": "audio"}),
        "放一首新歌",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert sm.memory.get_suspended_media() is None
    assert player.get_suspended_media() is None
    deadline = time.monotonic() + 1.0
    while player.snapshot.current_track is None and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert player.snapshot.current_track is not None
    assert player.snapshot.current_track["title"] == "新歌"
    await player.interrupt()
    await sm.shutdown()


@pytest.mark.asyncio
async def test_explicit_search_plays_immediately_without_background_task(tmp_path: Path):
    wav_path = tmp_path / "found.wav"
    _write_wav(wav_path, duration_sec=2.0)
    found = {
        "id": 9,
        "title": "孤勇者",
        "category": "song",
        "audio_path": str(wav_path),
        "duration_sec": 2.0,
    }
    fetcher = _StubFetcher(found)
    fetcher.release.set()
    player = AudioPlayer(AppConfig(), sink=NullAudioSink())
    sm, _, _ = await _build_sm(tmp_path, player=player, fetcher=fetcher)

    result = await sm._search_and_play_online("孤勇者", category="song", announce=False)
    assert result["action"] == "search_cached_and_played"
    assert result["title"] == "孤勇者"
    assert not sm.memory.background_tasks
    assert sm.memory.get_pending_action() is None
    deadline = time.monotonic() + 1.0
    while player.snapshot.current_track is None and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert player.snapshot.current_track is not None
    assert player.snapshot.current_track["title"] == "孤勇者"
    await player.interrupt()
    await sm.shutdown()


@pytest.mark.asyncio
async def test_asr_self_echo_is_filtered_after_tts(tmp_path: Path):
    llm = _ScriptedLLM()
    asr = _StubASR(text="床前明月光疑是地上霜")
    sm, _, _ = await _build_sm(tmp_path, llm=llm, asr=asr)
    await sm.speak("床前明月光，疑是地上霜。")
    result = await sm.handle_audio_utterance(
        np.full(8000, 0.05, dtype=np.float32), sample_rate=16000, source="web_ptt"
    )
    assert result["status"] == "ignored_self_echo"
    assert llm.calls == []
    await sm.shutdown()


class _Snap:
    def __init__(self, status: str = "idle") -> None:
        self.status = status
        self.duck = 1.0
        self.current_track = None


class _DuckablePlayer:
    def __init__(self, status: str = "playing") -> None:
        self.snapshot = _Snap(status)
        self.playback_reference = None

    def set_duck(self, level: float) -> float:
        self.snapshot.duck = level
        return level


class _MiniSM:
    def __init__(self, *, state: str = "IDLE", player_status: str = "idle") -> None:
        self.state = state
        self.is_speaking = False
        self._echo_unlock_at = 0.0
        self.player = _DuckablePlayer(player_status)
        self.asr = _StubASR()
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.utterances: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self.barge_ins = 0

    async def interrupt_for_barge_in(self) -> None:
        self.barge_ins += 1
        self.player.snapshot.status = "idle"
        self.is_speaking = False

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    async def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state

    async def handle_audio_utterance(
        self, pcm: np.ndarray, sample_rate: int = 16000, source: str = ""
    ) -> dict[str, Any]:
        self.utterances.append({"source": source, "pcm": pcm})
        if self.results:
            return self.results.pop(0)
        return {"route": "fast", "action": "playback:pause", "conversation_continue": False}


class _MiniVAD:
    def __init__(self, segment: np.ndarray | None = None) -> None:
        self.segment = segment
        self.feed_calls = 0

    def reset(self) -> None:
        pass

    def has_speech(self, pcm: np.ndarray) -> bool:
        return bool(np.max(np.abs(pcm)) > 0.01)

    def feed(self, pcm: np.ndarray) -> list[np.ndarray]:
        self.feed_calls += 1
        if self.segment is not None:
            out = self.segment
            self.segment = None
            return [out]
        return []

    def flush(self) -> list[np.ndarray]:
        return []


class _MiniKWS:
    is_ready = True

    def __init__(self, hit: str | None = None) -> None:
        self.hit = hit

    def reset(self) -> None:
        pass

    def accept_waveform(self, pcm: np.ndarray, sample_rate: int = 16000) -> str | None:
        return self.hit


def _mini_manager(sm: _MiniSM, vad: _MiniVAD) -> AudioInputManager:
    return AudioInputManager(AppConfig(), sm, _MiniKWS(), vad)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_background_music_tool_plays_online_instrumental_not_poem(tmp_path: Path):
    wav_path = tmp_path / "bgm.wav"
    _write_wav(wav_path, duration_sec=2.0)
    found = {
        "id": 99,
        "title": "轻柔学习背景音乐 纯音乐",
        "category": "song",
        "audio_path": str(wav_path),
        "duration_sec": 2.0,
        "lyrics_text": "",
    }
    fetcher = _StubFetcher(found)
    fetcher.release.set()
    player = AudioPlayer(AppConfig(), sink=NullAudioSink())
    sm, _, _ = await _build_sm(tmp_path, player=player, fetcher=fetcher)

    result = await sm._execute_llm_tool(
        "play_background_music",
        {},
        transcript="找一下学习用的音乐当背景音乐",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert result["ok"] is True
    assert result["source"] == "online"
    assert result["title"] == "轻柔学习背景音乐 纯音乐"
    deadline = time.monotonic() + 1.0
    while player.snapshot.current_track is None and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert player.snapshot.current_track is not None
    assert player.snapshot.current_track["category"] == "song"
    assert sm._should_continue_conversation(
        {"route": "llm", "reply": "好了", "tools": [{"tool": "play_background_music", "result": result}]}
    ) is False
    await player.interrupt()
    await sm.shutdown()


@pytest.mark.asyncio
async def test_barge_in_interrupt_keeps_breakpoint_for_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Wake-word barge-in must silence audio without losing the resumable song."""
    import app.audio.player as player_mod

    monkeypatch.setattr(player_mod, "get_ffmpeg_exe", lambda: None)
    wav_path = tmp_path / "song.wav"
    _write_wav(wav_path, duration_sec=3.0)
    player = AudioPlayer(AppConfig(), sink=NullAudioSink(simulate_realtime=True))
    sm, _, _ = await _build_sm(tmp_path, player=player)
    track = {
        "id": 1,
        "title": "小燕子",
        "category": "song",
        "audio_path": str(wav_path),
        "duration_sec": 3.0,
    }
    await player.play_queue([track], prefer_mode="audio")
    deadline = time.monotonic() + 2.0
    while player.snapshot.position_sec < 0.18 and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert player.snapshot.status == "playing"

    await sm._ensure_music_suspended()
    suspended = sm.memory.get_suspended_media()
    assert suspended is not None and suspended["current_track"]["title"] == "小燕子"
    saved_pos = float(suspended["position_sec"])

    await sm.interrupt_for_barge_in()
    assert player.snapshot.status == "idle"
    assert sm.memory.get_suspended_media() is not None
    assert player.get_suspended_media() is not None

    resumed = await sm._resume_suspended_media_action()
    assert resumed["ok"] is True
    assert resumed["title"] == "小燕子"
    assert float(resumed["position_sec"]) == pytest.approx(saved_pos, abs=0.05)
    assert player.snapshot.status == "playing"
    await player.interrupt()
    await sm.shutdown()


@pytest.mark.asyncio
async def test_media_barge_in_requires_wake_word_and_idle_requires_wake():
    # Media playing + no wake word: background chatter must never start a turn.
    segment = np.full(8000, 0.05, dtype=np.float32)
    sm = _MiniSM(state="PLAYING_MEDIA", player_status="playing")
    vad = _MiniVAD(segment)
    im = _mini_manager(sm, vad)
    im.start_continuous_client("c1")
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.03)
    assert sm.utterances == []
    assert sm.player.snapshot.duck == pytest.approx(1.0)

    # Wake word during media playback preempts: silence now, then listen for the new task.
    wake_sm = _MiniSM(state="SPEAKING", player_status="speaking")
    wake_sm.is_speaking = True
    wake_im = AudioInputManager(
        AppConfig(), wake_sm, _MiniKWS(hit="白猫白猫"), _MiniVAD()  # type: ignore[arg-type]
    )
    wake_im.start_continuous_client("c3")
    await wake_im.feed_continuous_chunk("c3", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.03)
    assert wake_sm.barge_ins == 1
    assert wake_sm.state == "LISTENING"
    assert any(event == "wake_detected" for event, _ in wake_sm.events)

    # IDLE (not woken) must only run wake-word detection, never treat speech as a command.
    idle_sm = _MiniSM(state="IDLE", player_status="idle")
    idle_vad = _MiniVAD(np.full(8000, 0.05, dtype=np.float32))
    idle_im = _mini_manager(idle_sm, idle_vad)
    idle_im.start_continuous_client("c2")
    await idle_im.feed_continuous_chunk("c2", np.full(682, 0.05, dtype=np.float32))
    await asyncio.sleep(0.03)
    assert idle_sm.utterances == []
    im.stop_continuous_client("c1")
    wake_im.stop_continuous_client("c3")
    idle_im.stop_continuous_client("c2")


class _LengthAwareASR:
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.calls: list[int] = []

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls.append(int(pcm.size))
        return "第一段" if pcm.size < 4000 else "第一段第二段"


@pytest.mark.asyncio
async def test_stream_fragment_during_thinking_restarts_as_one_merged_turn(tmp_path: Path):
    llm = _ScriptedLLM()
    asr = _LengthAwareASR()
    sm, _, cfg = await _build_sm(tmp_path, llm=llm, asr=asr)
    cfg.companion.utterance_merge_gap_ms = 20
    cfg.companion.utterance_semantic_endpoint_enabled = False
    cfg.companion.utterance_late_merge_sec = 3.0
    vad = _MiniVAD()
    im = AudioInputManager(cfg, sm, _MiniKWS(), vad)  # type: ignore[arg-type]
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="wake")

    vad.segment = np.full(3200, 0.05, dtype=np.float32)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    await asyncio.wait_for(llm.first_entered.wait(), timeout=1.0)
    assert sm.state == "THINKING"

    vad.segment = np.full(1600, 0.05, dtype=np.float32)
    await im.feed_continuous_chunk("c1", np.full(682, 0.05, dtype=np.float32))
    for _ in range(100):
        if len(llm.calls) >= 2 and sm.state != "THINKING":
            break
        await asyncio.sleep(0.02)
    assert llm.calls == ["第一段", "第一段第二段"]
    assert asr.calls[-1] == 4800
    im.stop_continuous_client("c1")
    await sm.shutdown()


@pytest.mark.asyncio
async def test_conversation_activation_ducks_music_and_timeout_restores_without_stopping_it():
    cfg = AppConfig()
    cfg.companion.continuous_conversation_enabled = True
    cfg.companion.continuous_conversation_timeout_sec = 60
    sm = _MiniSM(state="IDLE", player_status="playing")
    im = AudioInputManager(cfg, sm, _MiniKWS(), _MiniVAD())  # type: ignore[arg-type]
    im.start_continuous_client("c1")
    await im._arm_conversation("c1", via="wake")
    assert sm.player.snapshot.duck == pytest.approx(0.28)

    # A new task returns ignored -> restores volume and leaves conversation active.
    await im._after_turn_result("c1", {"status": "ignored_filler"}, via="wake", from_stream=True)
    assert sm.player.snapshot.duck == pytest.approx(1.0)
    assert im.conversation_active is True

    await im._arm_conversation("c1", via="wake")
    await im._end_conversation(reason="timeout", set_idle=True)
    assert im.conversation_active is False
    assert sm.player.snapshot.duck == pytest.approx(1.0)
    assert sm.player.snapshot.status == "playing"


@pytest.mark.asyncio
async def test_ptt_activation_ducks_music_and_restores_when_no_speech():
    sm = _MiniSM(state="IDLE", player_status="playing")
    im = _mini_manager(sm, _MiniVAD())
    await im.start_ptt("c1")
    assert sm.player.snapshot.duck == pytest.approx(0.28)
    # No audio chunks -> stop_ptt treats it as empty and restores full volume.
    res = await im.stop_ptt("c1")
    assert res["status"] == "empty"
    assert sm.player.snapshot.duck == pytest.approx(1.0)
    assert any(event == "media_ducked" for event, _ in sm.events)

    await im.start_ptt("c1")
    im.feed_ptt_chunk("c1", np.zeros(8000, dtype=np.int16).tobytes())
    res = await im.stop_ptt("c1")
    assert res["status"] == "ignored_silence"
    assert sm.player.snapshot.duck == pytest.approx(1.0)
