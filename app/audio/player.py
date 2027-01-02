"""Cross-platform single-channel audio player with strict interrupt, ear-safe volume cap, and fade-out."""

from __future__ import annotations

import asyncio
import logging
import queue
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

import numpy as np

from app.audio.chimes import apply_cosine_fades, generate_cue
from app.audio.echo_gate import PlaybackReference
from app.config import AppConfig
from app.media.library import get_ffmpeg_exe

logger = logging.getLogger(__name__)

# Keywords indicating degraded Bluetooth HFP/Hands-Free audio profiles that must be avoided
_AVOID_HFP_KEYWORDS = ("hands-free", "hands free", "hfp", "ag audio", "headset")
# Virtual/mapper/driver-only endpoints that never render audio to a physical speaker
_AVOID_DRIVER_KEYWORDS = (
    "primary sound driver",
    "sound mapper",
    "microsoft sound mapper",
    "audio mapper",
    "主声音驱动程序",
    "声音映射器",
)
_OUTPUT_UNAVAILABLE_PREFIX = "输出设备不可达："


class AudioOutputUnavailableError(RuntimeError):
    """Raised when the selected output endpoint cannot actually render audio frames."""

    def __init__(self, message: str, *, device: str = "") -> None:
        super().__init__(message)
        self.device = device or ""


class _ZeroFramesProbeError(RuntimeError):
    """Internal marker for an output stream that opened but consumed/rendered zero frames."""


def _write_result_is_zero_frames(ret: Any) -> bool:
    """Return True only for a literal zero frame count.

    `python-sounddevice` `Stream.write()` returns the `underflowed` flag (`False` on success,
    `True` when an underflow happened), and `bool` is an `int` subclass where `False == 0`, so
    the bool check must come first.
    """
    if isinstance(ret, bool):
        return False
    return isinstance(ret, int) and ret == 0


def _write_result_underflowed(ret: Any) -> bool:
    """Return True when `Stream.write()` reported an underflow (stream still consumed data)."""
    return isinstance(ret, bool) and ret


def _load_sounddevice() -> Any:
    import sounddevice as sd

    return sd


def _is_output_hardware_error(exc: BaseException) -> bool:
    """Return True for PortAudio / stream / invalid-device failures across macOS and Windows."""
    if isinstance(exc, AudioOutputUnavailableError):
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    markers = (
        "portaudio",
        "outputstream",
        "paerrorcode",
        "audio unit",
        "invalid device",
        "device unavailable",
        "device not found",
        "stream is stopped",
        "stream is not running",
        "-9986",
        "-9992",
        "-9985",
        "-9979",
    )
    return any(marker in text for marker in markers)


def _describe_hardware_error(exc: BaseException, device_name: str) -> str:
    raw = str(exc).strip() or type(exc).__name__
    lowered = raw.lower()
    label = device_name or "当前输出设备"
    if (
        "-9986" in lowered
        or "invalid device" in lowered
        or "device unavailable" in lowered
        or "device not found" in lowered
    ):
        return (
            f"{_OUTPUT_UNAVAILABLE_PREFIX}{label} 当前未连接或已断开"
            f"（设备索引失效，可能蓝牙重连后已断开：{raw[:100]}）"
        )
    return f"{_OUTPUT_UNAVAILABLE_PREFIX}{label} 当前未连接或已断开（{raw[:120]}）"


@dataclass(frozen=True)
class OutputDeviceResolution:
    """Result of resolving the configured output device against currently listed endpoints."""

    requested_name: str
    index: int | None
    name: str
    available: bool
    status: str = "ok"  # "ok" | "unavailable"
    reason: str = ""
    listed: bool = False

    def __iter__(self) -> Iterator[int | None | str]:
        # Backward compatible with the old `idx, name = resolve_output_device(...)` contract.
        yield self.index
        yield self.name

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_name": self.requested_name,
            "index": self.index,
            "name": self.name,
            "available": self.available,
            "status": self.status,
            "reason": self.reason,
            "listed": self.listed,
        }


def list_audio_devices(sd_module: Any | None = None) -> dict[str, list[dict[str, Any]]]:
    """Enumerate available output and input devices via sounddevice."""
    outputs: list[dict[str, Any]] = []
    inputs: list[dict[str, Any]] = []
    try:
        sd = sd_module if sd_module is not None else _load_sounddevice()

        default_in, default_out = sd.default.device
        for idx, dev in enumerate(sd.query_devices()):
            name = str(dev.get("name", ""))
            hostapi = ""
            try:
                hostapi = str(sd.query_hostapis(dev["hostapi"])["name"])
            except Exception:
                pass
            lower_name = name.lower()
            is_hfp = any(k in lower_name for k in _AVOID_HFP_KEYWORDS)
            is_driver_only = any(k in lower_name for k in _AVOID_DRIVER_KEYWORDS)
            entry = {
                "index": idx,
                "name": name,
                "hostapi": hostapi,
                "sample_rate": int(dev.get("default_samplerate", 44100)),
                "is_hfp_warning": is_hfp,
                "is_driver_only": is_driver_only,
            }
            if dev.get("max_output_channels", 0) > 0:
                outputs.append(
                    {
                        **entry,
                        "channels": int(dev["max_output_channels"]),
                        "is_default": idx == default_out,
                        "is_valid": not is_hfp and not is_driver_only,
                    }
                )
            if dev.get("max_input_channels", 0) > 0:
                inputs.append(
                    {**entry, "channels": int(dev["max_input_channels"]), "is_default": idx == default_in}
                )
    except Exception as exc:
        logger.warning("Unable to enumerate audio devices: %s", exc)
    return {"outputs": outputs, "inputs": inputs}


def resolve_output_device(preferred_name: str, *, sd_module: Any | None = None) -> OutputDeviceResolution:
    """Find the configured output device without silently falling back to the system default.

    Empty configured name intentionally means "system default". A non-empty configured name must
    match a listed, non-HFP, non-driver-only output endpoint; otherwise it returns an explicit
    unavailable status and Chinese reason instead of quietly playing through another speaker.
    """
    raw_devices = (
        list_audio_devices(sd_module=sd_module) if sd_module is not None else list_audio_devices()
    )
    devices = raw_devices["outputs"]
    wanted = (preferred_name or "").strip()

    if wanted:
        needle = wanted.lower()
        matches = [d for d in devices if needle in str(d.get("name", "")).lower()]
        if not matches:
            reason = (
                f"{_OUTPUT_UNAVAILABLE_PREFIX}{wanted} 当前未连接或已断开（未找到匹配的输出设备）"
            )
            return OutputDeviceResolution(
                requested_name=wanted,
                index=None,
                name=wanted,
                available=False,
                status="unavailable",
                reason=reason,
                listed=False,
            )

        valid = [
            d
            for d in matches
            if not d.get("is_hfp_warning") and not d.get("is_driver_only")
        ]
        if not valid:
            if all(d.get("is_driver_only") for d in matches):
                reason = (
                    f"{_OUTPUT_UNAVAILABLE_PREFIX}{wanted} 仅为虚拟/映射驱动设备，无法实际发声"
                )
            else:
                names = "、".join(str(d["name"]) for d in matches[:2])
                reason = (
                    f"{_OUTPUT_UNAVAILABLE_PREFIX}{names} 当前仅有蓝牙 HFP/免提降级端点，"
                    "请改用 A2DP 立体声输出"
                )
            return OutputDeviceResolution(
                requested_name=wanted,
                index=None,
                name=wanted,
                available=False,
                status="unavailable",
                reason=reason,
                listed=True,
            )

        def _rank(d: dict[str, Any]) -> tuple[int, int]:
            api = str(d.get("hostapi", "")).lower()
            api_score = 3 if "wasapi" in api or "core audio" in api else (2 if "directsound" in api else 1)
            ch_score = 1 if int(d.get("channels", 2) or 0) >= 2 else 0
            return (api_score, ch_score)

        chosen = max(valid, key=_rank)
        return OutputDeviceResolution(
            requested_name=wanted,
            index=int(chosen["index"]),
            name=str(chosen["name"]),
            available=True,
            status="ok",
            reason="",
            listed=True,
        )

    if not devices:
        reason = f"{_OUTPUT_UNAVAILABLE_PREFIX}系统未检测到任何可用的音频输出设备"
        return OutputDeviceResolution(
            requested_name="",
            index=None,
            name="System Default",
            available=False,
            status="unavailable",
            reason=reason,
            listed=False,
        )

    valid_devices = [
        d for d in devices if not d.get("is_hfp_warning") and not d.get("is_driver_only")
    ]
    if not valid_devices:
        reason = f"{_OUTPUT_UNAVAILABLE_PREFIX}未找到非 HFP/非虚拟的有效音频输出设备"
        return OutputDeviceResolution(
            requested_name="",
            index=None,
            name="System Default",
            available=False,
            status="unavailable",
            reason=reason,
            listed=True,
        )
    default_candidates = [d for d in valid_devices if d.get("is_default")]
    chosen = default_candidates[0] if default_candidates else valid_devices[0]
    return OutputDeviceResolution(
        requested_name="",
        index=int(chosen["index"]),
        name=str(chosen["name"]),
        available=True,
        status="ok",
        reason="",
        listed=True,
    )


class AudioSink(Protocol):
    """Low-level blocking audio playback sink (injectable for tests)."""

    def play_pcm_chunks(
        self,
        chunks: Any,
        *,
        sample_rate: int,
        channels: int,
        device_index: int | None,
        volume_getter: Callable[[], float],
        stop_event: threading.Event,
        pause_event: threading.Event,
        on_progress: Callable[[float], None] | None = None,
    ) -> float: ...


def _resample_linear(arr: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Fast linear resampler so 22050Hz/16000Hz TTS plays cleanly on 44100Hz/48000Hz WASAPI devices."""
    if src_sr == dst_sr or arr.size == 0 or src_sr <= 0 or dst_sr <= 0:
        return arr
    n_src = arr.shape[0]
    n_dst = max(1, int(round(n_src * dst_sr / float(src_sr))))
    x_old = np.linspace(0.0, 1.0, n_src, endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_dst, endpoint=False)
    if arr.ndim == 1:
        return np.interp(x_new, x_old, arr).astype(np.float32)
    cols = [np.interp(x_new, x_old, arr[:, ch]) for ch in range(arr.shape[1])]
    return np.column_stack(cols).astype(np.float32)


def _query_output_format(sd: Any, device_index: int | None) -> tuple[int, int]:
    """Return a safe (samplerate, channels) pair for opening an output stream."""
    sample_rate = 44100
    channels = 2
    if device_index is not None:
        try:
            info = sd.query_devices(device_index)
            dev_sr = int(info.get("default_samplerate") or 0)
            dev_max_ch = int(info.get("max_output_channels") or 0)
            if dev_sr > 0:
                sample_rate = dev_sr
            if dev_max_ch >= 2:
                channels = 2
            elif dev_max_ch == 1:
                channels = 1
        except Exception:
            pass
    return sample_rate, channels


def _device_label(sd: Any, device_index: int | None) -> str:
    if device_index is None:
        return "System Default"
    try:
        info = sd.query_devices(device_index)
        return str(info.get("name") or f"设备 #{device_index}")
    except Exception:
        return f"设备 #{device_index}"


class SoundDeviceSink:
    """Real PortAudio output sink with WASAPI resampling, fade-in, and smooth interrupt fade-out."""

    def __init__(self, config: AppConfig | None = None, sounddevice_module: Any | None = None) -> None:
        self._config = config
        self._sd_module = sounddevice_module

    def _sd(self) -> Any:
        return self._sd_module if self._sd_module is not None else _load_sounddevice()

    def _write_error_threshold(self) -> int:
        if self._config is None:
            return 3
        return max(1, int(getattr(self._config.audio, "output_watchdog_write_error_threshold", 3)))

    def play_pcm_chunks(
        self,
        chunks: Any,
        *,
        sample_rate: int,
        channels: int,
        device_index: int | None,
        volume_getter: Callable[[], float],
        stop_event: threading.Event,
        pause_event: threading.Event,
        on_progress: Callable[[float], None] | None = None,
    ) -> float:
        sd = self._sd()
        out_sr = sample_rate
        out_ch = channels
        device_label = _device_label(sd, device_index)

        def _open_stream(dev_idx: int | None) -> Any:
            nonlocal out_sr, out_ch
            out_sr = sample_rate
            out_ch = channels
            if dev_idx is not None:
                try:
                    info = sd.query_devices(dev_idx)
                    dev_sr = int(info.get("default_samplerate") or 0)
                    dev_max_ch = int(info.get("max_output_channels") or 0)
                    if dev_sr > 0:
                        out_sr = dev_sr
                    if dev_max_ch >= 2:
                        out_ch = 2
                    elif dev_max_ch == 1:
                        out_ch = 1
                except Exception:
                    pass
            kwargs: dict[str, Any] = {
                "samplerate": out_sr,
                "channels": out_ch,
                "dtype": "float32",
            }
            if dev_idx is not None:
                kwargs["device"] = dev_idx
            return sd.OutputStream(**kwargs)

        try:
            stream_ctx = _open_stream(device_index)
        except Exception as exc:
            if not _is_output_hardware_error(exc):
                raise
            # Bluetooth sleep/reconnect may invalidate cached Core Audio / WASAPI handles (-9986 / -9992).
            # Re-initialize PortAudio once and retry the SAME configured device, never silently switch
            # to the system default (the user must be told when the chosen speaker is unreachable).
            logger.warning("PortAudio OutputStream failed (%s); re-initializing audio backend", exc)
            try:
                terminate = getattr(sd, "_terminate", None)
                initialize = getattr(sd, "_initialize", None)
                if callable(terminate) and callable(initialize):
                    terminate()
                    initialize()
            except Exception as reinit_exc:
                logger.warning("PortAudio re-init failed: %s", reinit_exc)
            try:
                stream_ctx = _open_stream(device_index)
            except Exception as retry_exc:
                raise AudioOutputUnavailableError(
                    _describe_hardware_error(retry_exc, device_label),
                    device=device_label,
                ) from retry_exc

        played_out_frames = 0
        fade_in_frames = int(out_sr * 0.06)
        write_errors = 0
        write_error_threshold = self._write_error_threshold()

        try:
            with stream_ctx as stream:
                if getattr(stream, "active", True) is False:
                    raise AudioOutputUnavailableError(
                        f"{_OUTPUT_UNAVAILABLE_PREFIX}{device_label} 输出流打开后未处于活跃状态",
                        device=device_label,
                    )
                for chunk in chunks:
                    if stop_event.is_set():
                        break
                    while pause_event.is_set() and not stop_event.is_set():
                        time.sleep(0.04)
                    if stop_event.is_set():
                        break
                    if chunk.size == 0:
                        continue

                    arr = np.asarray(chunk, dtype=np.float32)
                    if out_sr != sample_rate:
                        arr = _resample_linear(arr, sample_rate, out_sr)
                    if arr.ndim == 1 and out_ch == 2:
                        arr = np.column_stack([arr, arr])
                    elif arr.ndim == 2 and arr.shape[1] == 1 and out_ch == 2:
                        arr = np.repeat(arr, 2, axis=1)
                    elif arr.ndim == 2 and arr.shape[1] != out_ch:
                        arr = arr[:, :out_ch]

                    vol = float(volume_getter())
                    scaled = arr * vol

                    n_frames = scaled.shape[0]
                    if played_out_frames < fade_in_frames:
                        start = played_out_frames
                        end = min(played_out_frames + n_frames, fade_in_frames)
                        ramp_len = end - start
                        ramp = np.linspace(
                            start / fade_in_frames, end / fade_in_frames, ramp_len, dtype=np.float32
                        )
                        if scaled.ndim == 2:
                            scaled[:ramp_len] *= ramp[:, None]
                        else:
                            scaled[:ramp_len] *= ramp

                    np.clip(scaled, -1.0, 1.0, out=scaled)
                    while True:
                        try:
                            write_result = stream.write(scaled)
                            break
                        except Exception as exc:
                            if not _is_output_hardware_error(exc):
                                raise
                            write_errors += 1
                            logger.warning(
                                "Output write failed (%d/%d) on %s: %s",
                                write_errors,
                                write_error_threshold,
                                device_label,
                                exc,
                            )
                            if write_errors >= write_error_threshold:
                                raise AudioOutputUnavailableError(
                                    _describe_hardware_error(exc, device_label),
                                    device=device_label,
                                ) from exc
                            time.sleep(0.01)
                    write_errors = 0
                    if _write_result_is_zero_frames(write_result) and n_frames > 0:
                        raise AudioOutputUnavailableError(
                            f"{_OUTPUT_UNAVAILABLE_PREFIX}{device_label} 写入未消费任何音频帧（可能已断开）",
                            device=device_label,
                        )
                    if _write_result_underflowed(write_result):
                        logger.warning(
                            "Output write underflowed on %s (frames=%d); stream remains active",
                            device_label,
                            n_frames,
                        )
                    reported_frames = getattr(stream, "frames_written", None)
                    if (
                        isinstance(reported_frames, (int, float))
                        and reported_frames <= 0
                        and played_out_frames + n_frames > 0
                    ):
                        raise AudioOutputUnavailableError(
                            f"{_OUTPUT_UNAVAILABLE_PREFIX}{device_label} 未能输出任何音频帧（可能已断开）",
                            device=device_label,
                        )
                    if getattr(stream, "active", True) is False:
                        raise AudioOutputUnavailableError(
                            f"{_OUTPUT_UNAVAILABLE_PREFIX}{device_label} 输出流已中断（设备可能已断开）",
                            device=device_label,
                        )
                    played_out_frames += n_frames
                    if on_progress:
                        on_progress(played_out_frames / float(out_sr))
        except AudioOutputUnavailableError:
            raise
        except Exception as exc:
            if _is_output_hardware_error(exc):
                raise AudioOutputUnavailableError(
                    _describe_hardware_error(exc, device_label),
                    device=device_label,
                ) from exc
            raise

        return played_out_frames / float(out_sr)


class NullAudioSink:
    """Fast silent sink for unit tests and headless environments."""

    def __init__(self, simulate_realtime: bool = False) -> None:
        self.simulate_realtime = simulate_realtime
        self.total_chunks_written = 0
        self.active_streams = 0
        self.max_concurrent_streams = 0
        self._guard = threading.Lock()

    def play_pcm_chunks(
        self,
        chunks: Any,
        *,
        sample_rate: int,
        channels: int,
        device_index: int | None,
        volume_getter: Callable[[], float],
        stop_event: threading.Event,
        pause_event: threading.Event,
        on_progress: Callable[[float], None] | None = None,
    ) -> float:
        with self._guard:
            self.active_streams += 1
            self.max_concurrent_streams = max(self.max_concurrent_streams, self.active_streams)
        played_frames = 0
        try:
            for chunk in chunks:
                if stop_event.is_set():
                    break
                while pause_event.is_set() and not stop_event.is_set():
                    time.sleep(0.02)
                if stop_event.is_set():
                    break
                arr = np.asarray(chunk, dtype=np.float32)
                if arr.size == 0:
                    continue
                self.total_chunks_written += 1
                n_frames = arr.shape[0]
                if self.simulate_realtime:
                    time.sleep(min(0.05, n_frames / float(sample_rate)))
                played_frames += n_frames
                if on_progress:
                    on_progress(played_frames / float(sample_rate))
            return played_frames / float(sample_rate)
        finally:
            with self._guard:
                self.active_streams -= 1


@dataclass
class PlaybackSnapshot:
    status: str = "idle"  # "idle" | "playing" | "paused" | "speaking"
    mode: str = "audio"  # "audio" | "tts_recite"
    current_track: dict[str, Any] | None = None
    queue: list[dict[str, Any]] = field(default_factory=list)
    queue_index: int = -1
    # Default OFF: never loop or list-loop unless explicitly commanded!
    repeat_mode: str = "off"  # "off" | "repeat_one" | "list_loop"
    position_sec: float = 0.0
    duration_sec: float = 0.0
    volume: float = 0.50
    max_volume_cap: float = 0.70
    output_device: str = "System Default"
    output_status: str = "ok"  # "ok" | "unavailable" | "error"
    output_error: str = ""
    output_available: bool = True
    output_probed: bool = False
    duck: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "mode": self.mode,
            "current_track": self.current_track,
            "queue_length": len(self.queue),
            "queue_index": self.queue_index,
            "repeat_mode": self.repeat_mode,
            "position_sec": round(self.position_sec, 1),
            "duration_sec": round(self.duration_sec, 1),
            "volume": round(self.volume, 2),
            "max_volume_cap": round(self.max_volume_cap, 2),
            "output_device": self.output_device,
            "output_status": self.output_status,
            "output_error": self.output_error,
            "output_available": self.output_available,
            "output_probed": self.output_probed,
            "duck": round(self.duck, 2),
        }


ListenCompleteCallback = Callable[[dict[str, Any], str, float], Awaitable[None]]
EventBroadcastCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
ReciteTrackCallback = Callable[[dict[str, Any]], Awaitable[float]]


class AudioPlayer:
    """Single-channel audio player guaranteeing zero overlap and clean immediate interruption."""

    def __init__(
        self,
        config: AppConfig,
        *,
        sink: AudioSink | None = None,
        on_listen_finished: ListenCompleteCallback | None = None,
        on_event: EventBroadcastCallback | None = None,
        on_recite_track: ReciteTrackCallback | None = None,
        on_interrupt: Callable[[], None] | None = None,
        sounddevice_module: Any | None = None,
        auto_probe: bool | None = None,
    ) -> None:
        self.config = config
        self._sd_module = sounddevice_module
        self.sink = sink or SoundDeviceSink(config, sounddevice_module=sounddevice_module)
        if (
            isinstance(self.sink, SoundDeviceSink)
            and sounddevice_module is not None
            and self.sink._sd_module is None
        ):
            self.sink._sd_module = sounddevice_module
        self.on_listen_finished = on_listen_finished
        self.on_event = on_event
        self.on_recite_track = on_recite_track
        self.on_interrupt = on_interrupt
        self.on_ensure_lyrics: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None
        self.on_playback_idle: Callable[[], Awaitable[None]] | None = None

        self._max_volume_cap = config.audio.max_volume_cap
        self._volume = min(config.audio.default_volume, self._max_volume_cap)
        self._duck = 1.0
        self._configured_output_name = config.audio.output_device_name
        self._output_resolution = resolve_output_device(
            self._configured_output_name, sd_module=self._sd_module
        )
        self._output_device_index = self._output_resolution.index
        self._output_device_name = self._output_resolution.name
        self._output_failure_latched = False
        self._last_emitted_output_error = ""
        self._event_tasks: set[asyncio.Task[Any]] = set()

        self.snapshot = PlaybackSnapshot(
            volume=self._volume,
            max_volume_cap=self._max_volume_cap,
            output_device=self._output_device_name,
            duck=self._duck,
        )
        self._apply_resolution_snapshot(self._output_resolution)
        self.playback_reference = PlaybackReference()

        # Strict single-channel hardware arbitration: only ONE stream may touch the speaker at a time
        self._sink_lock = threading.Lock()
        self._active_stop = threading.Event()
        self._media_stop = threading.Event()
        self._media_pause = threading.Event()
        self._media_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._suspending = False
        self._suspended: dict[str, Any] | None = None
        self._pending_resume_position = 0.0

        if auto_probe is None:
            auto_probe = isinstance(self.sink, SoundDeviceSink) or self._sd_module is not None
        if auto_probe:
            self.probe_output_device()

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def max_volume_cap(self) -> float:
        return self._max_volume_cap

    @property
    def duck(self) -> float:
        return self._duck

    @property
    def effective_gain(self) -> float:
        return self._volume * self._duck

    def set_duck(self, level: float) -> float:
        """Set a temporary gain multiplier independent of the user's volume setting."""
        self._duck = max(0.0, min(1.0, float(level)))
        self.snapshot.duck = self._duck
        return self._duck

    def get_suspended_media(self) -> dict[str, Any] | None:
        return dict(self._suspended) if self._suspended else None

    def restore_suspended_media(self, media: dict[str, Any] | None) -> None:
        if not media:
            self._suspended = None
            return
        if not (media.get("queue") or media.get("current_track")):
            self._suspended = None
            return
        self._suspended = dict(media)

    def _apply_resolution_snapshot(self, resolution: OutputDeviceResolution) -> None:
        self.snapshot.output_device = resolution.name
        if resolution.available:
            self.snapshot.output_status = "ok"
            self.snapshot.output_error = ""
            self.snapshot.output_available = True
        else:
            self.snapshot.output_status = "unavailable"
            self.snapshot.output_error = resolution.reason
            self.snapshot.output_available = False

    def _apply_output_unavailable(self, reason: str) -> None:
        self.snapshot.output_status = "unavailable"
        self.snapshot.output_error = reason
        self.snapshot.output_available = False

    def _mark_output_ok(self, resolution: OutputDeviceResolution) -> None:
        self._output_resolution = resolution
        self._output_device_index = resolution.index
        self._output_device_name = resolution.name
        self.snapshot.output_device = resolution.name
        self.snapshot.output_status = "ok"
        self.snapshot.output_error = ""
        self.snapshot.output_available = True
        self.snapshot.output_probed = True
        self._output_failure_latched = False
        self._last_emitted_output_error = ""

    def _dispatch_event(self, event: str, data: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        result = self.on_event(event, data)
        if not hasattr(result, "__await__"):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            try:
                asyncio.run(result)
            except Exception as exc:
                logger.debug("Event dispatch failed: %s", exc)
            return
        try:
            task = loop.create_task(result)
            self._event_tasks.add(task)
            task.add_done_callback(self._event_tasks.discard)
        except Exception as exc:
            logger.debug("Unable to schedule event: %s", exc)
            try:
                close = getattr(result, "close", None)
                if callable(close):
                    close()
            except Exception:
                pass

    def _emit_output_error_once(self, message: str, *, code: str = "audio_output_error") -> None:
        if not message:
            return
        self._output_failure_latched = True
        if message == self._last_emitted_output_error:
            return
        self._last_emitted_output_error = message
        logger.warning("[OUTPUT-WATCHDOG] %s", message)
        self._dispatch_event(
            "system_error",
            {
                "code": code,
                "message": message,
                "output_status": "unavailable",
                "output_device": self.snapshot.output_device,
            },
        )

    def _record_output_failure(self, message: str, *, code: str = "audio_output_error") -> None:
        self._apply_output_unavailable(message)
        self.snapshot.output_probed = True
        self._emit_output_error_once(message, code=code)

    def _ensure_output_ready(self) -> bool:
        """Refuse to pretend playback starts when the real output endpoint is known unreachable."""
        if self._output_failure_latched:
            # After a watchdog trip, allow recovery when the endpoint is reachable again (e.g. the
            # Bluetooth speaker reconnected). Re-probe quietly and keep error de-duplication so a
            # still-broken device never spams system_error.
            if isinstance(self.sink, SoundDeviceSink) or self._sd_module is not None:
                result = self.probe_output_device(reset_dedupe=False, emit_error=False)
                if result.get("ok"):
                    return True
                if self.snapshot.output_error:
                    self._apply_output_unavailable(self.snapshot.output_error)
                return False
            self._output_failure_latched = False
            return True
        if isinstance(self.sink, SoundDeviceSink):
            if not self.snapshot.output_available or self.snapshot.output_status != "ok":
                reason = (
                    self.snapshot.output_error
                    or f"{_OUTPUT_UNAVAILABLE_PREFIX}{self.snapshot.output_device} 当前未连接或已断开"
                )
                self._record_output_failure(reason)
                return False
            if not self.snapshot.output_probed:
                result = self.probe_output_device()
                if not result.get("ok"):
                    return False
        return True

    def get_output_status(self) -> dict[str, Any]:
        resolution = self._output_resolution
        return {
            "device": self.snapshot.output_device,
            "configured_name": self._configured_output_name,
            "device_index": resolution.index,
            "listed": bool(resolution.listed),
            "available": bool(self.snapshot.output_available),
            "status": self.snapshot.output_status,
            "error": self.snapshot.output_error,
            "probed": bool(self.snapshot.output_probed),
            "reason": resolution.reason,
        }

    def _reinitialize_portaudio(self) -> bool:
        """Reset PortAudio once to refresh stale handles/device lists after Bluetooth or hot-plug changes."""
        try:
            sd = self._sd_module if self._sd_module is not None else _load_sounddevice()
            terminate = getattr(sd, "_terminate", None)
            initialize = getattr(sd, "_initialize", None)
            if not (callable(terminate) and callable(initialize)):
                return False
            logger.warning("Re-initializing PortAudio backend to refresh output device handles")
            terminate()
            initialize()
            return True
        except Exception as exc:
            logger.warning("PortAudio re-init failed: %s", exc)
            return False

    def _probe_output_stream_once(self, resolution: OutputDeviceResolution) -> dict[str, Any]:
        """Open one output stream and render a short silence frame to prove reachability."""
        outcome: dict[str, Any] = {"ok": False, "reason": "", "frames_written": 0}
        if not resolution.available:
            outcome["reason"] = resolution.reason or (
                f"{_OUTPUT_UNAVAILABLE_PREFIX}{resolution.name} 当前未连接或已断开"
            )
            return outcome

        frames_written = 0
        stream: Any | None = None
        try:
            sd = self._sd_module if self._sd_module is not None else _load_sounddevice()
            sample_rate, channels = _query_output_format(sd, resolution.index)
            silence = np.zeros((max(1, int(sample_rate * 0.02)), channels), dtype=np.float32)
            kwargs: dict[str, Any] = {
                "samplerate": sample_rate,
                "channels": channels,
                "dtype": "float32",
            }
            if resolution.index is not None:
                kwargs["device"] = resolution.index
            stream = sd.OutputStream(**kwargs)
            if hasattr(stream, "__enter__") and hasattr(stream, "__exit__"):
                active_obj = stream.__enter__() or stream
            else:
                active_obj = stream
                start_fn = getattr(stream, "start", None)
                if callable(start_fn):
                    start_fn()
            if getattr(active_obj, "active", True) is False:
                raise _ZeroFramesProbeError("输出流打开后未处于活跃状态")
            for _ in range(2):
                write_ret = active_obj.write(silence)
                if _write_result_is_zero_frames(write_ret):
                    raise _ZeroFramesProbeError("写入未消费任何音频帧")
                if _write_result_underflowed(write_ret):
                    logger.warning(
                        "Output probe write underflowed on %s; stream remains active",
                        resolution.name,
                    )
                frames_written += int(silence.shape[0])
                reported = getattr(active_obj, "frames_written", None)
                if isinstance(reported, (int, float)) and reported <= 0:
                    raise _ZeroFramesProbeError("输出流未渲染任何音频帧")
                if getattr(active_obj, "active", True) is False:
                    raise _ZeroFramesProbeError("写入后输出流已中断")
            if frames_written <= 0:
                raise _ZeroFramesProbeError("未能输出任何音频帧")
        except Exception as exc:
            if isinstance(exc, _ZeroFramesProbeError):
                outcome["reason"] = (
                    f"{_OUTPUT_UNAVAILABLE_PREFIX}{resolution.name} 未能输出任何音频帧"
                    f"（{exc}，可能已断开或落到虚拟/独占端点）"
                )
            else:
                outcome["reason"] = _describe_hardware_error(exc, resolution.name)
            return outcome
        finally:
            if stream is not None:
                try:
                    if hasattr(stream, "__exit__"):
                        stream.__exit__(None, None, None)
                    else:
                        stop_fn = getattr(stream, "stop", None)
                        close_fn = getattr(stream, "close", None)
                        if callable(stop_fn):
                            stop_fn()
                        if callable(close_fn):
                            close_fn()
                except Exception:
                    pass

        outcome["ok"] = True
        outcome["frames_written"] = frames_written
        return outcome

    def probe_output_device(
        self,
        device_name: str | None = None,
        *,
        reset_dedupe: bool = True,
        emit_error: bool = True,
    ) -> dict[str, Any]:
        """Open the resolved output stream and render a very short silence frame to prove reachability.

        Bluetooth sleep/reconnect and WASAPI hot-plug can leave PortAudio with stale handles or a
        stale device list (-9986 / !obj). On failure, reset PortAudio once and retry the same
        configured endpoint; only fall back to reporting unavailable when the retry also fails.
        """
        started = time.monotonic()
        update_current = device_name is None
        target_name = self._configured_output_name if update_current else str(device_name).strip()
        resolution = resolve_output_device(target_name, sd_module=self._sd_module)
        outcome = self._probe_output_stream_once(resolution)
        if not outcome["ok"] and self._reinitialize_portaudio():
            resolution = resolve_output_device(target_name, sd_module=self._sd_module)
            outcome = self._probe_output_stream_once(resolution)

        result: dict[str, Any] = {
            "ok": False,
            "status": "unavailable",
            "device": resolution.name,
            "device_index": resolution.index,
            "reason": "",
            "error": "",
            "frames_written": int(outcome.get("frames_written") or 0),
            "duration_ms": 0,
        }

        if not outcome["ok"]:
            reason = outcome["reason"] or (
                f"{_OUTPUT_UNAVAILABLE_PREFIX}{resolution.name} 当前未连接或已断开"
            )
            result.update(
                reason=reason,
                error=reason,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            if update_current:
                self._output_resolution = resolution
                self._output_device_index = resolution.index
                self._output_device_name = resolution.name
                if emit_error:
                    self._record_output_failure(reason)
                else:
                    self._apply_output_unavailable(reason)
                    self._output_failure_latched = True
                    self.snapshot.output_probed = True
            return result

        if update_current:
            if reset_dedupe:
                self._mark_output_ok(resolution)
            else:
                self._output_resolution = resolution
                self._output_device_index = resolution.index
                self._output_device_name = resolution.name
                self.snapshot.output_device = resolution.name
                self.snapshot.output_status = "ok"
                self.snapshot.output_error = ""
                self.snapshot.output_available = True
                self.snapshot.output_probed = True
                self._output_failure_latched = False
                self._last_emitted_output_error = ""
        result.update(
            ok=True,
            status="ok",
            device=resolution.name,
            device_index=resolution.index,
            reason="",
            error="",
            frames_written=int(outcome.get("frames_written") or 0),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return result

    def set_output_device(self, preferred_name: str, *, probe: bool = True) -> str:
        """Resolve and (by default) self-check the newly selected output device."""
        self._configured_output_name = preferred_name or ""
        resolution = resolve_output_device(self._configured_output_name, sd_module=self._sd_module)
        self._output_resolution = resolution
        self._output_device_index = resolution.index
        self._output_device_name = resolution.name
        self.snapshot.output_device = resolution.name
        if not resolution.available:
            reason = resolution.reason or (
                f"{_OUTPUT_UNAVAILABLE_PREFIX}{resolution.name} 当前未连接或已断开"
            )
            if probe:
                self._record_output_failure(reason)
                self.snapshot.output_probed = True
            else:
                self._apply_resolution_snapshot(resolution)
            return resolution.name
        if probe:
            result = self.probe_output_device()
            return str(result.get("device") or resolution.name)
        self._mark_output_ok(resolution)
        return resolution.name

    @staticmethod
    def _build_output_test_tone(duration_ms: int, sample_rate: int = 22050) -> tuple[np.ndarray, int]:
        total = max(1, int(sample_rate * (duration_ms / 1000.0)))
        half = max(1, total // 2)
        t1 = np.linspace(0.0, half / float(sample_rate), half, endpoint=False, dtype=np.float32)
        t2 = np.linspace(
            0.0,
            (total - half) / float(sample_rate),
            max(0, total - half),
            endpoint=False,
            dtype=np.float32,
        )
        first = 0.22 * np.sin(2.0 * np.pi * 880.0 * t1)
        second = 0.22 * np.sin(2.0 * np.pi * 1320.0 * t2) if t2.size else np.zeros(0, dtype=np.float32)
        pcm = apply_cosine_fades(np.concatenate([first, second]).astype(np.float32), sample_rate)
        return pcm, sample_rate

    async def play_output_test(
        self,
        *,
        device_name: str | None = None,
        duration_ms: int = 400,
    ) -> dict[str, Any]:
        """Play a very short recognizable two-tone prompt and return the real success/failure result."""
        started = time.monotonic()
        tested_ms = max(100, min(2000, int(duration_ms)))
        update_current = device_name is None
        probe_result = self.probe_output_device(device_name)
        if not probe_result.get("ok"):
            reason = str(
                probe_result.get("reason")
                or probe_result.get("error")
                or f"{_OUTPUT_UNAVAILABLE_PREFIX}{probe_result.get('device') or '当前输出设备'} 当前未连接或已断开"
            )
            return {
                "ok": False,
                "status": "unavailable",
                "device": probe_result.get("device") or "",
                "device_index": probe_result.get("device_index"),
                "reason": reason,
                "error": reason,
                "message": reason,
                "duration_sec": 0.0,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }

        target_resolution = (
            self._output_resolution
            if update_current
            else resolve_output_device(str(device_name).strip(), sd_module=self._sd_module)
        )
        pcm, sample_rate = self._build_output_test_tone(tested_ms)
        chunk_size = max(512, int(sample_rate * 0.04))

        def _chunks() -> Any:
            for offset in range(0, len(pcm), chunk_size):
                yield pcm[offset : offset + chunk_size]

        stop_ev = threading.Event()
        played = 0.0
        error = ""
        try:
            if update_current:
                played = await asyncio.to_thread(
                    self._run_sink_exclusively,
                    _chunks(),
                    sample_rate=sample_rate,
                    channels=1,
                    stop_event=stop_ev,
                    pause_event=threading.Event(),
                    guard_output=False,
                )
            else:
                def _play_other() -> float:
                    with self._sink_lock:
                        return self.sink.play_pcm_chunks(
                            _chunks(),
                            sample_rate=sample_rate,
                            channels=1,
                            device_index=target_resolution.index,
                            volume_getter=lambda: self.effective_gain,
                            stop_event=stop_ev,
                            pause_event=threading.Event(),
                        )

                played = await asyncio.to_thread(_play_other)
        except Exception as exc:
            if isinstance(exc, AudioOutputUnavailableError) and str(exc).startswith(
                _OUTPUT_UNAVAILABLE_PREFIX
            ):
                error = str(exc)
            elif _is_output_hardware_error(exc):
                error = _describe_hardware_error(exc, target_resolution.name)
            else:
                error = f"{_OUTPUT_UNAVAILABLE_PREFIX}{target_resolution.name} 输出测试失败（{exc}）"

        if not error and played <= 0.0:
            if update_current and not self.snapshot.output_available and self.snapshot.output_error:
                error = self.snapshot.output_error
            else:
                error = (
                    f"{_OUTPUT_UNAVAILABLE_PREFIX}{target_resolution.name} 未能输出任何音频帧"
                    "（可能已断开或落到虚拟端点）"
                )
                if update_current:
                    self._record_output_failure(error)

        if error:
            if update_current:
                if self.snapshot.output_error != error:
                    self._record_output_failure(error)
            return {
                "ok": False,
                "status": "unavailable",
                "device": target_resolution.name,
                "device_index": target_resolution.index,
                "reason": error,
                "error": error,
                "message": error,
                "duration_sec": 0.0,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }

        return {
            "ok": True,
            "status": "ok",
            "device": target_resolution.name,
            "device_index": target_resolution.index,
            "reason": "",
            "error": "",
            "message": f"已在 {target_resolution.name} 播放输出测试提示音",
            "duration_sec": round(float(played), 3),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def set_max_volume_cap(self, cap: float) -> float:
        clamped_cap = max(0.10, min(1.0, float(cap)))
        self._max_volume_cap = clamped_cap
        if self._volume > clamped_cap:
            self._volume = clamped_cap
        self.snapshot.max_volume_cap = self._max_volume_cap
        self.snapshot.volume = self._volume
        return self._max_volume_cap

    def set_volume(self, value: float) -> float:
        """Set playback volume, strictly clamped to [0.05, max_volume_cap] for toddler ear safety."""
        clamped = max(0.05, min(self._max_volume_cap, float(value)))
        self._volume = clamped
        self.snapshot.volume = clamped
        return clamped

    def adjust_volume(self, delta: float) -> float:
        return self.set_volume(self._volume + delta)

    def set_repeat_mode(self, mode: str) -> str:
        if mode not in ("off", "repeat_one", "list_loop"):
            raise ValueError(f"Invalid repeat mode: {mode}")
        self.snapshot.repeat_mode = mode
        return mode

    async def _emit_state(self) -> None:
        if self.on_event:
            try:
                await self.on_event("playback_state", self.snapshot.to_dict())
            except Exception as exc:
                logger.debug("Event emit failed: %s", exc)

    def _run_sink_exclusively(
        self,
        chunks: Any,
        *,
        sample_rate: int,
        channels: int,
        stop_event: threading.Event,
        pause_event: threading.Event,
        on_progress: Callable[[float], None] | None = None,
        guard_output: bool = True,
    ) -> float:
        """Serialize every speaker write through _sink_lock so two streams NEVER play simultaneously."""
        activity = [time.monotonic()]
        failure_reason: list[str | None] = [None]

        def _tap() -> Any:
            for chunk in chunks:
                if stop_event.is_set():
                    break
                try:
                    arr = np.asarray(chunk, dtype=np.float32)
                    if arr.size > 0:
                        self.playback_reference.append(
                            arr, sample_rate, channels, gain=self.effective_gain
                        )
                        activity[0] = time.monotonic()
                except Exception:
                    pass
                yield chunk

        wrapped_progress = on_progress
        if on_progress is not None:
            def _progress(pos: float) -> None:
                activity[0] = time.monotonic()
                on_progress(pos)
            wrapped_progress = _progress

        watchdog_enabled = bool(getattr(self.config.audio, "output_watchdog_enabled", True))
        stall_timeout = float(getattr(self.config.audio, "output_watchdog_stall_timeout_sec", 4.0))
        stop_watch = threading.Event()
        watchdog_thread: threading.Thread | None = None

        def _watchdog() -> None:
            while not stop_watch.wait(0.05):
                if stop_event.is_set():
                    return
                if pause_event.is_set():
                    activity[0] = time.monotonic()
                    continue
                if time.monotonic() - activity[0] >= stall_timeout:
                    device = self._output_device_name or self.snapshot.output_device
                    failure_reason[0] = (
                        f"{_OUTPUT_UNAVAILABLE_PREFIX}{device} 超过 {stall_timeout:.1f} 秒没有音频输出"
                        "（可能已断开或输出流中断）"
                    )
                    stop_event.set()
                    return

        with self._sink_lock:
            if stop_event.is_set():
                return 0.0
            if guard_output and not self._ensure_output_ready():
                return 0.0
            activity[0] = time.monotonic()
            if watchdog_enabled and stall_timeout > 0:
                watchdog_thread = threading.Thread(
                    target=_watchdog, name="audio-output-watchdog", daemon=True
                )
                watchdog_thread.start()
            try:
                played = self.sink.play_pcm_chunks(
                    _tap(),
                    sample_rate=sample_rate,
                    channels=channels,
                    device_index=self._output_device_index,
                    volume_getter=lambda: self.effective_gain,
                    stop_event=stop_event,
                    pause_event=pause_event,
                    on_progress=wrapped_progress,
                )
            except Exception as exc:
                if isinstance(exc, AudioOutputUnavailableError) and str(exc).startswith(
                    _OUTPUT_UNAVAILABLE_PREFIX
                ):
                    reason = str(exc)
                elif _is_output_hardware_error(exc):
                    reason = _describe_hardware_error(
                        exc, self._output_device_name or self.snapshot.output_device
                    )
                else:
                    raise
                stop_event.set()
                self._record_output_failure(reason)
                return 0.0
            finally:
                stop_watch.set()
                if watchdog_thread is not None and watchdog_thread.is_alive():
                    watchdog_thread.join(timeout=0.2)

        if failure_reason[0]:
            stop_event.set()
            self._record_output_failure(failure_reason[0])
            return 0.0

        played_value = float(played)
        if played_value <= 0.0 and not stop_event.is_set():
            device = self._output_device_name or self.snapshot.output_device
            reason = (
                f"{_OUTPUT_UNAVAILABLE_PREFIX}{device} 未能输出任何音频帧"
                "（可能已断开或落到虚拟端点）"
            )
            stop_event.set()
            self._record_output_failure(reason)
            return 0.0
        if played_value > 0.0:
            self._last_emitted_output_error = ""
            if not self.snapshot.output_available or self.snapshot.output_status != "ok":
                self.snapshot.output_status = "ok"
                self.snapshot.output_error = ""
                self.snapshot.output_available = True
                self.snapshot.output_probed = True
            self._output_failure_latched = False
        return played_value


    async def _halt_current_playback(self) -> None:
        self._media_stop.set()
        self._active_stop.set()
        self._media_pause.clear()
        if self.on_interrupt is not None:
            try:
                self.on_interrupt()
            except Exception:
                pass
        task = self._media_task
        self._media_task = None
        if task and not task.done():
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except asyncio.TimeoutError:
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
            except asyncio.CancelledError:
                pass
        # Wait briefly for any active PortAudio write loop to exit _sink_lock cleanly
        await asyncio.to_thread(self._drain_sink_lock)

    async def stop_media(self) -> None:
        """Completely halt any running media queue or TTS poem recitation and wait until speaker is free."""
        await self._halt_current_playback()
        if self.snapshot.status in ("playing", "paused", "speaking", "suspended"):
            self.snapshot.status = "idle"
            self.snapshot.position_sec = 0.0
            await self._emit_state()

    def _drain_sink_lock(self) -> None:
        with self._sink_lock:
            pass

    async def interrupt(self, *, drop_suspended: bool = True) -> None:
        """Immediately stop EVERYTHING (songs, poems, TTS speech, chimes).

        `drop_suspended=False` keeps the saved media breakpoint so a barge-in or a new reply
        can still be followed by "继续播放刚才的音乐".
        """
        if drop_suspended:
            self._suspended = None
        self._pending_resume_position = 0.0
        self._active_stop.set()
        await self.stop_media()

    async def pause(self) -> None:
        if self.snapshot.status == "playing":
            self._media_pause.set()
            self.snapshot.status = "paused"
            await self._emit_state()

    async def resume(self) -> None:
        if self.snapshot.status == "paused":
            self._media_pause.clear()
            self.snapshot.status = "playing"
            await self._emit_state()

    async def suspend_media(self) -> dict[str, Any] | None:
        """Stop current media at a precise breakpoint, keeping it ready for explicit resume."""
        async with self._lock:
            snap = self.snapshot
            if snap.status not in ("playing", "paused") or not snap.current_track:
                return None
            self._suspending = True
            try:
                await self._halt_current_playback()
            finally:
                self._suspending = False
            media = {
                "queue": [dict(t) for t in snap.queue],
                "queue_index": int(snap.queue_index),
                "repeat_mode": snap.repeat_mode,
                "mode": snap.mode,
                "current_track": dict(snap.current_track) if snap.current_track else None,
                "position_sec": round(max(0.0, float(snap.position_sec)), 2),
                "duration_sec": round(max(0.0, float(snap.duration_sec)), 2),
            }
            self._suspended = dict(media)
            snap.status = "suspended"
            snap.position_sec = float(media["position_sec"])
            await self._emit_state()
            return media

    async def resume_suspended(self) -> dict[str, Any] | None:
        """Resume the last suspended media from its saved breakpoint (never from 0)."""
        async with self._lock:
            media = self._suspended
            if not media:
                return None
            queue = list(media.get("queue") or [])
            track = media.get("current_track")
            if not queue and track:
                queue = [dict(track)]
            if not queue:
                self._suspended = None
                return None
            self._suspended = None
            self._suspending = True
            try:
                await self._halt_current_playback()
            finally:
                self._suspending = False
            idx = max(0, min(int(media.get("queue_index") or 0), len(queue) - 1))
            position = max(0.0, float(media.get("position_sec") or 0.0))
            snap = self.snapshot
            snap.queue = [dict(t) for t in queue]
            snap.queue_index = idx
            snap.repeat_mode = str(media.get("repeat_mode") or snap.repeat_mode or "off")
            snap.mode = str(media.get("mode") or "audio")
            snap.current_track = snap.queue[idx]
            snap.position_sec = position
            snap.duration_sec = float(
                media.get("duration_sec") or snap.queue[idx].get("duration_sec") or 0.0
            )
            self._pending_resume_position = position
            self._media_stop.clear()
            self._media_pause.clear()
            self._active_stop.clear()
            snap.status = "playing"
            self._media_task = asyncio.create_task(
                self._run_queue_loop(prefer_mode=snap.mode)
            )
            await self._emit_state()
            return {
                "track": dict(snap.current_track),
                "position_sec": position,
                "queue_index": idx,
                "mode": snap.mode,
            }

    async def play_queue(
        self,
        tracks: list[dict[str, Any]],
        *,
        start_index: int = 0,
        prefer_mode: str = "auto",
        start_position_sec: float = 0.0,
    ) -> dict[str, Any] | None:
        """Start playing a track queue (replaces any previous audio completely)."""
        if not tracks:
            return None
        async with self._lock:
            self._suspended = None
            await self.interrupt()
            self.snapshot.queue = list(tracks)
            idx = max(0, min(start_index, len(tracks) - 1))
            self.snapshot.queue_index = idx
            self._pending_resume_position = max(0.0, float(start_position_sec))
            self._media_stop.clear()
            self._media_pause.clear()
            self._active_stop.clear()
            self._media_task = asyncio.create_task(self._run_queue_loop(prefer_mode=prefer_mode))
        return tracks[idx]

    async def play_single(
        self,
        track: dict[str, Any],
        *,
        prefer_mode: str = "auto",
    ) -> dict[str, Any]:
        res = await self.play_queue([track], start_index=0, prefer_mode=prefer_mode)
        assert res is not None
        return res

    async def next_track(self) -> dict[str, Any] | None:
        if not self.snapshot.queue:
            return None
        next_idx = (self.snapshot.queue_index + 1) % len(self.snapshot.queue)
        return await self.play_queue(self.snapshot.queue, start_index=next_idx, prefer_mode="auto")

    async def prev_track(self) -> dict[str, Any] | None:
        if not self.snapshot.queue:
            return None
        prev_idx = (self.snapshot.queue_index - 1) % len(self.snapshot.queue)
        return await self.play_queue(self.snapshot.queue, start_index=prev_idx, prefer_mode="auto")

    async def replay_current(self) -> dict[str, Any] | None:
        if not self.snapshot.queue or self.snapshot.queue_index < 0:
            return None
        return await self.play_queue(
            self.snapshot.queue,
            start_index=self.snapshot.queue_index,
            prefer_mode=self.snapshot.mode,
        )

    async def play_cue(self, kind: str, *, lead_in_ms: float = 260.0) -> None:
        """Play a short warm synthesized chime exclusively through the speaker (with BT wake lead-in)."""
        if not self._ensure_output_ready():
            return
        pcm, sr = generate_cue(kind)
        if pcm.size == 0:
            return
        if lead_in_ms > 0:
            lead = np.zeros(int(sr * lead_in_ms / 1000.0), dtype=np.float32)
            tail = np.zeros(int(sr * 0.12), dtype=np.float32)
            pcm = np.concatenate([lead, pcm, tail])
        cue_stop = threading.Event()
        chunk_size = max(1024, int(sr * 0.08))

        def _chunks() -> Any:
            for offset in range(0, len(pcm), chunk_size):
                yield pcm[offset : offset + chunk_size]

        await asyncio.to_thread(
            self._run_sink_exclusively,
            _chunks(),
            sample_rate=sr,
            channels=1,
            stop_event=cue_stop,
            pause_event=threading.Event(),
        )

    async def play_sfx_file(self, file_path: Path, *, stop_existing: bool = True) -> float:
        """Play a short local sound effect once exclusively (never loops, never alters playlist)."""
        if not file_path.exists():
            return 0.0
        if not self._ensure_output_ready():
            return 0.0
        if stop_existing:
            await self.interrupt()
        self._media_stop.clear()
        self._media_pause.clear()
        self._active_stop.clear()
        self.snapshot.status = "playing"
        await self._emit_state()
        try:
            return await self._play_audio_file(file_path)
        finally:
            if self.snapshot.status == "playing":
                self.snapshot.status = "idle"
                self.snapshot.position_sec = 0.0
                await self._emit_state()

    async def play_tts_pcm(
        self,
        pcm_float32: np.ndarray,
        sample_rate: int,
        *,
        stop_existing_media: bool = False,
        lead_in_ms: float = 380.0,
        tail_ms: float = 220.0,
        track_position: bool = False,
        position_base_sec: float = 0.0,
    ) -> float:
        """Play synthesized TTS speech exclusively with Bluetooth A2DP wake lead-in to prevent start clipping."""
        if pcm_float32.size == 0:
            return 0.0
        if not self._ensure_output_ready():
            return 0.0
        if stop_existing_media:
            await self.interrupt()

        # Prepend gentle silence so Bluetooth speakers (JBL Pulse 3) wake from standby before syllable 1!
        padded = pcm_float32
        if lead_in_ms > 0 or tail_ms > 0:
            lead = np.zeros(int(sample_rate * max(0.0, lead_in_ms) / 1000.0), dtype=np.float32)
            tail = np.zeros(int(sample_rate * max(0.0, tail_ms) / 1000.0), dtype=np.float32)
            padded = np.concatenate([lead, pcm_float32, tail])

        self._active_stop.clear()
        stop_ev = self._active_stop
        prev_status = self.snapshot.status
        if prev_status != "playing":
            self.snapshot.status = "speaking"
        await self._emit_state()

        chunk_size = max(1024, int(sample_rate * 0.08))

        def _iter_chunks() -> Any:
            for offset in range(0, len(padded), chunk_size):
                if stop_ev.is_set():
                    break
                yield padded[offset : offset + chunk_size]

        def _on_progress(pos: float) -> None:
            self.snapshot.position_sec = position_base_sec + pos

        try:
            return await asyncio.to_thread(
                self._run_sink_exclusively,
                _iter_chunks(),
                sample_rate=sample_rate,
                channels=1,
                stop_event=stop_ev,
                pause_event=threading.Event(),
                on_progress=_on_progress if track_position else None,
            )
        finally:
            if self.snapshot.status == "speaking":
                self.snapshot.status = (
                    "suspended" if prev_status == "suspended" and self._suspended else "idle"
                )
                await self._emit_state()

    async def play_tts_stream(
        self,
        chunks: Iterator[tuple[np.ndarray, int]],
        *,
        stop_existing_media: bool = False,
        lead_in_ms: float = 380.0,
        tail_ms: float = 220.0,
    ) -> float:
        """Play one continuous TTS generation while chunks arrive, keeping a single output stream."""
        if not self._ensure_output_ready():
            self._active_stop.set()
            return 0.0
        if stop_existing_media:
            await self.interrupt()

        started_at = time.monotonic()
        self._active_stop.clear()
        stop_ev = self._active_stop
        q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=8)
        producer_done = threading.Event()

        def _put(kind: str, payload: Any) -> None:
            while not stop_ev.is_set():
                try:
                    q.put((kind, payload), timeout=0.05)
                    return
                except queue.Full:
                    continue

        def _producer() -> None:
            try:
                for pcm, sr in chunks:
                    if stop_ev.is_set():
                        break
                    arr = np.asarray(pcm, dtype=np.float32)
                    if arr.size == 0:
                        continue
                    _put("chunk", (arr, int(sr)))
            except Exception as exc:
                logger.warning("TTS stream generation failed: %s", exc)
                _put("error", exc)
            finally:
                try:
                    close = getattr(chunks, "close", None)
                    if callable(close):
                        close()
                except Exception:
                    pass
                try:
                    q.put_nowait(("done", None))
                except queue.Full:
                    pass
                producer_done.set()

        loop = asyncio.get_running_loop()
        producer_future = loop.run_in_executor(None, _producer)

        kind, payload = await asyncio.to_thread(q.get)
        if kind != "chunk":
            await producer_future
            return 0.0

        first_pcm, sample_rate = payload
        first_pcm = np.asarray(first_pcm, dtype=np.float32)

        prev_status = self.snapshot.status
        self.snapshot.status = "speaking"
        await self._emit_state()
        logger.info(
            "[TTS-STREAM] first_chunk_ms=%d sr=%d",
            int((time.monotonic() - started_at) * 1000),
            sample_rate,
        )

        def _stream_chunks() -> Any:
            if lead_in_ms > 0:
                yield np.zeros(int(sample_rate * lead_in_ms / 1000.0), dtype=np.float32)
            yield first_pcm
            while not stop_ev.is_set():
                try:
                    item_kind, item_payload = q.get(timeout=0.1)
                except queue.Empty:
                    if producer_done.is_set():
                        try:
                            item_kind, item_payload = q.get_nowait()
                        except queue.Empty:
                            break
                    else:
                        continue
                if item_kind == "chunk":
                    arr, chunk_sr = item_payload
                    if chunk_sr != sample_rate:
                        arr = _resample_linear(arr, chunk_sr, sample_rate)
                    yield arr
                elif item_kind == "error":
                    break
                else:
                    break
            if not stop_ev.is_set() and tail_ms > 0:
                yield np.zeros(int(sample_rate * tail_ms / 1000.0), dtype=np.float32)

        try:
            played = await asyncio.to_thread(
                self._run_sink_exclusively,
                _stream_chunks(),
                sample_rate=sample_rate,
                channels=1,
                stop_event=stop_ev,
                pause_event=threading.Event(),
            )
            logger.info(
                "[TTS-STREAM] played_sec=%.2f elapsed_ms=%d",
                played,
                int((time.monotonic() - started_at) * 1000),
            )
            return played
        finally:
            if not producer_done.is_set():
                stop_ev.set()
            await producer_future
            if self.snapshot.status == "speaking":
                self.snapshot.status = (
                    "suspended" if prev_status == "suspended" and self._suspended else "idle"
                )
                await self._emit_state()

    async def play_filler_stream(
        self,
        chunks: Iterator[tuple[np.ndarray, int]],
        *,
        fade_event: threading.Event,
        stop_event: threading.Event,
        lead_in_ms: float = 220.0,
        fade_out_ms: float = 110.0,
    ) -> float:
        """Play a short intermediate filler phrase that fades out smoothly the instant fade_event is set."""
        if not self._ensure_output_ready():
            return 0.0
        q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=6)
        producer_done = threading.Event()

        def _put(kind: str, payload: Any) -> None:
            while not stop_event.is_set() and not fade_event.is_set():
                try:
                    q.put((kind, payload), timeout=0.04)
                    return
                except queue.Full:
                    continue

        def _producer() -> None:
            try:
                for pcm, sr in chunks:
                    if stop_event.is_set() or fade_event.is_set():
                        break
                    arr = np.asarray(pcm, dtype=np.float32)
                    if arr.size == 0:
                        continue
                    _put("chunk", (arr, int(sr)))
            except Exception as exc:
                logger.debug("Filler TTS stream failed: %s", exc)
                _put("error", exc)
            finally:
                try:
                    close = getattr(chunks, "close", None)
                    if callable(close):
                        close()
                except Exception:
                    pass
                try:
                    q.put_nowait(("done", None))
                except queue.Full:
                    pass
                producer_done.set()

        loop = asyncio.get_running_loop()
        producer_future = loop.run_in_executor(None, _producer)

        kind, payload = await asyncio.to_thread(q.get)
        if kind != "chunk" or fade_event.is_set() or stop_event.is_set():
            stop_event.set()
            await producer_future
            return 0.0

        first_pcm, sample_rate = payload
        first_pcm = np.asarray(first_pcm, dtype=np.float32)
        sub_len = max(256, int(sample_rate * 0.04))
        fade_total = max(sub_len, int(sample_rate * fade_out_ms / 1000.0))

        def _filler_chunks() -> Any:
            fading = False
            fade_pos = 0

            def _emit_slice(arr: np.ndarray) -> Any:
                nonlocal fading, fade_pos
                for offset in range(0, len(arr), sub_len):
                    if stop_event.is_set():
                        return True
                    part = arr[offset : offset + sub_len]
                    if not fading and fade_event.is_set():
                        fading = True
                        fade_pos = 0
                    if fading:
                        rem = fade_total - fade_pos
                        if rem <= 0:
                            return True
                        take = min(len(part), rem)
                        seg = part[:take].copy()
                        ramp = np.linspace(
                            1.0 - (fade_pos / float(fade_total)),
                            1.0 - ((fade_pos + take) / float(fade_total)),
                            take,
                            dtype=np.float32,
                        )
                        seg *= ramp
                        fade_pos += take
                        yield seg
                        if fade_pos >= fade_total:
                            return True
                    else:
                        yield part
                return False

            if lead_in_ms > 0 and not fade_event.is_set() and not stop_event.is_set():
                yield np.zeros(int(sample_rate * lead_in_ms / 1000.0), dtype=np.float32)

            done = yield from _emit_slice(first_pcm)
            if done:
                return

            while not stop_event.is_set():
                try:
                    item_kind, item_payload = q.get(timeout=0.06)
                except queue.Empty:
                    if producer_done.is_set():
                        try:
                            item_kind, item_payload = q.get_nowait()
                        except queue.Empty:
                            break
                    elif fade_event.is_set():
                        break
                    else:
                        continue
                if item_kind == "chunk":
                    arr, chunk_sr = item_payload
                    if chunk_sr != sample_rate:
                        arr = _resample_linear(arr, chunk_sr, sample_rate)
                    done = yield from _emit_slice(arr)
                    if done:
                        break
                else:
                    break

        try:
            return await asyncio.to_thread(
                self._run_sink_exclusively,
                _filler_chunks(),
                sample_rate=sample_rate,
                channels=1,
                stop_event=stop_event,
                pause_event=threading.Event(),
            )
        finally:
            if not producer_done.is_set():
                stop_event.set()
            await producer_future

    async def play_filler_pcm(
        self,
        pcm_float32: np.ndarray,
        sample_rate: int,
        *,
        fade_event: threading.Event,
        stop_event: threading.Event,
        lead_in_ms: float = 220.0,
        fade_out_ms: float = 110.0,
    ) -> float:
        """Play a pre-synthesized filler PCM buffer with immediate smooth fade-out on fade_event."""
        if pcm_float32.size == 0 or fade_event.is_set() or stop_event.is_set():
            return 0.0
        if not self._ensure_output_ready():
            return 0.0
        sub_len = max(256, int(sample_rate * 0.04))
        fade_total = max(sub_len, int(sample_rate * fade_out_ms / 1000.0))

        def _chunks() -> Any:
            if lead_in_ms > 0 and not fade_event.is_set() and not stop_event.is_set():
                yield np.zeros(int(sample_rate * lead_in_ms / 1000.0), dtype=np.float32)
            fading = False
            fade_pos = 0
            for offset in range(0, len(pcm_float32), sub_len):
                if stop_event.is_set():
                    break
                part = pcm_float32[offset : offset + sub_len]
                if not fading and fade_event.is_set():
                    fading = True
                    fade_pos = 0
                if fading:
                    rem = fade_total - fade_pos
                    if rem <= 0:
                        break
                    take = min(len(part), rem)
                    seg = part[:take].copy()
                    ramp = np.linspace(
                        1.0 - (fade_pos / float(fade_total)),
                        1.0 - ((fade_pos + take) / float(fade_total)),
                        take,
                        dtype=np.float32,
                    )
                    seg *= ramp
                    fade_pos += take
                    yield seg
                    if fade_pos >= fade_total:
                        break
                else:
                    yield part

        return await asyncio.to_thread(
            self._run_sink_exclusively,
            _chunks(),
            sample_rate=sample_rate,
            channels=1,
            stop_event=stop_event,
            pause_event=threading.Event(),
        )

    async def _run_queue_loop(self, *, prefer_mode: str = "auto") -> None:
        first_item = True
        try:
            while not self._media_stop.is_set() and self.snapshot.queue:
                idx = self.snapshot.queue_index
                if idx < 0 or idx >= len(self.snapshot.queue):
                    break
                track = self.snapshot.queue[idx]
                mode = self._resolve_mode(track, prefer_mode if first_item else "auto")
                item_resume = self._pending_resume_position if first_item else 0.0
                if first_item:
                    self._pending_resume_position = 0.0
                first_item = False

                if not self._ensure_output_ready():
                    break
                self.snapshot.current_track = track
                self.snapshot.mode = mode
                self.snapshot.position_sec = item_resume
                self.snapshot.duration_sec = float(track.get("duration_sec") or 0.0)
                self.snapshot.status = "playing"
                await self._emit_state()

                listened_sec = 0.0
                resolved_audio = self.config.resolve_data_file(track.get("audio_path"))
                if mode == "audio" and resolved_audio is not None and resolved_audio.exists():
                    if (
                        self.on_ensure_lyrics is not None
                        and not (track.get("lyrics_text") or "").strip()
                        and track.get("category") in ("song", "music")
                    ):
                        asyncio.create_task(self._maybe_attach_lyrics_bg(dict(track)))
                    listened_sec = await self._play_audio_file(
                        resolved_audio, start_position_sec=item_resume
                    )
                elif self.on_recite_track and (track.get("lyrics_text") or track.get("title")):
                    mode = "tts_recite"
                    self.snapshot.mode = mode
                    recite_track = track
                    if item_resume > 0.05:
                        recite_track = dict(track)
                        recite_track["_resume_position_sec"] = item_resume
                    listened_sec = await self.on_recite_track(recite_track)
                else:
                    logger.warning("Track %s has neither audio file nor recite handler", track.get("title"))

                if self._output_failure_latched and not self._suspending:
                    break
                if self._media_stop.is_set() or self._suspending:
                    break

                if self.on_listen_finished and listened_sec > 0.2:
                    try:
                        await self.on_listen_finished(track, mode, listened_sec)
                    except Exception as exc:
                        logger.warning("on_listen_finished failed: %s", exc)

                if self._media_stop.is_set():
                    break

                # Respect explicit repeat_mode ONLY — default 'off' stops cleanly!
                if self.snapshot.repeat_mode == "repeat_one":
                    continue
                if self.snapshot.repeat_mode == "list_loop":
                    if idx + 1 < len(self.snapshot.queue):
                        self.snapshot.queue_index = idx + 1
                    else:
                        self.snapshot.queue_index = 0
                    continue
                # repeat_mode == "off": if multi-track playlist was started, advance once then stop; single track stops!
                if idx + 1 < len(self.snapshot.queue):
                    self.snapshot.queue_index = idx + 1
                else:
                    break
        except asyncio.CancelledError:
            self._media_stop.set()
            self._active_stop.set()
            raise
        except Exception as exc:
            logger.error("Playback queue loop failed: %s", exc, exc_info=True)
            err_text = str(exc)
            if "portaudio" in err_text.lower() or "outputstream" in err_text.lower():
                msg = "播放失败：音频输出设备异常，请检查音箱连接或重新选择输出设备。"
                code = "audio_output_error"
            else:
                msg = f"播放失败：{err_text[:120] or type(exc).__name__}"
                code = "playback_error"
            if self.on_event:
                try:
                    await self.on_event("system_error", {"code": code, "message": msg})
                except Exception:
                    pass
        finally:
            reset_due_to_output_failure = (
                self._output_failure_latched and self.snapshot.status == "idle"
            )
            if not self._suspending and (
                self.snapshot.status in ("playing", "paused") or reset_due_to_output_failure
            ):
                self.snapshot.status = "idle"
                self.snapshot.position_sec = 0.0
                await self._emit_state()
                if self.on_playback_idle is not None:
                    try:
                        await self.on_playback_idle()
                    except Exception:
                        pass

    async def _maybe_attach_lyrics_bg(self, track: dict[str, Any]) -> None:
        if self.on_ensure_lyrics is None:
            return
        try:
            updated = await self.on_ensure_lyrics(track)
            if not updated or not (updated.get("lyrics_text") or "").strip():
                return
            updated_id = int(updated.get("id") or -2)
            # Sync updated track into queue items too so next/prev/replay never reload stale empty lyrics!
            for idx, item in enumerate(self.snapshot.queue):
                if isinstance(item, dict) and int(item.get("id") or -1) == updated_id:
                    self.snapshot.queue[idx] = dict(updated)
            cur = self.snapshot.current_track
            if cur and int(cur.get("id") or -1) == updated_id:
                self.snapshot.current_track = dict(updated)
                await self._emit_state()
        except Exception as exc:
            logger.debug("Background lyrics attach skipped: %s", exc)

    def _resolve_mode(self, track: dict[str, Any], prefer_mode: str) -> str:
        resolved = self.config.resolve_data_file(track.get("audio_path"))
        has_audio = resolved is not None and resolved.exists()
        if prefer_mode in ("tts", "tts_recite"):
            return "tts_recite"
        if prefer_mode == "audio" and has_audio:
            return "audio"
        return "audio" if has_audio else "tts_recite"

    async def _play_audio_file(
        self,
        file_path: Path,
        *,
        start_position_sec: float = 0.0,
    ) -> float:
        ffmpeg = get_ffmpeg_exe()
        sample_rate = 44100
        channels = 2
        loop = asyncio.get_running_loop()
        last_emit = [0.0]
        base_pos = max(0.0, float(start_position_sec))

        def _on_progress(pos: float) -> None:
            self.snapshot.position_sec = base_pos + pos
            now = time.monotonic()
            if now - last_emit[0] >= 1.0:
                last_emit[0] = now
                asyncio.run_coroutine_threadsafe(self._emit_state(), loop)

        def _decode_and_play() -> float:
            if file_path.suffix.lower() == ".wav" and not ffmpeg:
                import wave

                with wave.open(str(file_path), "rb") as wf:
                    sr = wf.getframerate()
                    ch = wf.getnchannels()
                    sw = wf.getsampwidth()
                    total_frames = wf.getnframes()
                    start_frame = min(total_frames, max(0, int(round(base_pos * sr))))
                    if start_frame > 0:
                        wf.setpos(start_frame)

                    def _wav_chunks() -> Any:
                        while not self._media_stop.is_set():
                            raw = wf.readframes(4096)
                            if not raw:
                                break
                            if sw == 2:
                                data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                            else:
                                data = np.frombuffer(raw, dtype=np.float32)
                            if ch > 1:
                                data = data.reshape(-1, ch)
                            yield data

                    played = self._run_sink_exclusively(
                        _wav_chunks(),
                        sample_rate=sr,
                        channels=ch,
                        stop_event=self._media_stop,
                        pause_event=self._media_pause,
                        on_progress=_on_progress,
                    )
                    return base_pos + played

            if not ffmpeg:
                raise RuntimeError("ffmpeg is required to decode non-WAV audio files")

            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
            ]
            if base_pos > 0.02:
                cmd.extend(["-ss", f"{base_pos:.3f}"])
            cmd.extend(
                [
                    "-i",
                    str(file_path),
                    "-f",
                    "f32le",
                    "-acodec",
                    "pcm_f32le",
                    "-ac",
                    str(channels),
                    "-ar",
                    str(sample_rate),
                    "pipe:1",
                ]
            )
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            frame_bytes = 4 * channels
            chunk_bytes = frame_bytes * 4096

            def _ffmpeg_chunks() -> Any:
                assert proc.stdout is not None
                try:
                    while not self._media_stop.is_set():
                        raw = proc.stdout.read(chunk_bytes)
                        if not raw:
                            break
                        valid = len(raw) - (len(raw) % frame_bytes)
                        if valid <= 0:
                            continue
                        arr = np.frombuffer(raw[:valid], dtype=np.float32).reshape(-1, channels)
                        yield arr
                finally:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass

            played = self._run_sink_exclusively(
                _ffmpeg_chunks(),
                sample_rate=sample_rate,
                channels=channels,
                stop_event=self._media_stop,
                pause_event=self._media_pause,
                on_progress=_on_progress,
            )
            return base_pos + played

        return await asyncio.to_thread(_decode_and_play)
