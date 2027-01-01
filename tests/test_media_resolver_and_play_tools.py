"""Regression tests for policy-driven local media resolution and the split play_track tool."""

from __future__ import annotations

import asyncio
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.ai.tts.qwen3_tts import Qwen3TTSEngine, sanitize_tts_text
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary
from app.media.pinyin_utils import match_track_by_query
from app.media.resolver import resolve_tracks


class _StubASR:
    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


class _StubTTS:
    name = "stub"
    is_ready = True

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.spoken.append(text)
        return np.zeros(1600, dtype=np.float32), 16000


class _DummyLLM:
    async def chat_with_tools(self, user_text: str, **kwargs: Any):
        raise AssertionError("LLM should not be called in these tests")


def _write_dummy_wav(path: Path, seconds: float = 0.25) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 16000
    samples = np.zeros(int(sr * seconds), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return path


async def _make_sm(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    lib = MediaLibrary(cfg, repo)
    fetcher = BilibiliFetcher(cfg, repo)
    player = AudioPlayer(cfg, sink=NullAudioSink(simulate_realtime=True))
    tts = _StubTTS()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=lib,
        fetcher=fetcher,
        player=player,
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=_DummyLLM(),  # type: ignore[arg-type]
    )
    return cfg, repo, player, tts, sm


def test_lyric_clause_matching_never_crosses_word_boundary_or_categories():
    tracks = [
        {
            "id": 103,
            "title": "小兔子乖乖",
            "author": "儿歌点点",
            "category": "song",
            "lyrics_text": "过了一会儿 大灰狼来了 他想拿小兔子当点心吃。",
            "is_blacklisted": False,
        },
        {
            "id": 82,
            "title": "经典儿童故事",
            "author": "",
            "category": "story",
            "lyrics_text": "",
            "is_blacklisted": False,
        },
    ]
    # '狼来了' must NOT be extracted from '大灰狼来了'.
    assert match_track_by_query("狼来了", tracks, allow_lyrics=True) is None

    story_miss = resolve_tracks("狼来了", tracks, category="story", intent="play")
    assert story_miss.best is None
    assert story_miss.reason in ("no_match", "category_mismatch")

    mismatch = resolve_tracks("小兔子乖乖", tracks, category="story", intent="play")
    assert mismatch.best is None
    assert mismatch.reason == "category_mismatch"
    assert mismatch.alternatives
    assert mismatch.alternatives[0]["category"] == "song"

    story_hit = resolve_tracks("经典儿童故事", tracks, category="story", intent="play")
    assert story_hit.best is not None
    assert story_hit.best.track["category"] == "story"


def test_author_constraint_is_a_hard_filter_with_fuzzy_pinyin_tolerance():
    tracks = [
        {
            "id": 1,
            "title": "青花",
            "author": "周杰伦",
            "category": "music",
            "lyrics_text": "",
            "is_blacklisted": False,
        },
        {
            "id": 2,
            "title": "青花",
            "author": "周传雄",
            "category": "music",
            "lyrics_text": "",
            "is_blacklisted": False,
        },
    ]
    # Correct artist picks the right track.
    ok = resolve_tracks("青花", tracks, category="music", author="周传雄", intent="play")
    assert ok.best is not None and ok.best.track["id"] == 2
    # Homophone ASR artist still matches through fuzzy pinyin.
    asr = resolve_tracks("青花", tracks, category="music", author="周从雄", intent="play")
    assert asr.best is not None and asr.best.track["id"] == 2
    # Wrong artist must not silently return another singer's track of the same title.
    bad = resolve_tracks("青花", tracks, category="music", author="五月天", intent="play")
    assert bad.best is None
    assert bad.reason == "author_mismatch"


@pytest.mark.asyncio
async def test_play_track_story_request_never_plays_matched_song(tmp_path: Path):
    cfg, repo, player, _, sm = await _make_sm(tmp_path)
    song_wav = _write_dummy_wav(tmp_path / "assets" / "cache" / "bunny.wav", seconds=1.0)
    await repo.create_track(
        title="小兔子乖乖",
        author="儿歌点点",
        category="song",
        audio_path=str(song_wav),
        lyrics_text="过了一会儿 大灰狼来了 他想拿小兔子当点心吃。",
        source_type="bilibili_cache",
    )
    calls: dict[str, Any] = {}

    async def _fake_search(query: str, **kwargs: Any):
        calls["query"] = query
        calls.update(kwargs)
        return None

    sm.fetcher.search_and_cache = _fake_search  # type: ignore[assignment]

    res = await sm._execute_llm_tool(
        "play_track",
        {"query": "狼来了", "category": "story"},
        transcript="讲一点长一点的故事。",
        raw_pcm=None,
        sample_rate=16000,
    )

    assert res["ok"] is False
    assert res["category"] == "story"
    assert res.get("title") != "小兔子乖乖"
    assert calls["query"] == "狼来了"
    assert calls["category"] == "story"
    assert sm.state != "PLAYING_MEDIA"
    assert player.snapshot.current_track is None


@pytest.mark.asyncio
async def test_play_track_category_mismatch_surfaces_local_song_as_other_category(tmp_path: Path):
    cfg, repo, player, _, sm = await _make_sm(tmp_path)
    song_wav = _write_dummy_wav(tmp_path / "assets" / "cache" / "bunny2.wav", seconds=1.0)
    await repo.create_track(
        title="小兔子乖乖",
        author="儿歌点点",
        category="song",
        audio_path=str(song_wav),
        source_type="bilibili_cache",
    )

    async def _fake_search(query: str, **kwargs: Any):
        return None

    sm.fetcher.search_and_cache = _fake_search  # type: ignore[assignment]

    res = await sm._execute_llm_tool(
        "play_track",
        {"query": "小兔子乖乖", "category": "story"},
        transcript="讲一个小兔子乖乖的故事",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert res["ok"] is False
    hint = res["local_match_hint"]
    assert hint["reason"] == "category_mismatch"
    assert hint["alternatives"][0]["category"] == "song"
    assert player.snapshot.current_track is None


@pytest.mark.asyncio
async def test_play_track_story_exact_match_plays_story_and_requires_category(tmp_path: Path):
    cfg, repo, player, _, sm = await _make_sm(tmp_path)
    story_wav = _write_dummy_wav(tmp_path / "assets" / "cache" / "story.wav", seconds=1.0)
    await repo.create_track(
        title="狼来了",
        category="story",
        audio_path=str(story_wav),
        source_type="local",
    )

    invalid = await sm._execute_llm_tool(
        "play_track",
        {"query": "狼来了"},
        transcript="放个故事",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert invalid["ok"] is False
    assert invalid["reason"] == "invalid_category"

    res = await sm._execute_llm_tool(
        "play_track",
        {"query": "狼来了", "category": "story"},
        transcript="放狼来了的故事",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert res["ok"] is True
    assert res["category"] == "story"
    assert res["title"] == "狼来了"
    assert res["match"]["type"] == "exact_title"
    assert sm.state == "PLAYING_MEDIA"
    await asyncio.sleep(0.05)
    assert player.snapshot.current_track is not None
    assert player.snapshot.current_track["category"] == "story"
    await player.interrupt()


@pytest.mark.asyncio
async def test_manage_track_switch_version_keeps_category_and_excludes_old_url(tmp_path: Path):
    cfg, repo, player, _, sm = await _make_sm(tmp_path)
    old_wav = _write_dummy_wav(tmp_path / "assets" / "cache" / "old.wav", seconds=1.0)
    new_wav = _write_dummy_wav(tmp_path / "assets" / "cache" / "new.wav", seconds=1.0)
    old = await repo.create_track(
        title="青花",
        author="周传雄",
        category="music",
        audio_path=str(old_wav),
        source_type="bilibili_cache",
        source_url="https://example.test/old",
    )
    new = await repo.create_track(
        title="青花",
        author="周传雄",
        category="music",
        audio_path=str(new_wav),
        source_type="bilibili_cache",
        source_url="https://example.test/new",
    )
    calls: dict[str, Any] = {}

    async def _fake_search(query: str, **kwargs: Any):
        calls["query"] = query
        calls.update(kwargs)
        return new

    sm.fetcher.search_and_cache = _fake_search  # type: ignore[assignment]

    res = await sm._execute_llm_tool(
        "manage_track",
        {
            "action": "switch_version",
            "track_id": old["id"],
            "new_title": "青花",
            "new_author": "周传雄",
            "new_category": "music",
            "delete_old": False,
        },
        transcript="换一个版本",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert res["ok"] is True
    assert calls["category"] == "music"
    assert "https://example.test/old" in calls["exclude_urls"]
    assert res["title"] == "青花"
    await player.interrupt()


def test_qwen3_stream_synthesize_chunks_long_story_and_preserves_fades():
    cfg = AppConfig()
    engine = Qwen3TTSEngine.__new__(Qwen3TTSEngine)
    engine.config = cfg
    engine.is_ready = True
    engine._cancel_seq = 0
    engine._infer_lock = threading.Lock()
    engine.speaker = "Serena"
    engine._supports_instruct = True
    engine._supports_stream_repetition_penalty = False
    calls: list[dict] = []

    class _FakeStreamModel:
        def generate_custom_voice_streaming(self, **kwargs):
            calls.append(kwargs)
            yield np.full(1200, 0.1, dtype=np.float32), 24000, {"is_final": True}

    engine._model = _FakeStreamModel()
    story = "从前有一只小兔子，它住在大森林里。" * 20
    cleaned = sanitize_tts_text(story)
    chunks = engine._chunk_text(cleaned, max_chars=160)
    assert len(chunks) > 1

    outputs = list(engine.stream_synthesize(story))
    assert len(calls) == len(chunks)
    assert "".join(c["text"] for c in calls) == cleaned
    assert all(c["max_new_tokens"] <= 160 * 6 + 16 for c in calls)
    assert len(outputs) == len(chunks)
    assert outputs[0][0][0] == 0.0
    assert outputs[-1][0][-1] == 0.0
