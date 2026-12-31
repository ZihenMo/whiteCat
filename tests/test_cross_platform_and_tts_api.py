"""Tests for cross-platform (macOS <-> Windows) data path migration and standalone Qwen3-TTS API."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ai.tts.base import normalize_tts_engine_name
from app.ai.tts.qwen3_api import _decode_wav_bytes
from app.ai.tts.server import create_tts_api_app
from app.config import AppConfig


class _FakeQwen3Engine:
    name = "qwen3_tts"
    is_ready = True
    detail = "Qwen3-TTS-0.6B (Serena · cuda:0)"
    speaker = "Serena"

    def __init__(self) -> None:
        self.cancelled = 0
        self.last_request: dict | None = None

    def set_speaker(self, voice: str) -> None:
        self.speaker = voice

    def cancel_pending(self) -> None:
        self.cancelled += 1

    def can_stream(self, *, poetic: bool = False, speed: float | None = None) -> bool:
        return not poetic and speed is None

    def stream_synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.last_request = {"text": text, "voice": self.speaker, "speed": speed, "poetic": poetic}
        yield np.full(1200, 0.25, dtype=np.float32), 24000
        yield np.full(1200, -0.25, dtype=np.float32), 24000

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.last_request = {"text": text, "voice": self.speaker, "speed": speed, "poetic": poetic}
        return np.full(2400, 0.2, dtype=np.float32), 24000


def test_resolve_data_file_handles_windows_and_macos_migrated_db_paths(tmp_path: Path):
    """Copying baimao.db + data/ between Windows and macOS must still locate cached tracks and clips."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path / "data")
    cfg.ensure_directories()

    cached_song = cfg.cache_dir / "xiaoyanzi_1234.mp3"
    cached_song.write_bytes(b"fake-mp3")
    rec_clip = cfg.recordings_dir / "utter_1.wav"
    rec_clip.write_bytes(b"fake-wav")

    # Windows-originated absolute paths stored in SQLite must resolve on macOS/Linux
    win_song = r"C:\Users\Mozihen\AiBot\data\assets\cache\xiaoyanzi_1234.mp3"
    win_clip = r"C:\Users\Mozihen\AiBot\data\recordings\utter_1.wav"
    assert cfg.resolve_data_file(win_song) == cached_song.resolve()
    assert cfg.resolve_data_file(win_clip) == rec_clip.resolve()

    # macOS-originated absolute paths stored in SQLite must resolve on Windows/other dirs
    mac_song = "/Users/someone_else/AiBot/data/assets/cache/xiaoyanzi_1234.mp3"
    assert cfg.resolve_data_file(mac_song) == cached_song.resolve()


def test_tts_api_server_health_synthesize_stream_cancel_and_auth():
    """Verifies standalone Qwen3-TTS HTTP server contract for Scheme B cross-machine deployment."""
    assert normalize_tts_engine_name("qwen3_api") == "qwen3_api"
    assert normalize_tts_engine_name("remote_qwen3") == "qwen3_api"

    cfg = AppConfig()
    cfg.voice_models.qwen3_tts_api_key = "secret-lan-key"
    engine = _FakeQwen3Engine()
    app = create_tts_api_app(cfg, engine=engine)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ready"] is True
        assert health.json()["supports_stream"] is True

        # Auth enforced when API key is configured
        unauth = client.post("/v1/tts/synthesize", json={"text": "你好"})
        assert unauth.status_code == 401

        headers = {"Authorization": "Bearer secret-lan-key"}
        synth = client.post(
            "/v1/tts/synthesize",
            json={"text": "春眠不觉晓", "voice": "sohee", "speed": 0.9, "poetic": True},
            headers=headers,
        )
        assert synth.status_code == 200
        assert synth.headers["content-type"].startswith("audio/wav")
        assert synth.headers["x-sample-rate"] == "24000"
        pcm, sr = _decode_wav_bytes(synth.content)
        assert sr == 24000
        assert pcm.size == 2400
        assert engine.last_request == {
            "text": "春眠不觉晓",
            "voice": "sohee",
            "speed": 0.9,
            "poetic": True,
        }

        stream = client.post(
            "/v1/tts/stream",
            json={"text": "你好呀", "voice": "serena"},
            headers=headers,
        )
        assert stream.status_code == 200
        assert stream.headers["x-sample-rate"] == "24000"
        assert len(stream.content) == 2400 * 2  # 2400 int16 samples

        cancel = client.post("/v1/tts/cancel", headers=headers)
        assert cancel.status_code == 200
        assert engine.cancelled == 1


class _PerRequestVoiceQwen3Engine(_FakeQwen3Engine):
    """Engine accepting per-request speaker so concurrent streams never race a global speaker."""

    def __init__(self) -> None:
        super().__init__()
        self.set_speaker_calls = 0

    def set_speaker(self, voice: str) -> None:
        self.set_speaker_calls += 1
        super().set_speaker(voice)

    def stream_synthesize(
        self, text: str, *, speed: float | None = None, poetic: bool = False, speaker: str | None = None
    ):
        self.last_request = {"text": text, "voice": speaker, "speed": speed, "poetic": poetic}
        yield np.full(1200, 0.25, dtype=np.float32), 24000

    async def synthesize(
        self, text: str, *, speed: float | None = None, poetic: bool = False, speaker: str | None = None
    ):
        self.last_request = {"text": text, "voice": speaker, "speed": speed, "poetic": poetic}
        return np.full(2400, 0.2, dtype=np.float32), 24000


def test_tts_api_server_passes_voice_per_request_without_mutating_global_speaker():
    cfg = AppConfig()
    engine = _PerRequestVoiceQwen3Engine()
    app = create_tts_api_app(cfg, engine=engine)

    with TestClient(app) as client:
        stream = client.post("/v1/tts/stream", json={"text": "你好呀", "voice": "sohee"})
        assert stream.status_code == 200
        assert engine.last_request == {
            "text": "你好呀",
            "voice": "sohee",
            "speed": None,
            "poetic": False,
        }
        synth = client.post("/v1/tts/synthesize", json={"text": "你好呀", "voice": "serena"})
        assert synth.status_code == 200
        assert engine.last_request == {
            "text": "你好呀",
            "voice": "serena",
            "speed": None,
            "poetic": False,
        }
        assert engine.speaker == "Serena"
        assert engine.set_speaker_calls == 0


@pytest.mark.asyncio
async def test_scan_local_assets_does_not_duplicate_migrated_windows_cache_files(tmp_path: Path):
    """Prevents Mac scan_local_assets() from duplicating Windows-cached tracks with _hash suffixes."""
    from app.db.database import init_database
    from app.db.models import Repository
    from app.media.fetcher import build_child_search_query
    from app.media.library import MediaLibrary

    assert build_child_search_query("刘德华 冰雨", category_hint="music") == "刘德华 冰雨"
    assert "儿歌" in build_child_search_query("小燕子", category_hint="song")

    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path / "data")
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)

    cached_mp3 = cfg.cache_dir / "小燕子_062f4bf1.mp3"
    cached_mp3.write_bytes(b"fake-mp3-data")

    # Simulate a track row migrated from Windows SQLite
    await repo.create_track(
        title="小燕子",
        category="song",
        audio_path=r"C:\Users\Mozihen\AiBot\data\assets\cache\小燕子_062f4bf1.mp3",
        source_type="bilibili_cache",
    )

    lib = MediaLibrary(cfg, repo)
    added = await lib.scan_local_assets()
    assert added == 0

    tracks = await repo.list_tracks(include_blacklisted=True)
    assert len(tracks) == 1
    assert tracks[0]["title"] == "小燕子"
    assert tracks[0]["audio_path"] == str(cached_mp3.resolve())
