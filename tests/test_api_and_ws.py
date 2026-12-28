"""End-to-end FastAPI REST & WebSocket contract tests using isolated temp DB and NullAudioSink."""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.ai.llm import LLMResponse
from app.audio.player import NullAudioSink
from app.config import AppConfig
from app.main import create_app


class _FakeASR:
    is_ready = True
    detail = "fake_asr"

    def __init__(self, text: str = "鹅鹅鹅") -> None:
        self.text = text

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return self.text


class _FakeTTS:
    name = "fake_tts"
    is_ready = True
    detail = "fake_tts"

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        return np.zeros(800, dtype=np.float32), 16000


class _FakeLLM:
    def __init__(self) -> None:
        self.call_count = 0

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(
        self,
        user_text: str,
        *,
        context_hint: str = "",
        speaker_hint: str = "",
        speaker_kind: str = "",
        history: list[dict] | None = None,
        tool_executor: object = None,
    ) -> LLMResponse:
        self.call_count += 1
        return LLMResponse(reply_text="我在呢！")


def _make_wav_bytes(duration_sec: float = 0.5, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    n = int(duration_sec * sr)
    samples = (np.sin(np.linspace(0, 20, n)) * 3000).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _build_test_client(tmp_path: Path, asr_text: str = "鹅鹅鹅"):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.enable_local_mic = False
    cfg.audio.max_volume_cap = 0.70
    fake_llm = _FakeLLM()
    app = create_app(
        cfg,
        audio_sink=NullAudioSink(),
        runtime_overrides={
            "asr": _FakeASR(asr_text),
            "tts": _FakeTTS(),
            "llm": fake_llm,
        },
    )
    return TestClient(app), fake_llm


def test_upload_poem_audio_attaches_to_seeded_poem_and_updates_weekly(tmp_path: Path):
    """Prevents uploading '咏鹅.wav' from creating duplicate tracks instead of attaching to seeded poem."""
    client, _ = _build_test_client(tmp_path)
    with client:
        wav_bytes = _make_wav_bytes(1.0)
        resp = client.post(
            "/api/tracks/upload",
            files=[("files", ("咏鹅.wav", wav_bytes, "audio/wav"))],
            data={"category": "poem", "add_to_weekly": "true"},
        )
        assert resp.status_code == 200
        created = resp.json()["created"]
        assert len(created) == 1
        assert created[0]["title"] == "咏鹅"
        assert created[0]["audio_path"] is not None
        assert created[0]["lyrics_text"].startswith("鹅")

        # Ensure still only 20 poems (no duplicate created)
        poems_resp = client.get("/api/tracks", params={"category": "poem"})
        assert poems_resp.json()["count"] == 20


def test_ws_ptt_captures_toddler_utterance_and_streams_saved_wav(tmp_path: Path):
    """End-to-end check: WS PCM16 push-to-talk -> '鹅鹅鹅' -> auto-saved WAV moment -> HTTP audio stream."""
    client, fake_llm = _build_test_client(tmp_path, asr_text="鹅鹅鹅")
    with client:
        with client.websocket_connect("/ws/client") as ws:
            init_msg = ws.receive_json()
            assert init_msg["event"] == "init"

            ws.send_json({"type": "ptt_start"})
            pcm16 = (np.ones(8000, dtype=np.int16) * 1500).tobytes()
            ws.send_bytes(pcm16)
            ws.send_json({"type": "ptt_stop"})

            # Read events until command_result arrives
            result_payload = None
            for _ in range(40):
                evt = ws.receive_json()
                if evt["event"] == "command_result":
                    result_payload = evt["data"]
                    break
            assert result_payload is not None
            assert result_payload["route"] == "fast"
            assert result_payload["title"] == "咏鹅"
            assert fake_llm.call_count == 0

            moment_id = result_payload["moment"]["id"]

        # Verify WAV clip is streamable over HTTP
        audio_resp = client.get(f"/api/moments/{moment_id}/audio")
        assert audio_resp.status_code == 200
        assert audio_resp.headers["content-type"].startswith("audio/wav")
        assert audio_resp.content[:4] == b"RIFF"


def test_settings_patch_persists_and_clamps_volume(tmp_path: Path):
    """Verifies PATCH /api/settings updates runtime ear-safe cap and persists across requests."""
    client, _ = _build_test_client(tmp_path)
    with client:
        r = client.patch(
            "/api/settings",
            json={"role_name": "小白", "max_volume_cap": 0.55, "llm_disable_thinking": True},
        )
        assert r.status_code == 200
        assert r.json()["settings"]["role_name"] == "小白"
        assert r.json()["settings"]["max_volume_cap"] == 0.55

        # Playback volume control must respect the new 0.55 cap
        vol_resp = client.post("/api/playback/control", json={"action": "volume", "value": 0.90})
        assert vol_resp.status_code == 200
        assert vol_resp.json()["playback"]["volume"] == 0.55


def test_pwa_shell_and_manifest_served(tmp_path: Path):
    """Prevents static mount regression that would break the mobile-first PWA entry."""
    client, _ = _build_test_client(tmp_path)
    with client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "/static/js/app.js" in index_resp.text

        manifest_resp = client.get("/manifest.json")
        assert manifest_resp.status_code == 200
        assert manifest_resp.json()["display"] == "standalone"

        js_resp = client.get("/static/js/app.js")
        assert js_resp.status_code == 200
        assert "no-store" in js_resp.headers.get("cache-control", "")


def test_ws_stream_mode_handles_sherpa2_vad_reset(tmp_path: Path):
    """Prevents sherpa-onnx >=2.0 VoiceActivityDetector.reset() rename from crashing hands-free WS."""
    client, _ = _build_test_client(tmp_path)

    class _Sherpa2OnlyResetVad:
        """Simulates sherpa-onnx 2.0.4 VoiceActivityDetector which removed .clear() in favor of .reset()."""

        def __init__(self) -> None:
            self.reset_calls = 0

        def reset(self) -> None:
            self.reset_calls += 1

        def accept_waveform(self, _samples: list[float]) -> None:
            pass

        def empty(self) -> bool:
            return True

    with client:
        fake_vad = _Sherpa2OnlyResetVad()
        client.app.state.runtime.vad._vad = fake_vad
        with client.websocket_connect("/ws/client") as ws:
            init_msg = ws.receive_json()
            assert init_msg["event"] == "init"
            ws.send_json({"type": "stream_mode_start"})
            ack = ws.receive_json()
            assert ack["event"] == "stream_mode"
            assert ack["data"]["active"] is True
            assert fake_vad.reset_calls == 1
            ws.send_bytes((np.zeros(1600, dtype=np.int16)).tobytes())
            ws.send_json({"type": "stream_mode_stop"})
            stop_ack = ws.receive_json()
            assert stop_ack["event"] == "stream_mode"
            assert stop_ack["data"]["active"] is False
