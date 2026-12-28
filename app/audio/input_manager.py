"""Unified audio input pipeline supporting Web PTT, Web always-on stream, and PC 2.4G USB mic."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import numpy as np

from app.ai.wake_vad import VadEngine, WakeWordEngine
from app.audio.player import list_audio_devices
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig

logger = logging.getLogger(__name__)


def pcm16_bytes_to_float32(raw_bytes: bytes) -> np.ndarray:
    """Convert little-endian signed 16-bit PCM bytes into float32 [-1.0, 1.0]."""
    valid = len(raw_bytes) - (len(raw_bytes) % 2)
    if valid <= 0:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(raw_bytes[:valid], dtype=np.int16).astype(np.float32) / 32768.0


class AudioInputManager:
    """Routes incoming PCM streams from WebSocket clients or optional local 2.4G USB microphone."""

    def __init__(
        self,
        config: AppConfig,
        state_machine: InteractionStateMachine,
        kws: WakeWordEngine,
        vad: VadEngine,
    ) -> None:
        self.config = config
        self.sm = state_machine
        self.kws = kws
        self.vad = vad

        self._ptt_buffers: dict[str, list[np.ndarray]] = {}
        self._stream_woken: dict[str, bool] = {}
        self._stream_woken_at: dict[str, float] = {}
        self._stream_chunk_count: dict[str, int] = {}
        self._local_stream: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.local_mic_active: bool = False
        self.local_mic_name: str = ""

    # ------------------------------------------------------------------
    # WebSocket Push-to-Talk (Direct to ASR, bypasses Wake Word)
    # ------------------------------------------------------------------

    async def start_ptt(self, client_id: str) -> None:
        self._ptt_buffers[client_id] = []
        # Strictly stop any currently playing media or TTS speech so audio NEVER overlaps
        await self.sm.player.interrupt()
        await self.sm._set_state("LISTENING", "按住说话中...")

    def feed_ptt_chunk(self, client_id: str, pcm_bytes: bytes) -> None:
        buf = self._ptt_buffers.get(client_id)
        if buf is None:
            return
        arr = pcm16_bytes_to_float32(pcm_bytes)
        if arr.size > 0:
            buf.append(arr)

    async def stop_ptt(self, client_id: str) -> dict[str, Any]:
        chunks = self._ptt_buffers.pop(client_id, [])
        if not chunks:
            await self.sm._set_state("IDLE")
            return {"status": "empty"}
        pcm = np.concatenate(chunks)
        if self.sm.state == "RECORDING_CLIP":
            self.sm.append_recording_pcm(pcm, self.config.audio.sample_rate)
            return {"status": "appended_to_recording"}
        return await self.sm.handle_audio_utterance(
            pcm, sample_rate=self.config.audio.sample_rate, source="web_ptt"
        )

    # ------------------------------------------------------------------
    # Always-On Streaming Input (Web Foreground Mic OR PC 2.4G USB Mic)
    # ------------------------------------------------------------------

    def start_continuous_client(self, client_id: str) -> None:
        self._stream_woken[client_id] = False
        self._stream_woken_at.pop(client_id, None)
        self._stream_chunk_count[client_id] = 0
        self.kws.reset()
        self.vad.reset()
        logger.info("[STREAM] Continuous wake listening started for %s (kws_ready=%s)", client_id, self.kws.is_ready)

    def stop_continuous_client(self, client_id: str) -> None:
        self._stream_woken.pop(client_id, None)
        self._stream_woken_at.pop(client_id, None)
        self._stream_chunk_count.pop(client_id, None)

    async def feed_continuous_chunk(self, client_id: str, pcm_float32: np.ndarray) -> None:
        if pcm_float32.size == 0:
            return

        # 1. Recording mode captures raw audio directly regardless of KWS
        if self.sm.state == "RECORDING_CLIP":
            should_stop = self.sm.append_recording_pcm(pcm_float32, self.config.audio.sample_rate)
            if should_stop:
                await self.sm.stop_recording_mode(announce=True)
            return

        # 2. Echo suppression lock: ignore audio while BaiMao TTS/chime is speaking + cooldown
        if self.sm.is_listening_suppressed:
            return

        cnt = self._stream_chunk_count.get(client_id, 0) + 1
        self._stream_chunk_count[client_id] = cnt
        if cnt == 1 or cnt % 120 == 0:
            rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
            logger.info("[STREAM][%s] chunks=%d rms=%.4f woken=%s", client_id, cnt, rms, self._stream_woken.get(client_id, False))

        woken = self._stream_woken.get(client_id, False)
        if not woken:
            if self.kws.is_ready:
                hit = self.kws.accept_waveform(pcm_float32, self.config.audio.sample_rate)
                if hit:
                    logger.info("[KWS][%s] WAKE DETECTED: %s", client_id, hit)
                    self._stream_woken[client_id] = True
                    self._stream_woken_at[client_id] = time.monotonic()
                    self.vad.reset()
                    await self.sm.player.interrupt()
                    # Hold echo suppression during wake chime + 350ms tail so chime never triggers VAD!
                    self.sm.is_speaking = True
                    try:
                        await self.sm.player.play_cue("wake")
                    finally:
                        self.sm.is_speaking = False
                        self.sm._echo_unlock_at = time.monotonic() + 0.35
                    self.vad.reset()
                    await self.sm._emit("wake_detected", {"keyword": hit, "source": client_id})
                    await self.sm._set_state("LISTENING", f"已唤醒：{hit}")
                return
            return

        # 3. Once woken, enforce a 10s listening timeout so it never stalls in LISTENING
        woken_at = self._stream_woken_at.get(client_id, 0.0)
        if woken_at > 0 and (time.monotonic() - woken_at) > 10.0:
            flushed = self.vad.flush()
            self._stream_woken[client_id] = False
            self._stream_woken_at.pop(client_id, None)
            if flushed:
                await self.sm.handle_audio_utterance(
                    flushed[0], sample_rate=self.config.audio.sample_rate, source=client_id
                )
            else:
                await self.sm._set_state("IDLE")
            return

        # 4. Segment user speech with Silero VAD
        segments = self.vad.feed(pcm_float32)
        if segments:
            self._stream_woken[client_id] = False
            self._stream_woken_at.pop(client_id, None)
            await self.sm.handle_audio_utterance(
                segments[0], sample_rate=self.config.audio.sample_rate, source=client_id
            )

    # ------------------------------------------------------------------
    # Optional PC Local 2.4G USB Microphone (Strictly skips Bluetooth HFP!)
    # ------------------------------------------------------------------

    def start_local_mic(self, loop: asyncio.AbstractEventLoop) -> bool:
        if not self.config.audio.enable_local_mic:
            return False
        self.stop_local_mic()
        self._loop = loop
        try:
            import sounddevice as sd

            inputs = list_audio_devices()["inputs"]
            needle = (self.config.audio.input_device_name or "").strip().lower()
            chosen_idx: int | None = None
            chosen_name = ""

            # Strictly refuse any Bluetooth Hands-Free / JBL Pulse 3 mic to protect A2DP output quality!
            safe_inputs = [
                d
                for d in inputs
                if not d["is_hfp_warning"] and "jbl" not in d["name"].lower()
            ]
            if needle:
                for d in safe_inputs:
                    if needle in d["name"].lower():
                        chosen_idx = int(d["index"])
                        chosen_name = d["name"]
                        break
            elif safe_inputs:
                default_safe = next((d for d in safe_inputs if d.get("is_default")), safe_inputs[0])
                chosen_idx = int(default_safe["index"])
                chosen_name = default_safe["name"]

            if chosen_idx is None:
                logger.warning("No safe non-JBL local microphone found; local mic stays disabled.")
                return False

            self.start_continuous_client("local_mic")

            def _cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
                if status:
                    logger.debug("Local mic status: %s", status)
                mono = indata[:, 0].copy().astype(np.float32)
                if self._loop and not self._loop.is_closed():
                    asyncio.run_coroutine_threadsafe(
                        self.feed_continuous_chunk("local_mic", mono), self._loop
                    )

            self._local_stream = sd.InputStream(
                samplerate=self.config.audio.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=512,
                device=chosen_idx,
                callback=_cb,
            )
            self._local_stream.start()
            self.local_mic_active = True
            self.local_mic_name = chosen_name
            logger.info("Local safe microphone active: %s", chosen_name)
            return True
        except Exception as exc:
            logger.warning("Unable to start local microphone: %s", exc)
            self.local_mic_active = False
            return False

    def stop_local_mic(self) -> None:
        if self._local_stream is not None:
            try:
                self._local_stream.stop()
                self._local_stream.close()
            except Exception:
                pass
            self._local_stream = None
        self.local_mic_active = False
        self.local_mic_name = ""
        self.stop_continuous_client("local_mic")
