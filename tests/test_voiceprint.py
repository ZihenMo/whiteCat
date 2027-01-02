"""Voiceprint enrollment/identification, REST API, and graceful degradation tests."""

# ruff: noqa: E402

from __future__ import annotations

import base64
import io
import sqlite3
import sys
import wave
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ai.llm import LLMResponse, LMStudioClient
from app.ai.speaker_age import (
    SPEAKER_ROLES,
    SpeakerProfile,
    classify_speaker,
    identify_speaker,
    normalize_role_name,
    normalize_speaker_role,
    role_to_kind,
)
from app.ai.voiceprint import (
    VoiceprintEngine,
    average_embeddings,
    cosine_similarity,
    is_above_threshold,
    match_embedding,
)
from app.audio.player import NullAudioSink
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.main import create_app


class _ToneVoiceprintProvider:
    """Deterministic fake provider mapping dominant tone frequency to fixed embeddings."""

    is_ready = True
    detail = "fake-tone-provider"

    def __init__(self, centers: tuple[float, ...] = (220.0, 440.0), tolerance: float = 40.0) -> None:
        self.centers = tuple(float(c) for c in centers)
        self.vectors = [
            np.array([1.0, 0.0, 0.0], dtype=np.float32),
            np.array([0.0, 1.0, 0.0], dtype=np.float32),
        ]
        self.tolerance = float(tolerance)
        self.calls = 0

    def embed(self, pcm_float32: np.ndarray) -> np.ndarray | None:
        arr = np.asarray(pcm_float32, dtype=np.float32).ravel()
        if arr.size == 0:
            return None
        self.calls += 1
        windowed = arr * np.hanning(arr.size).astype(np.float32)
        spec = np.abs(np.fft.rfft(windowed))
        freqs = np.fft.rfftfreq(arr.size, 1.0 / 16000.0)
        peak = float(freqs[int(np.argmax(spec))])
        for center, vec in zip(self.centers, self.vectors):
            if abs(peak - center) <= self.tolerance:
                return vec
        return np.array([0.0, 0.0, 1.0], dtype=np.float32)


def _tone_pcm(
    freq_hz: float,
    seconds: float = 1.0,
    sample_rate: int = 16000,
    amplitude: float = 0.25,
) -> np.ndarray:
    t = np.linspace(0.0, seconds, int(sample_rate * seconds), endpoint=False, dtype=np.float32)
    return (amplitude * np.sin(2 * np.pi * freq_hz * t)).astype(np.float32)


def _pcm16_bytes(pcm: np.ndarray) -> bytes:
    return (np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _pcm16_base64(pcm: np.ndarray) -> str:
    return base64.b64encode(_pcm16_bytes(pcm)).decode("ascii")


def _wav_bytes(pcm: np.ndarray, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    samples = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _profiles() -> list[dict[str, Any]]:
    return [
        {"id": 1, "name": "妈妈", "role": "adult_female", "embedding": [1.0, 0.0, 0.0]},
        {"id": 2, "name": "爸爸", "role": "adult_male", "embedding": [0.0, 1.0, 0.0]},
    ]


def test_cosine_similarity_and_threshold_boundaries():
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0
    assert is_above_threshold(0.6, 0.6) is True
    assert is_above_threshold(0.5999, 0.6) is False

    profiles = [{"id": 7, "name": "边界", "role": "adult", "embedding": [0.0, 1.0]}]
    hit = match_embedding([1.0, 0.0], profiles, threshold=0.0)
    assert hit.matched is True
    assert hit.speaker_id == 7
    assert hit.confidence == pytest.approx(0.0)
    miss = match_embedding([1.0, 0.0], profiles, threshold=0.0001)
    assert miss.matched is False
    assert miss.reason == "below_threshold"
    assert miss.confidence == pytest.approx(0.0)


def test_average_embeddings_normalizes_and_accumulates():
    first = average_embeddings(None, [3.0, 4.0], existing_count=0)
    assert first is not None
    np.testing.assert_allclose(first, [0.6, 0.8], atol=1e-6)
    second = average_embeddings(first, [0.0, 1.0], existing_count=1)
    assert second is not None
    expected = np.array([0.3, 0.9]) / np.linalg.norm([0.3, 0.9])
    np.testing.assert_allclose(second, expected, atol=1e-5)
    assert float(np.linalg.norm(second)) == pytest.approx(1.0, abs=1e-5)
    assert average_embeddings(None, [0.0, 0.0], existing_count=0) is None


def test_voiceprint_engine_hits_enrolled_speakers_and_falls_back_outside_threshold():
    cfg = AppConfig()
    provider = _ToneVoiceprintProvider()
    engine = VoiceprintEngine(cfg, provider=provider)
    assert engine.is_ready is True
    profiles = _profiles()

    mom = engine.match(_tone_pcm(220.0), profiles)
    assert mom.matched is True
    assert mom.speaker_id == 1
    assert mom.name == "妈妈"
    assert mom.role == "adult_female"
    assert mom.confidence == pytest.approx(1.0, abs=1e-3)

    dad = engine.match(_tone_pcm(440.0), profiles)
    assert dad.matched is True
    assert dad.speaker_id == 2

    stranger_pcm = _tone_pcm(385.0)
    miss = engine.match(stranger_pcm, profiles)
    assert miss.matched is False
    assert miss.reason == "below_threshold"

    # Identifying a stranger falls back to the legacy F0/text classifier.
    profile = identify_speaker(
        stranger_pcm, 16000, "鹅鹅鹅", profiles=profiles, engine=engine, threshold=0.6
    )
    assert profile.kind == "toddler"
    assert profile.role == "child"
    assert profile.source == "f0"
    assert profile.speaker_id is None

    matched = identify_speaker(
        _tone_pcm(220.0), 16000, "放首歌", profiles=profiles, engine=engine, threshold=0.6
    )
    assert matched.speaker_id == 1
    assert matched.name == "妈妈"
    assert matched.kind == "adult"
    assert matched.role == "adult_female"
    assert matched.source == "voiceprint"
    assert matched.confidence > 0.99
    assert matched.is_adult is True
    assert matched.identity_key == "speaker:1"


def test_short_audio_returns_low_confidence_without_calling_provider():
    cfg = AppConfig()
    provider = _ToneVoiceprintProvider()
    engine = VoiceprintEngine(cfg, provider=provider)
    profiles = _profiles()
    short_pcm = _tone_pcm(220.0, seconds=0.3)
    calls_before = provider.calls

    result = engine.match(short_pcm, profiles)
    assert result.matched is False
    assert result.reason == "too_short"
    assert result.confidence == 0.0
    assert provider.calls == calls_before
    assert engine.embed(short_pcm) is None

    profile = identify_speaker(
        short_pcm, 16000, "你好", profiles=profiles, engine=engine, threshold=0.6
    )
    assert profile.speaker_id is None
    assert profile.confidence <= 0.3
    assert profile.source == "f0"


def test_engine_missing_or_broken_model_degrades_without_crashing(tmp_path: Path):
    cfg = AppConfig()
    cfg.voiceprint.model_path = str(tmp_path / "missing-voiceprint.onnx")
    engine = VoiceprintEngine(cfg)
    assert engine.is_ready is False
    assert engine.detail
    assert engine.embed(_tone_pcm(220.0)) is None
    result = engine.match(_tone_pcm(220.0), _profiles())
    assert result.matched is False
    assert result.reason == "engine_not_ready"

    bad_model = tmp_path / "broken.onnx"
    bad_model.write_bytes(b"not-a-valid-onnx-model")
    cfg2 = AppConfig()
    cfg2.voiceprint.model_path = str(bad_model)
    bad_engine = VoiceprintEngine(cfg2)
    assert bad_engine.is_ready is False
    assert bad_engine.detail

    # Startup/flow never crashes: identification falls back to F0 classification.
    profile = identify_speaker(
        _tone_pcm(135.0), 16000, "放小燕子", profiles=_profiles(), engine=bad_engine
    )
    assert profile.kind == "adult"
    assert profile.speaker_id is None
    assert profile.source == "f0"

    # Disabled voiceprint config also stays not-ready with an explicit reason.
    cfg3 = AppConfig()
    cfg3.voiceprint.enabled = False
    disabled = VoiceprintEngine(cfg3)
    assert disabled.is_ready is False
    assert "关闭" in disabled.detail


def test_role_and_kind_helpers():
    assert SPEAKER_ROLES == ("adult", "adult_male", "adult_female", "elderly", "child")
    assert normalize_role_name("TODDLER") == "child"
    assert normalize_speaker_role("adult_female") == "adult"
    assert normalize_speaker_role("elderly") == "elderly"
    assert normalize_speaker_role("child") == "child"
    assert normalize_speaker_role("") == ""
    assert role_to_kind("adult_male") == "adult"
    assert role_to_kind("elderly") == "adult"
    assert role_to_kind("child") == "toddler"

    # Legacy classify_speaker stays compatible and SpeakerProfile keeps old fields.
    adult = classify_speaker(_tone_pcm(135.0), 16000, "放小燕子")
    assert isinstance(adult, SpeakerProfile)
    assert adult.kind == "adult"
    assert adult.speaker_id is None and adult.role == ""


@pytest.mark.asyncio
async def test_speaker_repository_crud_persist_and_migration(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)

    legacy = sqlite3.connect(cfg.db_path)
    legacy.execute(
        """
        CREATE TABLE dialogue_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL DEFAULT 'ptt',
            transcript TEXT NOT NULL DEFAULT '',
            route TEXT NOT NULL DEFAULT '',
            reply_text TEXT NOT NULL DEFAULT '',
            tool_calls_json TEXT NOT NULL DEFAULT '[]',
            latency_ms INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )
        """
    )
    legacy.commit()
    legacy.close()

    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    assert await repo.list_speakers() == []

    created = await repo.create_speaker(name="妈妈", role="adult_female")
    assert created["id"] > 0
    assert created["name"] == "妈妈"
    assert created["role"] == "adult_female"
    assert created["sample_count"] == 0
    assert created["embedding"] is None
    assert created["created_at"]

    with pytest.raises(ValueError):
        await repo.create_speaker(name="  ", role="child")
    with pytest.raises(ValueError):
        await repo.create_speaker(name="x", role="alien")
    with pytest.raises(ValueError):
        await repo.create_speaker(name="y", role="child", embedding=[0.0, 0.0])

    first = await repo.add_speaker_sample(created["id"], [3.0, 4.0])
    assert first is not None
    assert first["sample_count"] == 1
    np.testing.assert_allclose(first["embedding"], [0.6, 0.8], atol=1e-6)
    second = await repo.add_speaker_sample(created["id"], [0.0, 1.0])
    assert second is not None
    assert second["sample_count"] == 2
    expected = np.array([0.3, 0.9]) / np.linalg.norm([0.3, 0.9])
    np.testing.assert_allclose(second["embedding"], expected, atol=1e-5)

    # Simulate process restart: re-init database and reopen repository.
    await init_database(cfg.db_path, seed_poems=False)
    repo2 = Repository(cfg.db_path)
    speakers = await repo2.list_speakers()
    assert len(speakers) == 1
    assert speakers[0]["name"] == "妈妈"
    assert speakers[0]["role"] == "adult_female"
    assert speakers[0]["sample_count"] == 2
    np.testing.assert_allclose(speakers[0]["embedding"], expected, atol=1e-5)
    assert speakers[0]["updated_at"]

    assert await repo2.add_speaker_sample(99999, [1.0, 0.0]) is None
    with pytest.raises(ValueError):
        await repo2.add_speaker_sample(created["id"], [0.0, 0.0])

    # Legacy dialogue_logs table gains speaker identity/role columns and persists them.
    await repo2.log_dialogue(
        source="ptt:adult",
        speaker_kind="adult",
        speaker_id=created["id"],
        speaker_role="adult_female",
        speaker_name="妈妈",
        transcript="今天天气怎么样",
        route="llm",
        reply_text="今天晴。",
    )
    rows = await repo2.list_dialogues(limit=1)
    assert rows[0]["speaker_id"] == created["id"]
    assert rows[0]["speaker_role"] == "adult_female"
    assert rows[0]["speaker_name"] == "妈妈"

    assert await repo2.delete_speaker(created["id"]) is True
    assert await repo2.delete_speaker(created["id"]) is False
    assert await repo2.list_speakers() == []


def test_llm_prompt_injects_role_specific_tone_templates():
    cfg = AppConfig()
    client = LMStudioClient(cfg)

    base_prompt = client._build_system_prompt()
    assert "【说话人口吻模板】" not in base_prompt

    adult = client._build_system_prompt(role="adult_female", speaker_name="妈妈")
    elderly = client._build_system_prompt(role="elderly", speaker_name="奶奶")
    child = client._build_system_prompt(role="child", speaker_name="宝宝")

    assert "【说话人口吻模板】" in adult
    assert "当前说话人：妈妈（角色 adult_female）" in adult
    assert "成年人角色口吻" in adult
    assert "自然" in adult and "简洁" in adult
    assert "不哄宝宝" in adult

    assert "老人角色口吻" in elderly
    assert "放慢" in elderly and "尊重" in elderly and "清楚" in elderly
    assert "语速放慢" in elderly

    assert "孩子角色口吻" in child
    assert "1到2句" in child
    assert "每句不超过20字" in child
    assert "总长不超过40字" in child
    assert "禁止输出长段解释" in child

    assert adult != elderly and elderly != child and adult != child
    assert "成年人角色口吻" in client._build_system_prompt(role="adult_male")
    assert "孩子角色口吻" in client._build_system_prompt(role="toddler")

    messages, _ = client._build_initial_messages(
        "你好", speaker_role="elderly", speaker_name="奶奶"
    )
    assert "老人角色口吻" in messages[0]["content"]


class _StubASR:
    is_ready = True
    detail = "stub"

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


class _StubTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        return np.zeros(800, dtype=np.float32), 16000


class _StubLLM:
    server_reachable = True

    async def probe_models(self) -> list[str]:
        return ["test-model"]

    async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
        return LLMResponse(reply_text="好的。")


def test_speakers_rest_api_end_to_end(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.enable_local_mic = False
    app = create_app(
        cfg,
        audio_sink=NullAudioSink(),
        runtime_overrides={"asr": _StubASR(), "tts": _StubTTS(), "llm": _StubLLM()},
    )
    with TestClient(app) as client:
        rt = client.app.state.runtime
        rt.state_machine.voiceprint = VoiceprintEngine(
            cfg, provider=_ToneVoiceprintProvider()
        )

        listing = client.get("/api/speakers")
        assert listing.status_code == 200
        assert listing.json()["count"] == 0
        assert listing.json()["engine"]["ready"] is True
        assert client.get("/api/health").json()["engines"]["voiceprint"]["ready"] is True
        assert client.get("/api/speakers/current").json()["speaker"] is None

        created = client.post(
            "/api/speakers", json={"name": "妈妈", "role": "adult_female"}
        )
        assert created.status_code == 200
        mom = created.json()["speaker"]
        mom_id = mom["id"]
        assert mom["sample_count"] == 0
        assert mom["has_embedding"] is False

        # Invalid creation payloads are rejected with 4xx.
        assert client.post("/api/speakers", json={"name": "  ", "role": "adult"}).status_code == 400
        assert client.post("/api/speakers", json={"name": "x", "role": "alien"}).status_code == 400
        assert client.post("/api/speakers", json={"name": "x" * 50, "role": "child"}).status_code == 400
        assert client.post("/api/speakers", json={"role": "child"}).status_code in (400, 422)

        # Append sample via base64 PCM16.
        sample = client.post(
            f"/api/speakers/{mom_id}/samples",
            json={"audio_base64": _pcm16_base64(_tone_pcm(220.0)), "sample_rate": 16000},
        )
        assert sample.status_code == 200
        assert sample.json()["sample_count"] == 1
        assert sample.json()["speaker"]["has_embedding"] is True
        assert sample.json()["speaker"]["embedding_dim"] == 3

        # Append sample via multipart WAV upload.
        wav_sample = client.post(
            f"/api/speakers/{mom_id}/samples",
            files={"file": ("mom.wav", _wav_bytes(_tone_pcm(220.0)), "audio/wav")},
        )
        assert wav_sample.status_code == 200
        assert wav_sample.json()["sample_count"] == 2

        dad = client.post("/api/speakers", json={"name": "爸爸", "role": "adult_male"}).json()["speaker"]
        dad_id = dad["id"]
        dad_sample = client.post(
            f"/api/speakers/{dad_id}/samples",
            json={"audio_base64": _pcm16_base64(_tone_pcm(440.0))},
        )
        assert dad_sample.status_code == 200

        listed = client.get("/api/speakers").json()
        assert listed["count"] == 2
        assert {s["name"]: s["role"] for s in listed["speakers"]} == {
            "妈妈": "adult_female",
            "爸爸": "adult_male",
        }

        # Identify returns the matching enrolled family member.
        identify_mom = client.post(
            "/api/speakers/identify",
            json={"audio_base64": _pcm16_base64(_tone_pcm(220.0))},
        )
        assert identify_mom.status_code == 200
        mom_result = identify_mom.json()
        assert mom_result["matched"] is True
        assert mom_result["speaker"]["id"] == mom_id
        assert mom_result["confidence"] > 0.99

        identify_dad = client.post(
            "/api/speakers/identify",
            json={"audio_base64": _pcm16_base64(_tone_pcm(440.0))},
        )
        assert identify_dad.json()["speaker"]["id"] == dad_id

        identify_stranger = client.post(
            "/api/speakers/identify",
            json={"audio_base64": _pcm16_base64(_tone_pcm(385.0))},
        )
        assert identify_stranger.status_code == 200
        stranger_result = identify_stranger.json()
        assert stranger_result["matched"] is False
        assert stranger_result["speaker"] is None
        assert stranger_result["reason"] == "below_threshold"

        # Malformed/short audio and missing records return 4xx.
        assert client.post(
            f"/api/speakers/{mom_id}/samples", json={"audio_base64": "!!!bad-base64"}
        ).status_code == 400
        assert client.post(f"/api/speakers/{mom_id}/samples", json={}).status_code == 400
        short_audio = client.post(
            f"/api/speakers/{mom_id}/samples",
            json={"audio_base64": _pcm16_base64(_tone_pcm(220.0, seconds=0.2))},
        )
        assert short_audio.status_code == 400
        broken_wav = client.post(
            f"/api/speakers/{mom_id}/samples",
            files={"file": ("bad.wav", b"RIFFxxxxWAVEjunk", "audio/wav")},
        )
        assert broken_wav.status_code == 400
        assert client.post(
            "/api/speakers/99999/samples",
            json={"audio_base64": _pcm16_base64(_tone_pcm(220.0))},
        ).status_code == 404
        assert client.post("/api/speakers/identify", json={}).status_code == 400
        assert client.post(
            "/api/speakers/identify",
            content=b"not-json",
            headers={"content-type": "application/json"},
        ).status_code == 400

        # Delete removes the profile and is idempotent-safe (404 on second delete).
        assert client.delete(f"/api/speakers/{mom_id}").status_code == 200
        assert client.delete(f"/api/speakers/{mom_id}").status_code == 404
        assert client.get("/api/speakers").json()["count"] == 1

        # Missing voiceprint model: sample upload -> 503 with explicit reason; identify -> 200 unmatched.
        rt.state_machine.voiceprint = VoiceprintEngine(cfg)
        assert rt.state_machine.voiceprint.is_ready is False
        unavailable = client.post(
            f"/api/speakers/{dad_id}/samples",
            json={"audio_base64": _pcm16_base64(_tone_pcm(440.0))},
        )
        assert unavailable.status_code == 503
        assert "声纹引擎未就绪" in unavailable.json()["detail"]
        degraded = client.post(
            "/api/speakers/identify",
            json={"audio_base64": _pcm16_base64(_tone_pcm(440.0))},
        )
        assert degraded.status_code == 200
        assert degraded.json()["matched"] is False
        assert degraded.json()["reason"] == "engine_not_ready"
        assert client.get("/api/health").json()["engines"]["voiceprint"]["ready"] is False
