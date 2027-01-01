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
    def __init__(
        self,
        models: list[str] | None = None,
        *,
        server_reachable: bool = True,
    ) -> None:
        self.call_count = 0
        self.models = ["qwen4-35b-a3b"] if models is None else list(models)
        self.server_reachable = server_reachable

    async def probe_models(self) -> list[str]:
        return list(self.models)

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


def _build_test_client(
    tmp_path: Path,
    asr_text: str = "鹅鹅鹅",
    *,
    llm: _FakeLLM | None = None,
    llm_model: str | None = None,
):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.enable_local_mic = False
    cfg.audio.max_volume_cap = 0.70
    if llm_model is not None:
        cfg.llm.model = llm_model
    fake_llm = llm or _FakeLLM()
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


def test_playback_interrupt_endpoint_stops_active_session_without_server_error(tmp_path: Path):
    client, _ = _build_test_client(tmp_path)
    with client:
        resp = client.post("/api/playback/control", json={"action": "interrupt"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["interaction_state"] == "IDLE"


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
        assert r.json()["settings"]["llm_disable_thinking"] is True

        r2 = client.patch(
            "/api/settings",
            json={"llm_disable_thinking": False, "llm_thinking_budget_tokens": 64},
        )
        assert r2.status_code == 200
        assert r2.json()["settings"]["llm_disable_thinking"] is False
        assert r2.json()["settings"]["llm_thinking_budget_tokens"] == 64

        r3 = client.patch("/api/settings", json={"llm_thinking_budget_tokens": 999})
        assert r3.status_code == 200
        assert r3.json()["settings"]["llm_thinking_budget_tokens"] == 256
        assert client.get("/api/health").json()["engines"]["llm"]["thinking_budget_tokens"] == 256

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


def test_settings_continuous_conversation_defaults_and_persistence(tmp_path: Path):
    """Verifies continuous conversation settings default on/60s and persist across app restarts."""
    client, _ = _build_test_client(tmp_path)
    with client:
        settings = client.get("/api/settings").json()["settings"]
        assert settings["continuous_conversation_enabled"] is True
        assert settings["continuous_conversation_timeout_sec"] == 60

        resp = client.patch(
            "/api/settings",
            json={
                "continuous_conversation_enabled": False,
                "continuous_conversation_timeout_sec": 90,
            },
        )
        assert resp.status_code == 200
        updated = resp.json()["settings"]
        assert updated["continuous_conversation_enabled"] is False
        assert updated["continuous_conversation_timeout_sec"] == 90

        resp2 = client.patch(
            "/api/settings", json={"continuous_conversation_timeout_sec": 0}
        )
        assert resp2.json()["settings"]["continuous_conversation_timeout_sec"] == 0

    client2, _ = _build_test_client(tmp_path)
    with client2:
        reloaded = client2.get("/api/settings").json()["settings"]
        assert reloaded["continuous_conversation_enabled"] is False
        assert reloaded["continuous_conversation_timeout_sec"] == 0


def test_ws_ptt_stop_does_not_block_receive_loop(tmp_path: Path):
    """Ensures a slow PTT turn cannot stall the WebSocket receive loop (ping still answers first)."""
    import asyncio

    client, _ = _build_test_client(tmp_path)
    with client:
        rt = client.app.state.runtime

        async def _slow_utterance(pcm, sample_rate=16000, source="web_ptt"):
            await asyncio.sleep(0.25)
            return {"route": "fast", "action": "ignored", "status": "ignored_filler"}

        rt.state_machine.handle_audio_utterance = _slow_utterance

        with client.websocket_connect("/ws/client") as ws:
            init_msg = ws.receive_json()
            assert init_msg["event"] == "init"
            assert init_msg["data"]["conversation_active"] is False

            ws.send_json({"type": "ptt_start"})
            ws.send_bytes((np.ones(4800, dtype=np.int16) * 1000).tobytes())
            ws.send_json({"type": "ptt_stop"})
            ws.send_json({"type": "ping"})

            seen: list[str] = []
            for _ in range(20):
                evt = ws.receive_json()
                seen.append(evt["event"])
                if evt["event"] == "command_result":
                    break

            assert "pong" in seen
            assert "command_result" in seen
            assert seen.index("pong") < seen.index("command_result")


async def test_probe_models_does_not_fabricate_configured_model_when_empty(monkeypatch):
    """LM Studio may return data: [] while reachable; health must not claim the configured model is loaded."""
    from app.ai.llm import LMStudioClient

    class _Resp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"object": "list", "data": []}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str, headers: dict | None = None) -> _Resp:
            return _Resp()

    monkeypatch.setattr("app.ai.llm.httpx.AsyncClient", _FakeAsyncClient)
    cfg = AppConfig()
    cfg.llm.base_url = "http://127.0.0.1:47832/v1"
    cfg.llm.model = "qwen4-35b-a3b-ud-iq4_xs"
    llm = LMStudioClient(cfg)
    assert await llm.probe_models() == []
    assert llm.server_reachable is True


def test_health_reports_unloaded_model_when_server_reachable_without_models(tmp_path: Path):
    """Prevents green/online LLM status when local server is reachable but no model is loaded."""
    server_dir = tmp_path / "unloaded"
    server_dir.mkdir()
    llm = _FakeLLM(models=[], server_reachable=True)
    client, _ = _build_test_client(server_dir, llm=llm)
    with client:
        info = client.get("/api/health").json()["engines"]["llm"]
        assert info["online"] is False
        assert info["server_reachable"] is True
        assert info["available_models"] == []
        assert "未加载" in info["detail"]

        test_res = client.post("/api/settings/test-llm").json()
        assert test_res["online"] is False
        assert "尚未加载" in test_res["error"]
        assert llm.call_count == 0


def test_health_reports_offline_when_llm_server_unreachable(tmp_path: Path):
    """Distinguishes an unreachable LLM server from a reachable server with no loaded model."""
    offline_dir = tmp_path / "offline"
    offline_dir.mkdir()
    llm = _FakeLLM(models=[], server_reachable=False)
    client, _ = _build_test_client(offline_dir, llm=llm)
    with client:
        info = client.get("/api/health").json()["engines"]["llm"]
        assert info["online"] is False
        assert info["server_reachable"] is False
        assert "未连接" in info["detail"]

        test_res = client.post("/api/settings/test-llm").json()
        assert test_res["online"] is False
        assert "无法连接" in test_res["error"]


def test_health_reports_configured_model_not_loaded(tmp_path: Path):
    """Keeps LLM offline when the server has another model loaded than the configured one."""
    mismatch_dir = tmp_path / "mismatch"
    mismatch_dir.mkdir()
    llm = _FakeLLM(models=["other-model"], server_reachable=True)
    client, _ = _build_test_client(
        mismatch_dir,
        llm=llm,
        llm_model="qwen4-35b-a3b-ud-iq4_xs",
    )
    with client:
        info = client.get("/api/health").json()["engines"]["llm"]
        assert info["online"] is False
        assert info["server_reachable"] is True
        assert info["available_models"] == ["other-model"]
        assert "配置模型" in info["detail"]

        test_res = client.post("/api/settings/test-llm").json()
        assert test_res["online"] is False
        assert "配置模型" in test_res["error"]
        assert llm.call_count == 0


def test_health_reports_online_when_configured_model_loaded(tmp_path: Path):
    """Confirms the default fake LLM with loaded models still reports online/reachable."""
    online_dir = tmp_path / "online"
    online_dir.mkdir()
    llm = _FakeLLM(models=["qwen4-35b-a3b"], server_reachable=True)
    client, _ = _build_test_client(online_dir, llm=llm)
    with client:
        info = client.get("/api/health").json()["engines"]["llm"]
        assert info["online"] is True
        assert info["server_reachable"] is True
        assert info["available_models"] == ["qwen4-35b-a3b"]


def test_frontend_assets_include_conversation_and_safe_markdown_ui(tmp_path: Path):
    """Prevents regressing removed home clutter, unsafe markdown, or old settings copy."""
    from pathlib import Path as _Path

    web = _Path(__file__).resolve().parents[1] / "app" / "web"
    index_html = (web / "index.html").read_text(encoding="utf-8")
    app_js = (web / "js" / "app.js").read_text(encoding="utf-8")
    home_js = (web / "js" / "views" / "home.js").read_text(encoding="utf-8")
    settings_js = (web / "js" / "views" / "settings.js").read_text(encoding="utf-8")
    markdown_js = (web / "js" / "markdown.js").read_text(encoding="utf-8")
    css = (web / "styles" / "main.css").read_text(encoding="utf-8")

    animals_js = (web / "js" / "views" / "animals.js").read_text(encoding="utf-8")
    assert "speech-dock" in index_html
    assert 'id="state-pill"' in index_html
    assert '<button id="state-pill"' in index_html
    assert "待唤醒" in index_html
    assert "markdown.js" in app_js
    assert "conversation_state" in app_js
    assert "settings_updated" in app_js
    assert "正在思考" in app_js
    assert "正在思考" in home_js
    assert "set-thinking-budget" in settings_js
    assert "STOPPABLE_STATES" in app_js
    assert 'action: "interrupt"' in app_js
    assert "withListeningPending" in app_js
    assert "handsfree-toggle" not in home_js
    assert "btn-hero-stop" not in home_js
    assert "text-drawer" not in home_js
    assert "now-playing" not in home_js
    assert "volume-hud" in home_js
    assert "volume-rail" not in home_js
    assert 'class="card voice-hero' not in home_js
    assert "input type=\"range\"" not in home_js
    assert "setPointerCapture" in home_js
    assert "pointerdown" in home_js
    assert "pointermove" in home_js
    assert "松开发送" in home_js
    assert "withListeningPending" in animals_js
    assert "handsFreeWake: true" in app_js
    assert "toggleHandsFreeWake" not in app_js
    assert "全本地离线闭环" not in settings_js
    assert "自动屏蔽 JBL 蓝牙麦" not in settings_js
    assert "模型未加载" in settings_js
    assert "server_reachable" in settings_js
    assert "settings-advanced-modal" in settings_js
    assert "ui-switch" in css
    assert "speech-dock" in css
    assert "state-pill.stoppable" in css
    assert ".volume-hud" in css
    assert ".volume-rail" not in css
    assert "top: 32dvh" in css
    assert ".status-dot.warn" in css
    assert "escapeHtml" in markdown_js
    assert "javascript:" not in markdown_js


def test_frontend_js_avoids_ios_12_unsupported_syntax():
    """iOS 12.4 Safari cannot parse optional chaining, nullish coalescing, or replaceAll."""
    web = Path(__file__).resolve().parents[1] / "app" / "web"
    forbidden = ("?.", "??", ".replaceAll(")
    offenders = []
    for path in sorted((web / "js").rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            if token in text:
                offenders.append(f"{path.relative_to(web)}: {token}")
    assert offenders == []
    home_js = (web / "js" / "views" / "home.js").read_text(encoding="utf-8")
    assert 'window.PointerEvent' in home_js
    assert 'touchstart' in home_js
