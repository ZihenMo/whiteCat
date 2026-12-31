"""Tests for state sync (no stuck THINKING), smart next-track, lyrics persistence, and adaptive filler fade-out."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.ai.fast_router import route_fast_path
from app.ai.llm import LLMResponse, ToolInvocation
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary


class _StubASR:
    def __init__(self, text: str = "") -> None:
        self.text = text

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return self.text


class _StubTTS:
    name = "stub"
    is_ready = True

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.spoken.append(text)
        return np.ones(16000, dtype=np.float32) * 0.1, 16000


class _ScriptedLLM:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    async def chat_with_tools(self, text: str, **kwargs: Any) -> LLMResponse:
        self.calls.append({"text": text, **kwargs})
        return await self.handler(text, **kwargs)


def _write_dummy_wav(path: Path, seconds: float = 0.25) -> Path:
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 16000
    samples = np.zeros(int(sr * seconds), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return path


async def _make_sm(tmp_path: Path, llm: Any, *, simulate_realtime: bool = False):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    lib = MediaLibrary(cfg, repo)
    fetcher = BilibiliFetcher(cfg, repo)
    player = AudioPlayer(cfg, sink=NullAudioSink(simulate_realtime=simulate_realtime))
    tts = _StubTTS()
    asr = _StubASR()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=lib,
        fetcher=fetcher,
        player=player,
        asr=asr,  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )
    return cfg, repo, player, tts, sm


@pytest.mark.asyncio
async def test_llm_local_play_track_transitions_out_of_thinking_and_strips_fallback(tmp_path: Path):
    """LLM play_track hitting local library MUST set state=PLAYING_MEDIA and ignore bogus fallback text."""
    wav = _write_dummy_wav(tmp_path / "assets" / "cache" / "juejiang.wav", seconds=2.0)

    async def _handler(text: str, **kwargs: Any) -> LLMResponse:
        tool_exec = kwargs["tool_executor"]
        res = await tool_exec("play_track", {"query": "倔强", "author": "五月天", "category": "music"})
        return LLMResponse(
            reply_text="这个问题我暂时没查到准确信息，换个说法再问我一次吧。",
            tool_calls=[
                ToolInvocation(name="play_track", arguments={"query": "倔强"}, result=res, round_index=1)
            ],
            used_fallback=True,
            model_id="test-model",
            tool_rounds=1,
        )

    cfg, repo, player, _, sm = await _make_sm(tmp_path, _ScriptedLLM(_handler), simulate_realtime=True)
    await repo.create_track(
        title="倔强",
        author="五月天",
        category="music",
        audio_path=str(wav),
        source_type="bilibili_cache",
    )

    res = await sm.handle_text_command("放一下刚才那首")
    assert sm.state == "PLAYING_MEDIA"
    assert "没查到" not in res["reply"]
    assert "倔强" in res["reply"]

    await player.interrupt()


@pytest.mark.asyncio
async def test_smart_next_track_switches_same_author_instead_of_looping(tmp_path: Path):
    """Saying '下一首' on a 1-track queue switches to another local song by the same author."""
    wav1 = _write_dummy_wav(tmp_path / "assets" / "cache" / "juejiang.wav", seconds=2.0)
    wav2 = _write_dummy_wav(tmp_path / "assets" / "cache" / "wenrou.wav", seconds=2.0)

    llm = _ScriptedLLM(lambda text, **kw: None)
    _, repo, player, _, sm = await _make_sm(tmp_path, llm, simulate_realtime=True)
    t1 = await repo.create_track(
        title="倔强", author="五月天", category="music", audio_path=str(wav1), source_type="bilibili_cache"
    )
    t2 = await repo.create_track(
        title="温柔", author="五月天", category="music", audio_path=str(wav2), source_type="bilibili_cache"
    )

    await player.play_single(t1, prefer_mode="audio")
    await asyncio.sleep(0.05)
    assert player.snapshot.current_track["id"] == t1["id"]

    res = await sm.handle_text_command("下一首")
    await asyncio.sleep(0.05)
    assert res["route"] == "fast"
    assert player.snapshot.current_track["id"] == t2["id"]
    assert len(player.snapshot.queue) == 2
    assert llm.calls == []

    await player.interrupt()


@pytest.mark.asyncio
async def test_smart_next_track_hands_off_to_llm_when_only_one_local_song_by_author(tmp_path: Path):
    """When only 1 song by an artist exists locally, '下一首' hands off to LLM with artist context."""
    wav1 = _write_dummy_wav(tmp_path / "assets" / "cache" / "juejiang.wav", seconds=2.0)

    async def _handler(text: str, **kwargs: Any) -> LLMResponse:
        return LLMResponse(reply_text="好的，我帮你找五月天的下一首歌。", model_id="test-model")

    llm = _ScriptedLLM(_handler)
    _, repo, player, _, sm = await _make_sm(tmp_path, llm, simulate_realtime=True)
    t1 = await repo.create_track(
        title="倔强", author="五月天", category="music", audio_path=str(wav1), source_type="bilibili_cache"
    )
    await player.play_single(t1, prefer_mode="audio")
    await asyncio.sleep(0.05)

    res = await sm.handle_text_command("下一首")
    assert res["route"] == "llm"
    assert len(llm.calls) == 1
    assert "五月天" in llm.calls[0].get("context_hint", "")
    assert "倔强" in llm.calls[0].get("context_hint", "")

    await player.interrupt()


@pytest.mark.asyncio
async def test_lyrics_persist_across_queue_replay_and_background_attach(tmp_path: Path):
    """Background lyrics attach must update queue items AND _ensure_track_lyrics must read DB first."""
    wav1 = _write_dummy_wav(tmp_path / "assets" / "cache" / "turan.wav", seconds=2.0)
    llm = _ScriptedLLM(lambda text, **kw: None)
    _, repo, player, _, sm = await _make_sm(tmp_path, llm, simulate_realtime=True)

    t1 = await repo.create_track(
        title="突然好想你",
        author="五月天",
        category="music",
        audio_path=str(wav1),
        source_type="bilibili_cache",
        lyrics_text="",
    )
    lrc = "[00:13.26]最怕空气突然安静\n[00:20.10]最怕朋友突然的关心"
    await repo.update_track(int(t1["id"]), {"lyrics_text": lrc})

    # Even if tid was already attempted, _ensure_track_lyrics must return the DB lyrics
    sm._lyrics_attempted_ids.add(int(t1["id"]))
    restored = await sm._ensure_track_lyrics(t1)
    assert restored is not None
    assert "最怕空气突然安静" in restored["lyrics_text"]

    # Background attach must sync both current_track AND queue[0]
    player.snapshot.queue = [dict(t1)]
    player.snapshot.current_track = dict(t1)
    await player._maybe_attach_lyrics_bg(dict(t1))
    assert "最怕空气突然安静" in player.snapshot.current_track["lyrics_text"]
    assert "最怕空气突然安静" in player.snapshot.queue[0]["lyrics_text"]


def test_adaptive_filler_heuristic_skips_short_chat_and_triggers_for_search_or_long_qa():
    assert InteractionStateMachine._estimate_filler_plan("你好") == (None, 0.0)
    assert InteractionStateMachine._estimate_filler_plan("谢谢你") == (None, 0.0)
    kind, delay = InteractionStateMachine._estimate_filler_plan("帮我找五月天的突然好想你")
    assert kind == "search" and 0.2 <= delay <= 0.6
    kind2, delay2 = InteractionStateMachine._estimate_filler_plan("为什么天空是蓝色的而且傍晚会变红")
    assert kind2 == "think" and 0.6 <= delay2 <= 1.2


@pytest.mark.asyncio
async def test_play_filler_pcm_fades_out_immediately_when_signalled(tmp_path: Path):
    """Filler PCM must fade out smoothly and exit early instead of playing full duration."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    sink = NullAudioSink(simulate_realtime=True)
    player = AudioPlayer(cfg, sink=sink)

    pcm = np.ones(16000 * 3, dtype=np.float32) * 0.5  # 3s buffer
    fade_ev = threading.Event()
    stop_ev = threading.Event()

    async def _trigger_fade():
        await asyncio.sleep(0.08)
        fade_ev.set()

    trigger = asyncio.create_task(_trigger_fade())
    played = await player.play_filler_pcm(pcm, 16000, fade_event=fade_ev, stop_event=stop_ev, lead_in_ms=0.0)
    await trigger
    # Should have exited well before the full 3.0s duration!
    assert played < 1.0


def test_fast_router_artist_works_never_hijacked_by_homonymous_track():
    """'播放五月天的歌' means songs BY 五月天, NEVER a song titled 《五月天》 by another artist."""
    tracks = [
        {"id": 1, "title": "五月天", "author": "火鸡", "category": "music", "is_blacklisted": False},
        {"id": 2, "title": "倔强", "author": "五月天", "category": "music", "is_blacklisted": False},
        {"id": 3, "title": "温柔", "author": "五月天", "category": "music", "is_blacklisted": False},
    ]
    act = route_fast_path("播放五月天的歌吧。", tracks, speaker_kind="adult")
    assert act is not None
    assert act.kind == "play_artist_queue"
    assert [t["title"] for t in act.params["tracks"]] == ["倔强", "温柔"]

    # If no local tracks by that artist exist, MUST return None (hand off to LLM) — never match homonymous song!
    only_homonym = [
        {"id": 1, "title": "五月天", "author": "火鸡", "category": "music", "is_blacklisted": False},
    ]
    assert route_fast_path("播放五月天的歌", only_homonym, speaker_kind="adult") is None

    # '其他/别的' goes to LLM for discovery
    assert route_fast_path("继续播放五月天的其他歌", tracks, speaker_kind="adult") is None


def test_adult_selection_followup_not_misclassified_as_toddler():
    """Follow-ups like '随便这一首随便一首吧' must stay adult even when mic F0 spikes > 350Hz."""
    from app.ai.speaker_age import classify_speaker

    sr = 16000
    t = np.linspace(0, 0.8, int(sr * 0.8), endpoint=False, dtype=np.float32)
    high_pitch = (0.25 * np.sin(2 * np.pi * 400.0 * t)).astype(np.float32)
    prof = classify_speaker(high_pitch, sr, "随便这一首随便一首吧。")
    assert prof.kind == "adult"


@pytest.mark.asyncio
async def test_interrupted_llm_turn_still_persists_dialogue_and_memory(tmp_path: Path, monkeypatch):
    """Barge-in during TTS must not drop the LLM turn from dialogue history or working memory."""
    async def _handler(text: str, **kwargs: Any) -> LLMResponse:
        return LLMResponse(reply_text="周传雄的《青花》这就给你放。", model_id="test-model")

    cfg, repo, player, _, sm = await _make_sm(tmp_path, _ScriptedLLM(_handler))

    async def _cancel_pcm(*args: Any, **kwargs: Any):
        raise asyncio.CancelledError()

    monkeypatch.setattr(player, "play_tts_pcm", _cancel_pcm)
    with pytest.raises(asyncio.CancelledError):
        await sm.handle_text_command("播放周传雄的青花。")

    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["transcript"] == "播放周传雄的青花。"
    assert logs[0]["reply_text"] == "周传雄的《青花》这就给你放。"
    assert logs[0]["route"] == "llm"
    assert any("青花" in t["transcript"] for t in sm.memory.recent_turns)


@pytest.mark.asyncio
async def test_interrupted_fast_turn_still_persists_dialogue_and_memory(tmp_path: Path, monkeypatch):
    """Cancelling a fast-path reply mid-speech must still persist transcript and reply."""
    cfg, repo, player, _, sm = await _make_sm(tmp_path, _ScriptedLLM(_unexpected_llm))

    async def _cancel_pcm(*args: Any, **kwargs: Any):
        raise asyncio.CancelledError()

    monkeypatch.setattr(player, "play_tts_pcm", _cancel_pcm)
    with pytest.raises(asyncio.CancelledError):
        await sm.handle_text_command("今天星期几")

    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["route"] == "fast:datetime"
    assert logs[0]["transcript"] == "今天星期几"
    assert "星期" in logs[0]["reply_text"]
    assert any(t["transcript"] == "今天星期几" for t in sm.memory.recent_turns)


async def _unexpected_llm(text: str, **kwargs: Any) -> LLMResponse:
    raise AssertionError(f"LLM should not be called: {text}")


@pytest.mark.asyncio
async def test_room_dialogue_history_not_wiped_by_speaker_kind_flip(tmp_path: Path):
    """Even if speaker_kind changes between turns, LLM must still receive recent room history."""
    seen_histories: list[list[dict[str, Any]]] = []

    async def _handler(text: str, **kwargs: Any) -> LLMResponse:
        seen_histories.append(list(kwargs.get("history") or []))
        if "周杰伦" in text:
            return LLMResponse(
                reply_text="给你推荐《晴天》《稻香》《告白气球》，你想听哪一首？",
                model_id="test-model",
            )
        return LLMResponse(reply_text="好嘞，放《稻香》。", model_id="test-model")

    _, repo, player, _, sm = await _make_sm(tmp_path, _ScriptedLLM(_handler))
    await sm.handle_text_command("播放一首周杰伦的歌")
    # Simulate a follow-up turn even if acoustic pitch were high
    sr = 16000
    t = np.linspace(0, 0.6, int(sr * 0.6), endpoint=False, dtype=np.float32)
    high_pitch = (0.25 * np.sin(2 * np.pi * 390.0 * t)).astype(np.float32)
    sm.asr = _StubASR("就放吧")  # type: ignore[assignment]
    await sm.handle_audio_utterance(high_pitch, sample_rate=sr, source="ws_test")

    assert len(seen_histories) == 2
    assert any(
        "周杰伦" in (str(m.get("transcript", "")) + str(m.get("reply_text", "")))
        for m in seen_histories[1]
    )
    await player.interrupt()


