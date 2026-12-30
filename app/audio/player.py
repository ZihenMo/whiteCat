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

from app.audio.chimes import generate_cue
from app.audio.echo_gate import PlaybackReference
from app.config import AppConfig
from app.media.library import get_ffmpeg_exe

logger = logging.getLogger(__name__)

# Keywords indicating degraded Bluetooth HFP/Hands-Free audio profiles that must be avoided
_AVOID_HFP_KEYWORDS = ("hands-free", "hands free", "hfp", "ag audio", "headset")


def list_audio_devices() -> dict[str, list[dict[str, Any]]]:
    """Enumerate available output and input devices via sounddevice."""
    outputs: list[dict[str, Any]] = []
    inputs: list[dict[str, Any]] = []
    try:
        import sounddevice as sd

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
            entry = {
                "index": idx,
                "name": name,
                "hostapi": hostapi,
                "sample_rate": int(dev.get("default_samplerate", 44100)),
                "is_hfp_warning": is_hfp,
            }
            if dev.get("max_output_channels", 0) > 0:
                outputs.append({**entry, "channels": int(dev["max_output_channels"]), "is_default": idx == default_out})
            if dev.get("max_input_channels", 0) > 0:
                inputs.append({**entry, "channels": int(dev["max_input_channels"]), "is_default": idx == default_in})
    except Exception as exc:
        logger.warning("Unable to enumerate audio devices: %s", exc)
    return {"outputs": outputs, "inputs": inputs}


def resolve_output_device(preferred_name: str) -> tuple[int | None, str]:
    """Find best matching output device index, avoiding HFP/Hands-Free Bluetooth sinks."""
    devices = list_audio_devices()["outputs"]
    if not devices:
        return None, "System Default"

    needle = (preferred_name or "").strip().lower()
    if needle:
        matches = [d for d in devices if needle in d["name"].lower()]
        non_hfp = [d for d in matches if not d["is_hfp_warning"]]
        candidates = non_hfp or matches
        if candidates:
            def _rank(d: dict[str, Any]) -> tuple[int, int]:
                api = d["hostapi"].lower()
                api_score = 3 if "wasapi" in api or "core audio" in api else (2 if "directsound" in api else 1)
                ch_score = 1 if d["channels"] >= 2 else 0
                return (api_score, ch_score)

            chosen = max(candidates, key=_rank)
            return int(chosen["index"]), str(chosen["name"])

    for d in devices:
        if d.get("is_default"):
            return int(d["index"]), str(d["name"])
    return int(devices[0]["index"]), str(devices[0]["name"])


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


class SoundDeviceSink:
    """Real PortAudio output sink with WASAPI resampling, fade-in, and smooth interrupt fade-out."""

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
        import sounddevice as sd

        out_sr = sample_rate
        out_ch = channels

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
        except sd.PortAudioError as exc:
            # Bluetooth sleep/reconnect invalidates cached Core Audio / WASAPI device IDs (-9986 / -9992).
            # Re-initialize PortAudio once and fall back to current default output so audio recovers automatically.
            logger.warning("PortAudio OutputStream failed (%s); re-initializing audio backend", exc)
            try:
                sd._terminate()
                sd._initialize()
            except Exception as reinit_exc:
                logger.warning("PortAudio re-init failed: %s", reinit_exc)
            stream_ctx = _open_stream(None)

        played_out_frames = 0
        fade_in_frames = int(out_sr * 0.06)

        with stream_ctx as stream:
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
                    ramp = np.linspace(start / fade_in_frames, end / fade_in_frames, ramp_len, dtype=np.float32)
                    if scaled.ndim == 2:
                        scaled[:ramp_len] *= ramp[:, None]
                    else:
                        scaled[:ramp_len] *= ramp

                np.clip(scaled, -1.0, 1.0, out=scaled)
                stream.write(scaled)
                played_out_frames += n_frames
                if on_progress:
                    on_progress(played_out_frames / float(out_sr))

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
    ) -> None:
        self.config = config
        self.sink = sink or SoundDeviceSink()
        self.on_listen_finished = on_listen_finished
        self.on_event = on_event
        self.on_recite_track = on_recite_track
        self.on_interrupt = on_interrupt
        self.on_ensure_lyrics: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None
        self.on_playback_idle: Callable[[], Awaitable[None]] | None = None

        self._max_volume_cap = config.audio.max_volume_cap
        self._volume = min(config.audio.default_volume, self._max_volume_cap)
        self._duck = 1.0
        self._output_device_index, self._output_device_name = resolve_output_device(
            config.audio.output_device_name
        )

        self.snapshot = PlaybackSnapshot(
            volume=self._volume,
            max_volume_cap=self._max_volume_cap,
            output_device=self._output_device_name,
            duck=self._duck,
        )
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

    def set_output_device(self, preferred_name: str) -> str:
        idx, resolved = resolve_output_device(preferred_name)
        self._output_device_index = idx
        self._output_device_name = resolved
        self.snapshot.output_device = resolved
        return resolved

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
    ) -> float:
        """Serialize every speaker write through _sink_lock so two streams NEVER play simultaneously."""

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
                except Exception:
                    pass
                yield chunk

        with self._sink_lock:
            if stop_event.is_set():
                return 0.0
            return self.sink.play_pcm_chunks(
                _tap(),
                sample_rate=sample_rate,
                channels=channels,
                device_index=self._output_device_index,
                volume_getter=lambda: self.effective_gain,
                stop_event=stop_event,
                pause_event=pause_event,
                on_progress=on_progress,
            )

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
            if not self._suspending and self.snapshot.status in ("playing", "paused"):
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
