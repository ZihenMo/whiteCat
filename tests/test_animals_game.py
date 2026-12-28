"""Verify animal SFX matching, fast-path routing, and simplified 2-3 random animal sequence game."""

from __future__ import annotations

import time
import wave
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.ai.fast_router import route_fast_path
from app.audio.player import NullAudioSink
from app.config import AppConfig
from app.main import create_app
from app.media.sfx import SfxLibrary


def _seed_dummy_animal_files(cfg: AppConfig, animal_ids: tuple[str, ...] = ("dog", "cat", "elephant", "duck")) -> None:
    cfg.ensure_directories()
    samples = (np.sin(np.linspace(0, 30, 8000)) * 4000).astype(np.int16)
    for aid in animal_ids:
        p = cfg.sfx_animals_dir / f"{aid}.mp3"
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(samples.tobytes())


def test_animal_matcher_handles_names_and_toddler_onomatopoeia(tmp_path: Path):
    """Prevents direct animal SFX requests like '学大象叫'/'小狗怎么叫' from failing to match."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    _seed_dummy_animal_files(cfg)
    sfx = SfxLibrary(cfg)

    assert sfx.match_animal("汪汪汪")["id"] == "dog"
    assert sfx.match_animal("是小猫咪")["id"] == "cat"
    assert sfx.match_animal("嘎嘎叫")["id"] == "duck"
    assert sfx.match_animal("长鼻子")["id"] == "elephant"
    assert sfx.match_animal("奶牛")["id"] == "cow"


def test_fast_router_handles_animal_sfx_and_simple_game_commands(tmp_path: Path):
    """Verifies start/stop game and direct animal SFX work locally without LLM."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    sfx = SfxLibrary(cfg)

    assert route_fast_path("玩猜动物游戏", [], match_animal_fn=sfx.match_animal).kind == "start_animal_game"
    assert route_fast_path("猜猜我是谁", [], match_animal_fn=sfx.match_animal).kind == "start_animal_game"

    sfx_act = route_fast_path("学大象叫", [], match_animal_fn=sfx.match_animal)
    assert sfx_act.kind == "play_animal_sfx"
    assert sfx_act.params["animal"]["id"] == "elephant"

    how_act = route_fast_path("小狗怎么叫", [], match_animal_fn=sfx.match_animal)
    assert how_act.kind == "play_animal_sfx"
    assert how_act.params["animal"]["id"] == "dog"

    assert route_fast_path("不玩了", [], animal_game_active=True).kind == "animal_game_stop"


class _SilentTTS:
    name = "silent"
    is_ready = True
    detail = "silent"

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        return np.zeros(400, dtype=np.float32), 16000


def test_simple_animal_game_plays_2_to_3_sounds_and_stops_cleanly(tmp_path: Path):
    """End-to-end check: starts 2-3 random distinct animals, plays through, reveals, and stops cleanly."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    _seed_dummy_animal_files(cfg)
    app = create_app(cfg, audio_sink=NullAudioSink(), runtime_overrides={"tts": _SilentTTS()})

    with TestClient(app) as client:
        list_resp = client.get("/api/sfx/animals")
        assert list_resp.status_code == 200
        assert list_resp.json()["available_count"] == 4

        start_resp = client.post("/api/game/animals/start", json={"gap_sec": 0.05})
        assert start_resp.status_code == 200
        game = start_resp.json()["game"]
        assert game["active"] is True
        assert game["total"] in (2, 3)
        ids = [a["id"] for a in game["animals"]]
        assert len(ids) == len(set(ids))

        # Wait briefly for NullAudioSink sequence to finish cleanly and auto-stop
        done_game = None
        for _ in range(30):
            state_resp = client.get("/api/game/animals/state").json()["game"]
            if not state_resp["active"] and state_resp["phase"] == "done":
                done_game = state_resp
                break
            time.sleep(0.05)

        assert done_game is not None
        assert done_game["active"] is False
        assert done_game["phase"] == "done"

        # Starting again and immediately stopping must cancel cleanly
        client.post("/api/game/animals/start", json={"count": 3, "gap_sec": 5.0})
        stop_resp = client.post("/api/game/animals/stop")
        assert stop_resp.status_code == 200
        assert stop_resp.json()["game"]["active"] is False
