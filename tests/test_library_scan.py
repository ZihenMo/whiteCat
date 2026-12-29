"""Verify library scanning never registers generated TTS cache clips as tracks."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.library import MediaLibrary


def _write_wav(path: Path, duration_sec: float = 0.3, sr: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = (np.sin(np.linspace(0, 400, int(duration_sec * sr))) * 8000).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


@pytest.mark.asyncio
async def test_scan_local_assets_skips_tts_poem_cache_subfolder(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(tmp_path / "test.db", seed_poems=False)
    repo = Repository(tmp_path / "test.db")
    library = MediaLibrary(cfg, repo)

    _write_wav(cfg.cache_dir / "儿歌_abc123.mp3".replace(".mp3", ".wav"))
    _write_wav(cfg.cache_dir / "tts_poems" / "poem_1_deadbeef.wav")
    _write_wav(cfg.music_dir / "小燕子.wav")

    added = await library.scan_local_assets()
    assert added == 2
    tracks = await repo.list_tracks(include_blacklisted=True)
    titles = {t["title"] for t in tracks}
    assert "小燕子" in titles
    assert not any(t["title"].startswith("poem_") for t in tracks)
    assert all("tts_poems" not in (t["audio_path"] or "") for t in tracks)
