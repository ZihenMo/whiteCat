"""Verify animal SFX matching, fast-path routing, Guess-the-Animal game flow, and REST endpoints."""

from __future__ import annotations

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
        # Write valid WAV bytes named *.mp3 (NullAudioSink + ffmpeg/path check verifies presence cleanly)
        p = cfg.sfx_animals_dir / f"{aid}.mp3"
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(samples.tobytes())


def test_animal_matcher_handles_names_and_toddler_onomatopoeia(tmp_path: Path):
    """Prevents toddler cries like '汪汪'/'嘎嘎'/'长鼻子' from failing to match animals in the game."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    _seed_dummy_animal_files(cfg)
    sfx = SfxLibrary(cfg)

    assert sfx.match_animal("汪汪汪")["id"] == "dog"
    assert sfx.match_animal("是小猫咪")["id"] == "cat"
    assert sfx.match_animal("嘎嘎叫")["id"] == "duck"
    assert sfx.match_animal("长鼻子")["id"] == "elephant"
    assert sfx.match_animal("奶牛")["id"] == "cow"


def test_fast_router_handles_animal_sfx_and_game_commands_locally(tmp_path: Path):
    """Prevents animal sound playback and game interactions from unnecessarily hitting the LLM."""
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

    # During an active round waiting for an answer
    guess_act = route_fast_path(
        "汪汪",
        [],
        animal_game_active=True,
        animal_game_awaiting=True,
        match_animal_fn=sfx.match_animal,
    )
    assert guess_act.kind == "animal_game_guess"
    assert guess_act.params["animal"]["id"] == "dog"

    assert (
        route_fast_path(
            "再听一遍", [], animal_game_active=True, animal_game_awaiting=True, match_animal_fn=sfx.match_animal
        ).kind
        == "animal_game_replay"
    )
    assert (
        route_fast_path(
            "不知道", [], animal_game_active=True, animal_game_awaiting=True, match_animal_fn=sfx.match_animal
        ).kind
        == "animal_game_reveal"
    )
    assert (
        route_fast_path("再来一个", [], animal_game_active=True, animal_game_awaiting=False).kind
        == "animal_game_next"
    )
    assert (
        route_fast_path("不玩了", [], animal_game_active=True, animal_game_awaiting=True).kind
        == "animal_game_stop"
    )


class _SilentTTS:
    name = "silent"
    is_ready = True
    detail = "silent"

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        return np.zeros(400, dtype=np.float32), 16000


def test_guess_animal_game_api_lifecycle_hides_answer_and_scores_correctly(tmp_path: Path):
    """End-to-end game check: answer stays hidden while awaiting, wrong gives hint, right increments score."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    _seed_dummy_animal_files(cfg)
    app = create_app(cfg, audio_sink=NullAudioSink(), runtime_overrides={"tts": _SilentTTS()})

    with TestClient(app) as client:
        list_resp = client.get("/api/sfx/animals")
        assert list_resp.status_code == 200
        assert list_resp.json()["available_count"] == 4

        # Start a deterministic round with "dog"
        start_resp = client.post("/api/game/animals/start", json={"animal_id": "dog"})
        assert start_resp.status_code == 200
        game = start_resp.json()["game"]
        assert game["active"] is True
        assert game["awaiting_answer"] is True
        assert game["last_revealed"] is None
        assert any(c["id"] == "dog" for c in game["choices"])

        # 1st wrong guess -> returns hint and stays awaiting answer
        wrong_resp = client.post("/api/game/animals/guess", json={"animal_id": "cat"})
        assert wrong_resp.status_code == 200
        assert wrong_resp.json()["correct"] is False
        assert wrong_resp.json()["game"]["awaiting_answer"] is True
        assert len(wrong_resp.json()["game"]["hint"]) > 0

        # Correct guess using toddler onomatopoeia "汪汪" -> scores +1 and reveals cleanly without looping
        right_resp = client.post("/api/game/animals/guess", json={"text": "汪汪"})
        assert right_resp.status_code == 200
        assert right_resp.json()["correct"] is True
        assert right_resp.json()["game"]["score"] == 1
        assert right_resp.json()["game"]["awaiting_answer"] is False
        assert right_resp.json()["game"]["last_revealed"]["id"] == "dog"

        # Stop game cleanly
        stop_resp = client.post("/api/game/animals/stop")
        assert stop_resp.status_code == 200
        assert stop_resp.json()["game"]["active"] is False
