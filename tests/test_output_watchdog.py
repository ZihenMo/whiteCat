"""Verify output-device reachability probing, playback watchdog, HTTP APIs, and explicit errors."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import sys
import threading
import time
import types
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ai.llm import LLMResponse
from app.audio.player import (
    AudioPlayer,
    NullAudioSink,
    OutputDeviceResolution,
    resolve_output_device,
)
from app.config import AppConfig
from app.main import create_app


class _FakePortAudioError(RuntimeError):
    pass


def _device(
    idx: int,
    name: str,
    *,
    out: int = 2,
    inp: int = 0,
    sr: int = 44100,
    hostapi: int = 0,
) -> dict[str, Any]:
    return {
        "name": name,
        "hostapi": hostapi,
        "default_samplerate": sr,
        "max_output_channels": out,
        "max_input_channels": inp,
    }


class _FakeOutputStream:
    def __init__(self, sd: "_FakeSoundDevice", **kwargs: Any) -> None:
        self.sd = sd
        self.kwargs = kwargs
        self.active = False
        if not sd.omit_frames_written:
            self.frames_written = 0
        self.write_calls = 0
        self.device = kwargs.get("device")

    def __enter__(self) -> "_FakeOutputStream":
        behavior = self.sd.stream_behavior
        if behavior == "inactive":
            self.active = False
            return self
        if behavior == "open_error":
            raise _FakePortAudioError(
                "Error opening OutputStream: [Errno -9986] Internal PortAudio error"
            )
        self.active = True
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.active = False

    def _record_frames(self, data: Any) -> None:
        if hasattr(self, "frames_written"):
            self.frames_written += int(np.asarray(data).shape[0])

    def write(self, data: Any) -> bool | int | None:
        self.write_calls += 1
        behavior = self.sd.stream_behavior
        if behavior == "write_error":
            raise _FakePortAudioError(
                "Error opening OutputStream: [Errno -9986] Invalid device"
            )
        if behavior == "zero_frames":
            return 0
        if behavior == "inactive_frames":
            self.active = False
            return None
        self._record_frames(data)
        if behavior == "underflow":
            return True
        # Real python-sounddevice Stream.write() returns the underflowed flag: False = success.
        return False


class _FakeSoundDevice:
    def __init__(
        self,
        devices: list[dict[str, Any]],
        *,
        default_out: int | None = 0,
        default_in: int | None = -1,
        stream_behavior: str = "ok",
        omit_frames_written: bool = False,
    ) -> None:
        self.devices = devices
        self.default = SimpleNamespace(device=(default_in, default_out))
        self.hostapis = [{"name": "Core Audio"}, {"name": "Windows WASAPI"}]
        self.stream_behavior = stream_behavior
        self.omit_frames_written = omit_frames_written
        self.opened_streams: list[_FakeOutputStream] = []
        self.PortAudioError = _FakePortAudioError

    def query_devices(self, index: Any = None) -> Any:
        if index is None:
            return self.devices
        if isinstance(index, int):
            return self.devices[index]
        return self.devices

    def query_hostapis(self, index: Any = None) -> Any:
        if index is None:
            return self.hostapis
        return self.hostapis[int(index)]

    def OutputStream(self, **kwargs: Any) -> _FakeOutputStream:
        stream = _FakeOutputStream(self, **kwargs)
        self.opened_streams.append(stream)
        return stream

    def _terminate(self) -> None:
        return None

    def _initialize(self) -> None:
        return None


def _install_sd(monkeypatch: pytest.MonkeyPatch, fake: _FakeSoundDevice) -> None:
    module = types.ModuleType("sounddevice")
    module.query_devices = fake.query_devices  # type: ignore[attr-defined]
    module.query_hostapis = fake.query_hostapis  # type: ignore[attr-defined]
    module.OutputStream = fake.OutputStream  # type: ignore[attr-defined]
    module.PortAudioError = fake.PortAudioError  # type: ignore[attr-defined]
    module.default = fake.default  # type: ignore[attr-defined]
    module._terminate = fake._terminate  # type: ignore[attr-defined]
    module._initialize = fake._initialize  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sounddevice", module)


class _ApiTTS:
    name = "fake_tts"
    is_ready = True
    detail = "fake_tts"

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        return np.zeros(800, dtype=np.float32), 16000


class _ApiASR:
    is_ready = True
    detail = "fake_asr"

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


class _ApiLLM:
    server_reachable = True

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **kwargs: Any) -> LLMResponse:
        return LLMResponse(reply_text="我在呢！")


def _api_client(
    tmp_path: Path,
    *,
    output_device_name: str,
) -> tuple[TestClient, Any]:
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.enable_local_mic = False
    cfg.audio.output_device_name = output_device_name
    app = create_app(
        cfg,
        audio_sink=NullAudioSink(),
        runtime_overrides={"asr": _ApiASR(), "tts": _ApiTTS(), "llm": _ApiLLM()},
    )
    return TestClient(app), app


def _collect_events() -> tuple[list[tuple[str, dict[str, Any]]], Any]:
    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(event: str, data: dict[str, Any]) -> None:
        events.append((event, dict(data)))

    return events, on_event


def test_missing_configured_output_is_unavailable_without_silent_fallback():
    fake = _FakeSoundDevice([_device(0, "MacBook Pro扬声器")], default_out=0)
    res = resolve_output_device("JBL Pulse 3", sd_module=fake)
    assert isinstance(res, OutputDeviceResolution)
    assert res.index is None
    assert res.available is False
    assert res.status == "unavailable"
    assert "不可达" in res.reason and "JBL Pulse 3" in res.reason
    assert tuple(res) == (None, "JBL Pulse 3")

    cfg = AppConfig()
    cfg.audio.output_device_name = "JBL Pulse 3"
    player = AudioPlayer(cfg, sink=NullAudioSink(), sounddevice_module=fake, auto_probe=False)
    assert player.snapshot.output_device == "JBL Pulse 3"
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.output_available is False
    assert "不可达" in player.snapshot.output_error
    assert player._output_device_index is None
    assert player.get_output_status()["listed"] is False

    resolved = player.set_output_device("不存在的音箱")
    assert resolved == "不存在的音箱"
    assert player.snapshot.output_device == "不存在的音箱"
    assert player.snapshot.output_available is False
    assert "不存在的音箱" in player.snapshot.output_error
    assert player._output_device_index is None


def test_hfp_and_driver_only_outputs_are_filtered():
    fake = _FakeSoundDevice(
        [
            _device(0, "JBL Pulse 3 Hands-Free"),
            _device(1, "Primary Sound Driver"),
            _device(2, "扬声器 (JBL Pulse 3)"),
        ],
        default_out=0,
    )
    hfp_only = resolve_output_device("Hands-Free", sd_module=fake)
    assert not hfp_only.available
    assert hfp_only.listed is True
    assert "HFP" in hfp_only.reason
    driver_only = resolve_output_device("Primary Sound Driver", sd_module=fake)
    assert not driver_only.available
    assert driver_only.listed is True
    assert "驱动" in driver_only.reason
    preferred = resolve_output_device("JBL Pulse 3", sd_module=fake)
    assert preferred.available is True
    assert preferred.index == 2
    assert preferred.name == "扬声器 (JBL Pulse 3)"


def test_health_and_devices_api_distinguish_listed_from_reachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fake = _FakeSoundDevice([_device(0, "MacBook Pro扬声器")], default_out=0)
    _install_sd(monkeypatch, fake)
    client, app = _api_client(tmp_path, output_device_name="JBL Pulse 3")
    with client:
        health = client.get("/api/health").json()
        assert health["output_device"] == "JBL Pulse 3"
        assert health["output_status"] == "unavailable"
        assert health["output_available"] is False
        assert health["output_device_listed"] is False
        assert "不可达" in health["output_error"] and "JBL Pulse 3" in health["output_error"]
        assert health["audio_output"]["listed"] is False
        assert health["audio_output"]["status"] == "unavailable"

        devices = client.get("/api/audio/devices").json()
        assert devices["current_output"] == "JBL Pulse 3"
        assert devices["current_output_status"] == "unavailable"
        assert devices["current_output_available"] is False
        assert devices["current_output_listed"] is False
        assert "不可达" in devices["current_output_error"]
        names = [d["name"] for d in devices["outputs"]]
        assert "MacBook Pro扬声器" in names
        assert all(d["is_current"] is False for d in devices["outputs"])

        patched = client.patch(
            "/api/settings", json={"output_device_name": "MacBook Pro扬声器"}
        )
        assert patched.status_code == 200
        test_resp = client.post("/api/audio/test_output", json={})
        assert test_resp.status_code == 200
        assert test_resp.json()["ok"] is True

        health2 = client.get("/api/health").json()
        assert health2["output_device"] == "MacBook Pro扬声器"
        assert health2["output_status"] == "ok"
        assert health2["output_available"] is True
        assert health2["output_device_listed"] is True
        assert health2["output_error"] == ""

        devices2 = client.get("/api/audio/devices").json()
        assert devices2["current_output_listed"] is True
        assert devices2["current_output_available"] is True
        current = [d for d in devices2["outputs"] if d["is_current"]]
        assert len(current) == 1
        assert current[0]["name"] == "MacBook Pro扬声器"
        assert current[0]["reachable"] is True
        assert app.state.runtime.player.snapshot.output_device == "MacBook Pro扬声器"


def test_startup_probe_failure_marks_unavailable_and_emits_single_system_error():
    events, on_event = _collect_events()
    fake = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")], default_out=0, stream_behavior="write_error"
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(
        cfg,
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=True,
    )
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.output_available is False
    assert player.snapshot.output_probed is True
    assert "输出设备不可达" in player.snapshot.output_error
    assert "扬声器 (JBL Pulse 3)" in player.snapshot.output_error

    errs = [data for evt, data in events if evt == "system_error"]
    assert len(errs) == 1
    assert errs[0]["code"] == "audio_output_error"
    assert "输出设备不可达" in errs[0]["message"]

    played = asyncio.run(
        player.play_tts_pcm(
            np.full(4000, 0.1, dtype=np.float32),
            16000,
            lead_in_ms=0,
            tail_ms=0,
        )
    )
    assert played == 0.0
    assert player.snapshot.status == "idle"
    assert len([d for evt, d in events if evt == "system_error"]) == 1


def test_probe_detects_zero_frame_stream_and_switch_self_check_failure(monkeypatch):
    events, on_event = _collect_events()
    fake = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")], default_out=0, stream_behavior="zero_frames"
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(
        cfg,
        sink=NullAudioSink(),
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=False,
    )
    result = player.probe_output_device()
    assert result["ok"] is False
    assert result["status"] == "unavailable"
    assert "输出设备不可达" in result["reason"]
    assert "音频帧" in result["reason"]
    assert player.snapshot.output_available is False
    assert player.snapshot.output_status == "unavailable"
    errs = [data for evt, data in events if evt == "system_error"]
    assert len(errs) == 1
    assert "音频帧" in errs[0]["message"]

    # Switching device also runs the self-check and reports failure without pretending playback.
    fake.stream_behavior = "write_error"
    player.set_output_device("扬声器 (JBL Pulse 3)")
    assert player.snapshot.output_available is False
    assert player.snapshot.output_status == "unavailable"
    assert len([d for evt, d in events if evt == "system_error"]) == 2


class _FlakyHardwareSink:
    """Custom sink simulating a Bluetooth endpoint disappearing mid-playback."""

    def __init__(self, *, fail_after_chunks: int = 2) -> None:
        self.fail_after_chunks = fail_after_chunks
        self.calls = 0
        self.chunks_seen = 0
        self.fail_enabled = True

    def play_pcm_chunks(
        self,
        chunks: Any,
        *,
        sample_rate: int,
        channels: int,
        device_index: int | None,
        volume_getter: Any,
        stop_event: threading.Event,
        pause_event: threading.Event,
        on_progress: Any = None,
    ) -> float:
        self.calls += 1
        if self.fail_enabled and self.calls > 1:
            raise _FakePortAudioError(
                "Error opening OutputStream: [Errno -9986] Invalid device"
            )
        played = 0.0
        for chunk in chunks:
            if stop_event.is_set():
                break
            arr = np.asarray(chunk, dtype=np.float32)
            if arr.size == 0:
                continue
            self.chunks_seen += 1
            if self.fail_enabled and self.calls == 1 and self.chunks_seen >= self.fail_after_chunks:
                raise _FakePortAudioError(
                    "Error opening OutputStream: [Errno -9986] Invalid device"
                )
            played += arr.shape[0] / float(sample_rate)
            if on_progress:
                on_progress(played)
        return played


def test_watchdog_interrupts_playback_on_device_disappearance_once_and_recovers():
    events, on_event = _collect_events()
    fake = _FakeSoundDevice([_device(0, "扬声器 (JBL Pulse 3)")], default_out=0)
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    sink = _FlakyHardwareSink(fail_after_chunks=2)
    player = AudioPlayer(
        cfg,
        sink=sink,
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=False,
    )

    async def _exercise() -> float:
        return await player.play_tts_pcm(
            np.full(16000, 0.12, dtype=np.float32),
            16000,
            lead_in_ms=0,
            tail_ms=0,
        )

    played = asyncio.run(_exercise())
    assert played == 0.0
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.output_available is False
    assert "输出设备不可达" in player.snapshot.output_error
    assert "扬声器 (JBL Pulse 3)" in player.snapshot.output_error
    assert player.snapshot.status == "idle"
    errs = [data for evt, data in events if evt == "system_error"]
    assert len(errs) == 1
    assert errs[0]["code"] == "audio_output_error"
    assert "-9986" in errs[0]["message"] or "已断开" in errs[0]["message"]

    # Repeated playback attempts while unavailable (even if the probe fails for a different reason)
    # must not spam system_error.
    fake.stream_behavior = "zero_frames"
    played_again = asyncio.run(_exercise())
    assert played_again == 0.0
    assert len([d for evt, d in events if evt == "system_error"]) == 1

    # Re-selecting / re-probing a healthy device recovers playback.
    sink.fail_enabled = False
    fake.stream_behavior = "ok"
    player.set_output_device("扬声器 (JBL Pulse 3)")
    assert player.snapshot.output_status == "ok"
    assert player.snapshot.output_available is True
    recovered = asyncio.run(_exercise())
    assert recovered > 0.0
    assert player.snapshot.status == "idle"
    assert len([d for evt, d in events if evt == "system_error"]) == 1


class _StalledSink:
    """Simulates a stream that accepts a chunk then produces no frames (e.g. firmware hang)."""

    def __init__(self) -> None:
        self.wrote = 0

    def play_pcm_chunks(
        self,
        chunks: Any,
        *,
        sample_rate: int,
        channels: int,
        device_index: int | None,
        volume_getter: Any,
        stop_event: threading.Event,
        pause_event: threading.Event,
        on_progress: Any = None,
    ) -> float:
        iterator = iter(chunks)
        next(iterator, None)
        deadline = time.monotonic() + 5.0
        while not stop_event.is_set() and time.monotonic() < deadline:
            time.sleep(0.02)
        return 0.0


def test_queue_playback_watchdog_aborts_media_and_resets_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("app.audio.player.get_ffmpeg_exe", lambda: None)
    events, on_event = _collect_events()
    fake = _FakeSoundDevice([_device(0, "扬声器 (JBL Pulse 3)")], default_out=0)
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    wav_path = tmp_path / "song.wav"
    samples = (np.sin(np.linspace(0, 300, 16000)) * 8000).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples.tobytes())
    player = AudioPlayer(
        cfg,
        sink=_FlakyHardwareSink(fail_after_chunks=2),
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=False,
    )
    track = {
        "id": 1,
        "title": "小燕子",
        "category": "song",
        "audio_path": str(wav_path),
        "duration_sec": 1.0,
    }

    async def _run_queue() -> str:
        await player.play_queue([track], prefer_mode="audio")
        deadline = time.monotonic() + 2.0
        while not [evt for evt, _ in events if evt == "system_error"] and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        for _ in range(20):
            if player.snapshot.status == "idle" and player._output_failure_latched:
                break
            await asyncio.sleep(0.02)
        return player.snapshot.status

    status = asyncio.run(_run_queue())
    assert status == "idle"
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.output_available is False
    assert "输出设备不可达" in player.snapshot.output_error
    errs = [data for evt, data in events if evt == "system_error"]
    assert len(errs) == 1
    assert errs[0]["code"] == "audio_output_error"
    assert "输出设备不可达" in errs[0]["message"]


def test_watchdog_stall_timeout_interrupts_within_threshold():
    events, on_event = _collect_events()
    fake = _FakeSoundDevice([_device(0, "扬声器 (JBL Pulse 3)")], default_out=0)
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    cfg.audio.output_watchdog_stall_timeout_sec = 0.25
    player = AudioPlayer(
        cfg,
        sink=_StalledSink(),
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=False,
    )
    started = time.monotonic()
    played = asyncio.run(
        player.play_tts_pcm(
            np.full(16000, 0.12, dtype=np.float32),
            16000,
            lead_in_ms=0,
            tail_ms=0,
        )
    )
    elapsed = time.monotonic() - started
    assert played == 0.0
    assert elapsed < 1.5
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.status == "idle"
    assert "没有音频输出" in player.snapshot.output_error
    errs = [data for evt, data in events if evt == "system_error"]
    assert len(errs) == 1
    assert "没有音频输出" in errs[0]["message"]


def test_test_output_endpoint_success_unreachable_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fake = _FakeSoundDevice([_device(0, "扬声器 (JBL Pulse 3)")], default_out=0)
    _install_sd(monkeypatch, fake)
    client, app = _api_client(tmp_path, output_device_name="扬声器 (JBL Pulse 3)")
    with client:
        ok_resp = client.post("/api/audio/test_output", json={})
        assert ok_resp.status_code == 200
        ok_data = ok_resp.json()
        assert ok_data["ok"] is True
        assert ok_data["status"] == "ok"
        assert ok_data["device"] == "扬声器 (JBL Pulse 3)"
        assert ok_data["duration_sec"] > 0
        assert "输出测试提示音" in ok_data["message"]
        assert app.state.runtime.player.sink.total_chunks_written > 0

        no_body = client.post("/api/audio/test_output")
        assert no_body.status_code == 200
        assert no_body.json()["ok"] is True

        fail_resp = client.post(
            "/api/audio/test_output", json={"device_name": "不存在的音箱"}
        )
        assert fail_resp.status_code == 200
        fail = fail_resp.json()
        assert fail["ok"] is False
        assert fail["status"] == "unavailable"
        assert "输出设备不可达" in fail["error"]
        assert "不存在的音箱" in fail["error"]
        assert fail["duration_sec"] == 0.0
        # Testing another unreachable endpoint must not corrupt the current healthy output state.
        health = client.get("/api/health").json()
        assert health["output_status"] == "ok"
        assert health["output_available"] is True
        assert health["output_device"] == "扬声器 (JBL Pulse 3)"

        # Probe failure on the listed current device returns structured failure and is reflected
        # as "listed but unreachable" in both health and device APIs.
        fake.stream_behavior = "write_error"
        probe_fail = client.post("/api/audio/test_output", json={})
        assert probe_fail.status_code == 200
        assert probe_fail.json()["ok"] is False
        assert "输出设备不可达" in probe_fail.json()["error"]

        failed_health = client.get("/api/health").json()
        assert failed_health["output_status"] == "unavailable"
        assert failed_health["output_available"] is False
        assert failed_health["output_device_listed"] is True
        assert "不可达" in failed_health["output_error"]
        failed_devices = client.get("/api/audio/devices").json()
        assert failed_devices["current_output_listed"] is True
        assert failed_devices["current_output_available"] is False
        failed_current = [d for d in failed_devices["outputs"] if d["is_current"]]
        assert len(failed_current) == 1
        assert failed_current[0]["reachable"] is False
        assert "不可达" in failed_current[0]["error"]

        # Invalid inputs are validated (4xx) instead of raising 500.
        assert client.post("/api/audio/test_output", json={"duration_ms": 99999}).status_code == 400
        assert client.post("/api/audio/test_output", json={"duration_ms": 10}).status_code == 400
        assert client.post("/api/audio/test_output", json={"duration_ms": "abc"}).status_code in (
            400,
            422,
        )
        assert client.post("/api/audio/test_output", json={"device_name": "   "}).status_code == 400
        assert client.post("/api/audio/test_output", json={"unknown": 1}).status_code == 422
        assert client.post("/api/audio/test_output", json=[]).status_code == 422


class _ReconnectingSoundDevice(_FakeSoundDevice):
    """Stale PortAudio handles after Bluetooth/WASAPI reconnect: broken until _initialize()."""

    def __init__(
        self,
        devices: list[dict[str, Any]],
        *,
        default_out: int | None = 0,
        stream_behavior: str = "ok",
        healthy_devices: list[dict[str, Any]] | None = None,
        healthy_behavior: str = "ok",
    ) -> None:
        super().__init__(devices, default_out=default_out, stream_behavior=stream_behavior)
        self.terminate_calls = 0
        self.initialize_calls = 0
        self.reinit_recovers = False
        self._healthy_devices = list(healthy_devices if healthy_devices is not None else devices)
        self._healthy_behavior = healthy_behavior

    def _terminate(self) -> None:
        self.terminate_calls += 1

    def _initialize(self) -> None:
        self.initialize_calls += 1
        if self.reinit_recovers:
            self.devices = list(self._healthy_devices)
            self.stream_behavior = self._healthy_behavior
            self.reinit_recovers = False


def test_probe_reinitializes_portaudio_once_and_recovers_playback():
    events, on_event = _collect_events()
    fake = _ReconnectingSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")],
        default_out=0,
        stream_behavior="open_error",
        healthy_behavior="ok",
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(cfg, on_event=on_event, sounddevice_module=fake, auto_probe=True)

    # Startup probe failed, tried exactly one PortAudio reset, then reported once.
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.output_available is False
    assert player._output_failure_latched is True
    assert fake.terminate_calls == 1
    assert fake.initialize_calls == 1
    assert len([d for evt, d in events if evt == "system_error"]) == 1

    # Bluetooth reconnects but PortAudio still holds stale handles until re-initialized.
    fake.reinit_recovers = True
    played = asyncio.run(
        player.play_tts_pcm(
            np.full(4000, 0.1, dtype=np.float32),
            16000,
            lead_in_ms=0,
            tail_ms=0,
        )
    )
    assert played > 0.0
    assert fake.terminate_calls == 2
    assert fake.initialize_calls == 2
    assert player.snapshot.output_status == "ok"
    assert player.snapshot.output_available is True
    assert player._output_failure_latched is False
    assert len([d for evt, d in events if evt == "system_error"]) == 1

    # A new failure with the same wording after recovery must notify again (dedupe was reset).
    fake.stream_behavior = "open_error"
    played_again = asyncio.run(
        player.play_tts_pcm(
            np.full(4000, 0.1, dtype=np.float32),
            16000,
            lead_in_ms=0,
            tail_ms=0,
        )
    )
    assert played_again == 0.0
    assert player.snapshot.output_status == "unavailable"
    assert player._output_failure_latched is True
    assert len([d for evt, d in events if evt == "system_error"]) == 2


def test_probe_reinitializes_portaudio_when_device_list_is_stale():
    events, on_event = _collect_events()
    fake = _ReconnectingSoundDevice(
        [],
        default_out=None,
        stream_behavior="ok",
        healthy_devices=[_device(0, "扬声器 (JBL Pulse 3)")],
        healthy_behavior="ok",
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(
        cfg,
        sink=NullAudioSink(),
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=False,
    )
    assert player.snapshot.output_status == "unavailable"

    # The speaker is back, but PortAudio still returns an empty device list until refreshed.
    fake.reinit_recovers = True
    result = player.probe_output_device()
    assert result["ok"] is True
    assert result["status"] == "ok"
    assert result["frames_written"] > 0
    assert result["device"] == "扬声器 (JBL Pulse 3)"
    assert fake.initialize_calls == 1
    assert fake.terminate_calls == 1
    assert player.snapshot.output_status == "ok"
    assert player.snapshot.output_available is True
    assert player._output_failure_latched is False
    assert [d for evt, d in events if evt == "system_error"] == []


def test_devices_api_does_not_mark_wrong_endpoint_when_index_is_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fake = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)"), _device(1, "MacBook Pro扬声器")],
        default_out=0,
    )
    _install_sd(monkeypatch, fake)
    client, app = _api_client(tmp_path, output_device_name="扬声器 (JBL Pulse 3)")
    with client:
        player = app.state.runtime.player
        assert player._output_device_index == 0
        # Bluetooth disconnect + re-enumeration reuses index 0 for a different endpoint.
        fake.devices = [_device(0, "MacBook Pro扬声器")]
        player._record_output_failure(
            "输出设备不可达：扬声器 (JBL Pulse 3) 当前未连接或已断开"
        )
        devices = client.get("/api/audio/devices").json()
        assert devices["current_output_available"] is False
        assert all(d["is_current"] is False for d in devices["outputs"])


def test_probe_treats_sounddevice_write_false_as_success():
    events, on_event = _collect_events()
    fake = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")], default_out=0, stream_behavior="ok"
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(
        cfg,
        sink=NullAudioSink(),
        on_event=on_event,
        sounddevice_module=fake,
        auto_probe=True,
    )
    assert fake.opened_streams
    assert all(s.write_calls >= 2 for s in fake.opened_streams)
    assert player.snapshot.output_status == "ok"
    assert player.snapshot.output_available is True
    assert player.snapshot.output_probed is True
    assert player.snapshot.output_error == ""
    assert player._output_failure_latched is False
    assert [d for evt, d in events if evt == "system_error"] == []

    result = player.probe_output_device()
    assert result["ok"] is True
    assert result["status"] == "ok"
    assert result["frames_written"] > 0
    assert result["device"] == "扬声器 (JBL Pulse 3)"
    assert result["reason"] == "" and result["error"] == ""


def test_probe_underflow_true_is_not_failure_and_zero_int_still_fails():
    fake = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")], default_out=0, stream_behavior="underflow"
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(
        cfg,
        sink=NullAudioSink(),
        sounddevice_module=fake,
        auto_probe=False,
    )
    underflow_result = player.probe_output_device()
    assert underflow_result["ok"] is True
    assert underflow_result["status"] == "ok"
    assert underflow_result["frames_written"] > 0
    assert "未消费任何音频帧" not in underflow_result["reason"]
    assert player.snapshot.output_status == "ok"
    assert player.snapshot.output_available is True

    # A literal integer 0 return still means zero frames consumed and must be reported unavailable.
    fake.stream_behavior = "zero_frames"
    zero_result = player.probe_output_device()
    assert zero_result["ok"] is False
    assert zero_result["status"] == "unavailable"
    assert "输出设备不可达" in zero_result["reason"]
    assert "音频帧" in zero_result["reason"]
    assert "未消费任何音频帧" in zero_result["reason"]
    assert player.snapshot.output_status == "unavailable"
    assert player.snapshot.output_available is False


def test_probe_write_exception_reports_chinese_reason_and_missing_frames_written_succeeds():
    fake = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")], default_out=0, stream_behavior="write_error"
    )
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(
        cfg,
        sink=NullAudioSink(),
        sounddevice_module=fake,
        auto_probe=False,
    )
    failed = player.probe_output_device()
    assert failed["ok"] is False
    assert failed["status"] == "unavailable"
    assert "输出设备不可达" in failed["reason"]
    assert "JBL Pulse 3" in failed["reason"]
    assert "OutputStream" in failed["reason"] or "Invalid device" in failed["reason"]

    # macOS/CoreAudio OutputStream has no frames_written attribute; success must not depend on it.
    driftless = _FakeSoundDevice(
        [_device(0, "扬声器 (JBL Pulse 3)")],
        default_out=0,
        stream_behavior="ok",
        omit_frames_written=True,
    )
    player2 = AudioPlayer(
        cfg,
        sink=NullAudioSink(),
        sounddevice_module=driftless,
        auto_probe=False,
    )
    ok_result = player2.probe_output_device()
    assert ok_result["ok"] is True
    assert ok_result["status"] == "ok"
    assert ok_result["frames_written"] > 0
    assert player2.snapshot.output_status == "ok"


def test_sounddevice_sink_playback_accepts_bool_false_write_result():
    fake = _FakeSoundDevice([_device(0, "扬声器 (JBL Pulse 3)")], default_out=0)
    cfg = AppConfig()
    cfg.audio.output_device_name = "扬声器 (JBL Pulse 3)"
    player = AudioPlayer(cfg, sounddevice_module=fake, auto_probe=True)
    assert player.snapshot.output_status == "ok"
    played = asyncio.run(
        player.play_tts_pcm(
            np.full(4000, 0.1, dtype=np.float32),
            16000,
            lead_in_ms=0,
            tail_ms=0,
        )
    )
    assert played > 0.0
    assert player.snapshot.output_status == "ok"
    assert player.snapshot.output_available is True
    assert player._output_failure_latched is False
