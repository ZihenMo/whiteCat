"""Unified audio input pipeline supporting Web PTT, Web always-on stream, PC USB mic, and continuous chat."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections import deque
from typing import Any

import numpy as np

from app.ai.turn_detector import SemanticTurnDetector
from app.ai.voiceprint import SegmentSpeaker, identify_segment
from app.ai.wake_vad import (
    VadEngine,
    WakeWordEngine,
    pcm_has_speech_energy,
    transcript_matches_wake_word,
)
from app.audio.echo_gate import (
    REFERENCE_SAMPLE_RATE,
    AdaptiveEchoCanceller,
    suppress_playback_echo,
)
from app.audio.player import list_audio_devices
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig

logger = logging.getLogger(__name__)

_WAKE_WAIT_TIMEOUT_SEC = 10.0
_MERGE_MAX_SPAN_SEC = 12.0
_STREAM_INGEST_QUEUE_LIMIT = 64
_STREAM_RECENT_AUDIO_SEC = 2.0
_WAKE_OVERLAP_SEC = 0.04
_WAKE_OVERLAP_MAX_AGE_SEC = 3.0
_AEC_REFERENCE_TAIL_SEC = 0.15
_AEC_SILENCE_RMS = 0.004


def _pcm_rms(pcm: np.ndarray) -> float:
    if pcm is None or pcm.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(pcm, dtype=np.float64))))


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
        *,
        turn_detector: Any | None = None,
        voiceprint_engine: Any | None = None,
    ) -> None:
        self.config = config
        self.sm = state_machine
        self.kws = kws
        self.vad = vad
        self.turn_detector = turn_detector if turn_detector is not None else SemanticTurnDetector(config)
        self._voiceprint_engine = (
            voiceprint_engine
            if voiceprint_engine is not None
            else getattr(state_machine, "voiceprint", None)
        )
        self._semantic_failed: bool = False

        self._ptt_buffers: dict[str, list[np.ndarray]] = {}
        self._stream_woken: dict[str, bool] = {}
        self._stream_woken_at: dict[str, float] = {}
        self._stream_chunk_count: dict[str, int] = {}
        self._stream_peak_rms: dict[str, float] = {}
        self._stream_asr_busy: set[str] = set()
        self._stream_ingest_busy: set[str] = set()
        self._stream_ingest_tasks: dict[str, asyncio.Task[None]] = {}
        self._stream_ingest_queues: dict[str, deque[np.ndarray]] = {}
        self._stream_ingest_dropped: dict[str, int] = {}
        self._stream_ingest_queue_limit: int = _STREAM_INGEST_QUEUE_LIMIT
        self._stream_recent_audio: dict[str, deque[np.ndarray]] = {}
        self._stream_recent_audio_samples: dict[str, int] = {}
        self._wake_overlap: dict[str, np.ndarray] = {}
        self._wake_overlap_at: dict[str, float] = {}
        self._stream_turn_tasks: dict[str, set[asyncio.Task[None]]] = {}
        self._ptt_busy: set[str] = set()
        self._active_stream_client: str | None = None
        self._playback_ref = getattr(self.sm.player, "playback_reference", None)
        self._aec: AdaptiveEchoCanceller | None = None
        self._last_ref_seq: int = -1
        self._input_duck_applied: bool = False

        self._conversation_active: bool = False
        self._conversation_mode: str = "follow_up"
        self._conversation_client_id: str | None = None
        self._conversation_origin: str = ""
        self._conversation_deadline: float | None = None
        self._conversation_timer_task: asyncio.Task[None] | None = None
        self._conversation_generation: int = 0
        self._cue_lock = asyncio.Lock()
        self._cue_held_chunks: dict[str, list[np.ndarray]] = {}

        self._merge_segments: dict[str, list[np.ndarray]] = {}
        self._merge_started_at: dict[str, float] = {}
        self._merge_deadline: dict[str, float] = {}
        self._merge_via: dict[str, str] = {}
        self._merge_tasks: dict[str, asyncio.Task[None]] = {}
        self._merge_versions: dict[str, int] = {}
        self._merge_events: dict[str, asyncio.Event] = {}
        self._recent_stream_turn: dict[str, dict[str, Any]] = {}
        self._merge_speakers: dict[str, SegmentSpeaker] = {}
        self._speaker_caches: dict[str, dict[str, Any]] = {}
        self._stream_owners: dict[str, str] = {}
        self._cue_playing: bool = False

        self._local_stream: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.local_mic_active: bool = False
        self.local_mic_name: str = ""

    @property
    def conversation_active(self) -> bool:
        return self._conversation_active

    @property
    def follow_up_active(self) -> bool:
        return self._conversation_active

    @property
    def conversation_mode(self) -> str:
        return self._conversation_mode

    # ------------------------------------------------------------------
    # Playback duck / echo conditioning helpers
    # ------------------------------------------------------------------

    def _player_status(self) -> str:
        snap = getattr(self.sm.player, "snapshot", None)
        return str(getattr(snap, "status", "") or "")

    def _media_is_playing(self) -> bool:
        return self._player_status() == "playing"

    def _set_player_duck(self, level: float) -> bool:
        setter = getattr(self.sm.player, "set_duck", None)
        if not callable(setter):
            return False
        try:
            setter(level)
            return True
        except Exception:
            return False

    async def _duck_media_for_input(self) -> bool:
        """Lower currently playing audio while listening for a new user task."""
        status = self._player_status()
        if status == "playing":
            ratio = float(getattr(self.config.audio, "activation_duck_ratio", 0.28))
        elif status == "speaking":
            ratio = float(getattr(self.config.audio, "barge_in_duck_ratio", 0.35))
        else:
            return False
        if not self._set_player_duck(ratio):
            return False
        self._input_duck_applied = True
        await self.sm._emit("media_ducked", {"duck": ratio, "status": status})
        return True

    async def _restore_input_duck(self) -> None:
        if not self._input_duck_applied:
            return
        self._input_duck_applied = False
        if self._set_player_duck(1.0):
            await self.sm._emit("media_ducked", {"duck": 1.0, "status": self._player_status()})

    def _aec_enabled(self) -> bool:
        return bool(getattr(self.config.audio, "echo_cancellation_enabled", True))

    def _ensure_aec(self) -> AdaptiveEchoCanceller | None:
        if not self._aec_enabled():
            return None
        if self._aec is None:
            audio = self.config.audio
            sample_rate = int(getattr(audio, "sample_rate", REFERENCE_SAMPLE_RATE) or REFERENCE_SAMPLE_RATE)
            self._aec = AdaptiveEchoCanceller(
                sample_rate=sample_rate,
                filter_taps=int(getattr(audio, "aec_filter_taps", 512)),
                max_delay_sec=max(0.05, float(getattr(audio, "aec_max_delay_ms", 450)) / 1000.0),
                step_size=float(getattr(audio, "aec_step_size", 0.35)),
            )
        return self._aec

    def _reset_aec(self) -> None:
        aec = self._aec
        if aec is not None:
            aec.reset()

    def _reference_age(self, ref: Any) -> float | None:
        getter = getattr(ref, "last_append_age", None)
        if not callable(getter):
            return None
        try:
            age = getter()
        except Exception:
            return None
        return None if age is None else max(0.0, float(age))

    def _reference_is_live(self, ref: Any) -> bool:
        """True when the reference gained new playback audio since the previous chunk."""
        seq = getattr(ref, "append_seq", None)
        if not isinstance(seq, int):
            return True
        live = seq != self._last_ref_seq
        self._last_ref_seq = seq
        return live

    def _legacy_echo_decision(
        self,
        pcm: np.ndarray,
        ref_samples: np.ndarray,
        *,
        live: bool,
    ) -> np.ndarray | None:
        """Fallback delay+gain gate for chunks where the adaptive filter is not usable."""
        estimate = suppress_playback_echo(pcm, ref_samples)
        if estimate.gain == 0.0:
            # Weak correlation: only drop while playback is actively appending audio
            # (partial startup echo); stale references must not gate user speech.
            if live and estimate.echo_dominated:
                return None
            return pcm
        if estimate.echo_dominated:
            logger.debug(
                "[ECHO] drop ref_rms=%.4f mic_rms=%.4f res_rms=%.4f gain=%.3f lag=%d",
                estimate.ref_rms,
                estimate.mic_rms,
                estimate.residual_rms,
                estimate.gain,
                estimate.lag_samples,
            )
            return None
        if estimate.residual.size == pcm.size:
            return estimate.residual
        return pcm

    def _condition_echo(self, pcm: np.ndarray) -> np.ndarray | None:
        """Remove speaker echo using the playback reference; None means echo-only chunk."""
        ref = self._playback_ref or getattr(getattr(self.sm, "player", None), "playback_reference", None)
        if ref is None or pcm.size == 0:
            return pcm
        try:
            ref_rms = ref.recent_rms(0.6)
        except Exception:
            return pcm
        aec = self._ensure_aec()
        if ref_rms < 0.006:
            if aec is not None:
                aec.reset()
            return pcm
        live = self._reference_is_live(ref)
        max_delay_sec = (
            aec.max_delay_samples / float(aec.sample_rate)
            if aec is not None
            else float(getattr(self.config.audio, "aec_max_delay_ms", 450)) / 1000.0
        )
        age = self._reference_age(ref)
        if age is not None and age > max_delay_sec + _AEC_REFERENCE_TAIL_SEC:
            # No playback audio for longer than the in-flight delay plus reverb tail:
            # the remaining reference is stale and must not shape the mic signal.
            if aec is not None:
                aec.reset()
            return pcm
        if _pcm_rms(pcm) < _AEC_SILENCE_RMS:
            if aec is not None:
                aec.process(pcm, ref.recent_samples(1.0))
            return pcm
        try:
            if aec is not None:
                ref_samples = ref.recent_samples(1.0)
                estimate = aec.process(pcm, ref_samples)
                if not estimate.aec_active:
                    if estimate.low_confidence:
                        return pcm
                    return self._legacy_echo_decision(pcm, ref_samples, live=live)
                if estimate.echo_dominated:
                    logger.debug(
                        "[AEC] drop ref_rms=%.4f mic_rms=%.4f res_rms=%.4f lag=%d erle=%.1fdB",
                        estimate.ref_rms,
                        estimate.mic_rms,
                        estimate.residual_rms,
                        estimate.lag_samples,
                        estimate.erle_db,
                    )
                    return None
                erle_target = float(getattr(self.config.audio, "aec_erle_db", 10.0))
                if estimate.erle_db < erle_target:
                    logger.debug(
                        "[AEC] weak cancellation erle=%.1fdB target=%.1fdB lag=%d",
                        estimate.erle_db,
                        erle_target,
                        estimate.lag_samples,
                    )
                if estimate.residual.size == pcm.size:
                    return estimate.residual
                return pcm
            ref_samples = ref.recent_samples(0.7)
            return self._legacy_echo_decision(pcm, ref_samples, live=live)
        except Exception:
            return pcm

    # ------------------------------------------------------------------
    # WebSocket Push-to-Talk (Direct to ASR, bypasses Wake Word)
    # ------------------------------------------------------------------

    async def start_ptt(self, client_id: str) -> None:
        self._ptt_busy.discard(client_id)
        self._pause_conversation_timer()
        self.vad.reset()
        self.kws.reset()
        self._ptt_buffers[client_id] = []
        await self._duck_media_for_input()
        await self.sm._set_state("LISTENING", "按住说话中...")

    def feed_ptt_chunk(self, client_id: str, pcm_bytes: bytes) -> None:
        buf = self._ptt_buffers.get(client_id)
        if buf is None:
            return
        arr = pcm16_bytes_to_float32(pcm_bytes)
        if arr.size > 0:
            buf.append(arr)

    def mark_ptt_processing(self, client_id: str) -> None:
        """Block stream chunks while a PTT turn is still being transcribed or answered."""
        self._ptt_busy.add(client_id)

    def clear_ptt_processing(self, client_id: str) -> None:
        self._ptt_busy.discard(client_id)

    def _ptt_has_speech(self, pcm: np.ndarray) -> bool:
        checker = getattr(self.vad, "has_speech", None)
        if callable(checker):
            return bool(checker(pcm))
        return pcm_has_speech_energy(pcm, self.config.audio.sample_rate)

    async def stop_ptt(self, client_id: str) -> dict[str, Any]:
        chunks = self._ptt_buffers.pop(client_id, [])
        if not chunks:
            await self._restore_input_duck()
            if self._conversation_active and (
                self._conversation_enabled() or self._conversation_mode == "chat"
            ):
                await self._wait_echo_cooldown()
                await self._arm_conversation(client_id, via="ptt_resume", log_event="renewed")
            elif self._conversation_active:
                await self._end_conversation(reason="ptt_empty", set_idle=True)
            else:
                await self.sm._set_state("IDLE")
            return {"status": "empty"}
        pcm = np.concatenate(chunks)
        samplerate = self.config.audio.sample_rate
        if self.sm.state == "RECORDING_CLIP":
            self.sm.append_recording_pcm(pcm, samplerate)
            return {"status": "appended_to_recording"}
        if not self._ptt_has_speech(pcm):
            duration_sec = pcm.size / float(samplerate) if samplerate else 0.0
            rms = float(np.sqrt(np.mean(np.square(pcm)))) if pcm.size else 0.0
            peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
            logger.info(
                "[PTT][%s] ignored no-speech clip duration=%.2fs rms=%.4f peak=%.4f",
                client_id,
                duration_sec,
                rms,
                peak,
            )
            await self._restore_input_duck()
            if self.sm.state != "SPEAKING":
                await self.sm._set_state("IDLE")
            result = {"status": "ignored_silence"}
            await self._after_turn_result(client_id, result, via="ptt", from_stream=False)
            return result
        result = await self.sm.handle_audio_utterance(
            pcm, sample_rate=samplerate, source="web_ptt"
        )
        await self._after_turn_result(client_id, result, via="ptt", from_stream=False)
        return result

    # ------------------------------------------------------------------
    # Continuous Conversation Session (after wake or PTT)
    # ------------------------------------------------------------------

    def _conversation_enabled(self) -> bool:
        return bool(getattr(self.config.companion, "continuous_conversation_enabled", True))

    def _follow_up_window_sec(self) -> float:
        raw = getattr(self.config.companion, "follow_up_window_sec", 8)
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 8.0

    def _chat_mode_timeout_sec(self) -> float:
        raw = getattr(self.config.companion, "chat_mode_timeout_sec", 90)
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 90.0

    def _conversation_window_sec(self, mode: str | None = None) -> float:
        active_mode = mode or self._conversation_mode
        if active_mode == "chat":
            return max(0.0, self._chat_mode_timeout_sec())
        return max(0.0, self._follow_up_window_sec())

    def _set_sm_follow_up_active(self, active: bool) -> None:
        if hasattr(self.sm, "follow_up_active"):
            try:
                setattr(self.sm, "follow_up_active", active)
            except Exception:
                pass

    def _set_sm_chat_active(self, active: bool) -> None:
        try:
            setattr(self.sm, "chat_mode_active", active)
        except Exception:
            pass

    def _merge_gap_sec(self) -> float:
        return max(0.0, float(getattr(self.config.companion, "utterance_merge_gap_ms", 400)) / 1000.0)

    def _semantic_threshold(self) -> float:
        return float(getattr(self.config.companion, "utterance_semantic_threshold", 0.50))

    def _semantic_incomplete_wait_sec(self) -> float:
        return max(
            0.0,
            float(getattr(self.config.companion, "utterance_semantic_incomplete_wait_ms", 600)) / 1000.0,
        )

    def _semantic_ready(self) -> bool:
        if self._semantic_failed or self._merge_gap_sec() <= 0:
            return False
        if not bool(getattr(self.config.companion, "utterance_semantic_endpoint_enabled", True)):
            return False
        return bool(
            self.turn_detector is not None and getattr(self.turn_detector, "is_ready", False)
        )

    def _late_merge_sec(self) -> float:
        return max(0.0, float(getattr(self.config.companion, "utterance_late_merge_sec", 4.0)))

    def _pause_conversation_timer(self) -> None:
        self._conversation_generation += 1
        task = self._conversation_timer_task
        self._conversation_timer_task = None
        if task is not None:
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if task is not current:
                task.cancel()
        self._conversation_deadline = None

    async def _wait_echo_cooldown(self) -> None:
        """Wait for post-TTS echo cooldown before re-entering LISTENING and starting the timer."""
        unlock_at = float(getattr(self.sm, "_echo_unlock_at", 0.0) or 0.0)
        delay = unlock_at - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)

    def _listening_suppressed(self) -> bool:
        if bool(getattr(self.sm, "is_speaking", False)):
            return True
        try:
            prop = getattr(self.sm, "is_listening_suppressed", None)
            if isinstance(prop, bool) and prop:
                return True
        except Exception:
            pass
        unlock_at = float(getattr(self.sm, "_echo_unlock_at", 0.0) or 0.0)
        return time.monotonic() < unlock_at

    def _assistant_voice_busy(self) -> bool:
        if self._listening_suppressed():
            return True
        if self._player_status() in ("speaking", "playing"):
            return True
        return str(getattr(self.sm, "state", "")) in ("SPEAKING", "PLAYING_MEDIA")

    async def _play_listening_cue(self) -> None:
        await self._play_cue("listen")

    async def _play_closing_cue(self) -> None:
        await self._play_cue("close")

    async def _play_cue(self, kind: str) -> None:
        """Play a status chime while holding incoming audio chunks so the first sentence is not dropped."""
        player = getattr(self.sm, "player", None)
        play_cue = getattr(player, "play_cue", None)
        if not callable(play_cue):
            return
        async with self._cue_lock:
            self._cue_playing = True
            prev_speaking = bool(getattr(self.sm, "is_speaking", False))
            try:
                if hasattr(self.sm, "is_speaking"):
                    self.sm.is_speaking = True
                await play_cue(kind)
            except Exception as exc:
                logger.warning("%s cue playback failed: %s", kind, exc)
            finally:
                if hasattr(self.sm, "is_speaking"):
                    self.sm.is_speaking = prev_speaking
                try:
                    setattr(self.sm, "_echo_unlock_at", time.monotonic() + 0.15)
                except Exception:
                    pass
                self._cue_playing = False
            await self._flush_cue_held_chunks()

    def _hold_chunk_during_cue(self, client_id: str, pcm: np.ndarray) -> None:
        held = self._cue_held_chunks.setdefault(client_id, [])
        if len(held) >= _STREAM_INGEST_QUEUE_LIMIT:
            held.pop(0)
            logger.debug("[CUE][%s] held audio overflow: dropped oldest chunk", client_id)
        held.append(pcm)

    async def _flush_cue_held_chunks(self) -> None:
        while self._cue_held_chunks and not self._cue_playing:
            held = self._cue_held_chunks
            self._cue_held_chunks = {}
            for client_id, chunks in held.items():
                if self._active_stream_client != client_id:
                    # Client stopped or changed while the cue was playing; never resurrect it.
                    continue
                for chunk in chunks:
                    if self._cue_playing:
                        self._hold_chunk_during_cue(client_id, chunk)
                        continue
                    await self.feed_continuous_chunk(client_id, chunk)

    async def _arm_conversation(
        self,
        client_id: str,
        *,
        via: str,
        log_event: str = "start",
        play_cue: bool = False,
        mode: str | None = None,
    ) -> None:
        resolved_mode = mode or (
            self._conversation_mode if self._conversation_active else "follow_up"
        )
        if resolved_mode != "chat" and not self._conversation_enabled():
            await self._end_conversation(reason="disabled", set_idle=True)
            return
        if self._cue_playing:
            # Never open a new conversation window while a cue (e.g. the closing chime) is still playing.
            async with self._cue_lock:
                pass
        was_active = self._conversation_active
        self._conversation_active = True
        self._conversation_mode = resolved_mode
        self._set_sm_follow_up_active(True)
        self._set_sm_chat_active(resolved_mode == "chat")
        self._conversation_client_id = client_id
        self._conversation_origin = via
        self.vad.reset()
        self.kws.reset()
        self._stream_woken[client_id] = False
        self._stream_woken_at.pop(client_id, None)
        self._clear_wake_overlap(client_id)
        self._pause_conversation_timer()
        if not was_active:
            await self._duck_media_for_input()
        timeout = max(0.0, self._conversation_window_sec(resolved_mode))
        gen = self._conversation_generation
        logger.info(
            "[CONV] %s client=%s via=%s mode=%s window=%.1fs",
            "renewed" if was_active and log_event == "start" else log_event,
            client_id,
            via,
            resolved_mode,
            timeout,
        )
        await self.sm._emit(
            "conversation_state",
            {
                "active": True,
                "mode": resolved_mode,
                "via": via,
                "timeout_sec": timeout,
            },
        )
        await self.sm._set_state(
            "LISTENING", "陪聊中..." if resolved_mode == "chat" else "跟问中..."
        )
        if play_cue:
            if resolved_mode == "chat":
                await self._play_cue("chat_enter")
            else:
                await self._play_listening_cue()
            if (
                not self._conversation_active
                or self._conversation_client_id != client_id
                or gen != self._conversation_generation
            ):
                return
        if timeout > 0:
            if (
                not self._conversation_active
                or self._conversation_client_id != client_id
                or gen != self._conversation_generation
            ):
                return
            self._conversation_deadline = time.monotonic() + timeout
            self._conversation_timer_task = asyncio.create_task(
                self._conversation_timeout(gen), name="baimao-conversation-timeout"
            )

    async def _conversation_timeout(self, generation: int) -> None:
        try:
            while True:
                if generation != self._conversation_generation or not self._conversation_active:
                    return
                deadline = self._conversation_deadline
                if deadline is None:
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(remaining)
        except asyncio.CancelledError:
            return
        if generation != self._conversation_generation or not self._conversation_active:
            return
        self._conversation_timer_task = None
        self._conversation_deadline = None
        await self._end_conversation(reason="timeout", set_idle=True, play_close_cue=True)

    async def _end_conversation(
        self,
        *,
        reason: str,
        set_idle: bool,
        force_emit: bool = False,
        play_close_cue: bool = False,
    ) -> None:
        was_active = self._conversation_active
        mode = self._conversation_mode
        client = self._conversation_client_id
        if client:
            self._drop_pending_merge(client, reason=reason)
            self._reset_speaker_state(client, clear_cache=True)
        self._conversation_active = False
        self._conversation_mode = "follow_up"
        self._conversation_client_id = None
        self._conversation_origin = ""
        self._set_sm_follow_up_active(False)
        self._set_sm_chat_active(False)
        self._pause_conversation_timer()
        await self._restore_input_duck()
        if not was_active and not force_emit:
            return
        logger.info("[CONV] ended client=%s mode=%s reason=%s", client or "-", mode, reason)
        await self.sm._emit(
            "conversation_state", {"active": False, "reason": reason, "mode": mode}
        )
        self.vad.reset()
        self.kws.reset()
        if play_close_cue and was_active:
            if mode == "chat":
                await self._play_cue("chat_exit")
            else:
                await self._play_closing_cue()
        elif was_active and mode == "chat" and reason in ("dismissed", "chat_exit"):
            await self._play_cue("chat_exit")
        woken = bool(client and self._stream_woken.get(client, False))
        if set_idle and self.sm.state == "LISTENING" and not woken:
            if reason == "timeout":
                detail = "陪聊超时，等待唤醒" if mode == "chat" else "跟问窗口已结束，等待唤醒"
            else:
                detail = "对话已结束"
            await self.sm._set_state("IDLE", detail)

    async def refresh_conversation_policy(self) -> None:
        """Apply changed continuous-conversation settings to an active session."""
        if not self._conversation_active:
            return
        mode = self._conversation_mode
        if mode != "chat" and not self._conversation_enabled():
            await self._end_conversation(reason="disabled", set_idle=True)
            return
        timeout = max(0.0, self._conversation_window_sec(mode))
        self._pause_conversation_timer()
        if timeout > 0:
            gen = self._conversation_generation
            self._conversation_deadline = time.monotonic() + timeout
            self._conversation_timer_task = asyncio.create_task(
                self._conversation_timeout(gen), name="baimao-conversation-timeout"
            )
        client = self._conversation_client_id or "unknown"
        logger.info(
            "[CONV] updated client=%s via=%s window=%.1fs",
            client,
            self._conversation_origin or "renew",
            timeout,
        )
        await self.sm._emit(
            "conversation_state",
            {
                "active": True,
                "mode": mode,
                "via": self._conversation_origin or "renew",
                "timeout_sec": timeout,
            },
        )

    async def _after_turn_result(
        self,
        client_id: str,
        result: dict[str, Any],
        *,
        via: str,
        from_stream: bool,
    ) -> None:
        result = dict(result)
        if not any(
            key in result
            for key in ("dismissed", "chat_mode", "conversation_mode", "conversation_exit")
        ):
            for tool in result.get("tools") or []:
                if not isinstance(tool, dict) or tool.get("tool") != "conversation_control":
                    continue
                tool_res = tool.get("result")
                if not isinstance(tool_res, dict):
                    continue
                for key in (
                    "dismissed",
                    "conversation_exit",
                    "chat_mode",
                    "conversation_mode",
                    "conversation_continue",
                ):
                    if key in tool_res:
                        result[key] = tool_res[key]
                tool_action = str(tool_res.get("action") or "")
                if tool_action == "enter_chat":
                    result.setdefault("chat_mode", True)
                    result.setdefault("conversation_mode", "chat")
                    result.setdefault("conversation_continue", True)
                elif tool_action in ("exit_chat", "dismiss"):
                    result.setdefault("dismissed", True)
                    result.setdefault("conversation_continue", False)
                    if tool_action == "exit_chat":
                        result.setdefault("conversation_exit", True)
        status = str(result.get("status") or "")
        if status == "empty" or status.startswith("ignored"):
            await self._restore_input_duck()
            if self._conversation_active and (
                self._conversation_enabled() or self._conversation_mode == "chat"
            ):
                if from_stream and self._active_stream_client != client_id:
                    await self._end_conversation(reason="stream_stopped", set_idle=False)
                    return
                await self._wait_echo_cooldown()
                await self._arm_conversation(client_id, via=via, log_event="renewed")
            elif self._active_stream_client == client_id:
                await self._end_conversation(reason="idle", set_idle=False, force_emit=True)
                if self.sm.state == "LISTENING":
                    await self.sm._set_state("IDLE")
            return
        # The state machine / player now owns playback duck state for recognized tasks.
        self._input_duck_applied = False
        if result.get("dismissed"):
            reason = "chat_exit" if result.get("conversation_exit") else "dismissed"
            await self._end_conversation(reason=reason, set_idle=True, force_emit=True)
            return
        if from_stream and self._active_stream_client != client_id:
            await self._end_conversation(reason="stream_stopped", set_idle=False)
            return
        should_continue = bool(result.get("conversation_continue"))
        entering_chat = bool(result.get("chat_mode")) or result.get("conversation_mode") == "chat"
        target_mode = (
            "chat"
            if entering_chat or (self._conversation_active and self._conversation_mode == "chat")
            else "follow_up"
        )
        if should_continue and (self._conversation_enabled() or target_mode == "chat"):
            already_chat = self._conversation_active and self._conversation_mode == "chat"
            play_cue = not (target_mode == "chat" and already_chat)
            await self._wait_echo_cooldown()
            await self._arm_conversation(
                client_id,
                via=via,
                log_event="start",
                play_cue=play_cue,
                mode=target_mode,
            )
            return
        reason = "media" if not should_continue else "disabled"
        await self._end_conversation(reason=reason, set_idle=False, force_emit=True)

    # ------------------------------------------------------------------
    # Always-On Streaming Input (Web Foreground Mic OR PC 2.4G USB Mic)
    # ------------------------------------------------------------------

    def start_continuous_client(self, client_id: str) -> None:
        previous = self._active_stream_client
        if previous and previous != client_id:
            self._drop_pending_merge(previous, reason="client_changed")
            self._reset_speaker_state(previous, clear_cache=True)
        self._drop_pending_merge(client_id, reason="stream_started")
        self._reset_speaker_state(client_id, clear_cache=True)
        self._recent_stream_turn.pop(client_id, None)
        self._active_stream_client = client_id
        self._stream_woken[client_id] = False
        self._stream_woken_at.pop(client_id, None)
        self._stream_chunk_count[client_id] = 0
        self._stream_peak_rms[client_id] = 0.0
        self._stream_ingest_queues.pop(client_id, None)
        self._stream_ingest_dropped.pop(client_id, None)
        self._stream_recent_audio.pop(client_id, None)
        self._stream_recent_audio_samples.pop(client_id, None)
        self._cue_held_chunks.pop(client_id, None)
        self._clear_wake_overlap(client_id)
        self._reset_aec()
        self.kws.reset()
        self.vad.reset()
        logger.info(
            "[STREAM] Continuous wake listening started for %s (kws_ready=%s conv=%s)",
            client_id,
            self.kws.is_ready,
            self._conversation_active,
        )

    def stop_continuous_client(self, client_id: str) -> None:
        self._drop_pending_merge(client_id, reason="stream_stopped")
        self._reset_speaker_state(client_id, clear_cache=True)
        self._recent_stream_turn.pop(client_id, None)
        if self._active_stream_client == client_id:
            self._active_stream_client = None
        self._stream_woken.pop(client_id, None)
        self._stream_woken_at.pop(client_id, None)
        self._stream_chunk_count.pop(client_id, None)
        self._stream_peak_rms.pop(client_id, None)
        self._stream_asr_busy.discard(client_id)
        self._stream_ingest_queues.pop(client_id, None)
        self._stream_ingest_dropped.pop(client_id, None)
        self._stream_recent_audio.pop(client_id, None)
        self._stream_recent_audio_samples.pop(client_id, None)
        self._cue_held_chunks.pop(client_id, None)
        self._clear_wake_overlap(client_id)
        self._reset_aec()
        ingest = self._stream_ingest_tasks.pop(client_id, None)
        self._stream_ingest_busy.discard(client_id)
        if ingest is not None and not ingest.done():
            ingest.cancel()

        if self._conversation_active and self._conversation_client_id == client_id:
            self._conversation_active = False
            self._conversation_mode = "follow_up"
            self._conversation_client_id = None
            self._conversation_origin = ""
            self._set_sm_follow_up_active(False)
            self._set_sm_chat_active(False)
            self._pause_conversation_timer()
            gen = self._conversation_generation
            logger.info("[CONV] ended client=%s reason=stream_stopped", client_id)
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._finalize_stream_stop(gen), name="baimao-stream-stop")
            except RuntimeError:
                pass

    async def _finalize_stream_stop(self, generation: int) -> None:
        if generation != self._conversation_generation:
            return
        await self._restore_input_duck()
        if self.sm.state == "LISTENING":
            await self.sm._set_state("IDLE", "对话已结束")
        await self.sm._emit("conversation_state", {"active": False, "reason": "stream_stopped"})

    def _cancel_stream_turn(self, client_id: str) -> None:
        tasks = self._stream_turn_tasks.pop(client_id, set())
        for task in tasks:
            if task is not None and not task.done():
                task.cancel()

    def submit_stream_bytes(self, client_id: str, raw_bytes: bytes) -> None:
        """Non-blocking WS ingest: buffer chunks FIFO while answers or wake cues are being handled."""
        if not raw_bytes:
            return
        if client_id in self._ptt_busy:
            return
        pcm = pcm16_bytes_to_float32(raw_bytes)
        if pcm.size == 0:
            return
        queue = self._stream_ingest_queues.get(client_id)
        if queue is None:
            queue = deque()
            self._stream_ingest_queues[client_id] = queue
        limit = max(1, int(self._stream_ingest_queue_limit))
        if len(queue) >= limit:
            queue.popleft()
            dropped = self._stream_ingest_dropped.get(client_id, 0) + 1
            self._stream_ingest_dropped[client_id] = dropped
            logger.warning(
                "[STREAM][%s] ingest queue overflow: dropped oldest chunk (total_dropped=%d limit=%d)",
                client_id,
                dropped,
                limit,
            )
        queue.append(pcm)
        if client_id in self._stream_ingest_busy:
            return
        self._stream_ingest_busy.add(client_id)
        task = asyncio.create_task(
            self._ingest_stream_chunk(client_id), name=f"baimao-ingest-{client_id}"
        )
        self._stream_ingest_tasks[client_id] = task

    async def _ingest_stream_chunk(self, client_id: str) -> None:
        try:
            while True:
                queue = self._stream_ingest_queues.get(client_id)
                if not queue:
                    break
                pcm = queue.popleft()
                try:
                    await self.feed_continuous_chunk(client_id, pcm)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("[STREAM][%s] ingest failed", client_id)
        except asyncio.CancelledError:
            return
        finally:
            self._stream_ingest_busy.discard(client_id)
            if self._stream_ingest_tasks.get(client_id) is asyncio.current_task():
                self._stream_ingest_tasks.pop(client_id, None)

    async def feed_continuous_chunk(self, client_id: str, pcm_float32: np.ndarray) -> None:
        if pcm_float32.size == 0:
            return
        if client_id in self._ptt_busy:
            return
        if self._active_stream_client is None:
            self.start_continuous_client(client_id)
        elif client_id != self._active_stream_client:
            return

        # 1. Recording mode captures raw audio directly regardless of KWS
        if self.sm.state == "RECORDING_CLIP":
            should_stop = self.sm.append_recording_pcm(pcm_float32, self.config.audio.sample_rate)
            if should_stop:
                await self.sm.stop_recording_mode(announce=True)
            return
        if self._cue_playing:
            self._hold_chunk_during_cue(client_id, pcm_float32)
            return

        cnt = self._stream_chunk_count.get(client_id, 0) + 1
        self._stream_chunk_count[client_id] = cnt
        rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
        peak = max(self._stream_peak_rms.get(client_id, 0.0), rms)
        self._stream_peak_rms[client_id] = peak
        if cnt == 1 or cnt % 120 == 0:
            logger.info(
                "[STREAM][%s] chunks=%d rms=%.4f peak=%.4f woken=%s conv=%s state=%s",
                client_id,
                cnt,
                rms,
                peak,
                self._stream_woken.get(client_id, False),
                self._conversation_active,
                self.sm.state,
            )
            self._stream_peak_rms[client_id] = 0.0

        # 2. Remove playback echo with the speaker reference before VAD/KWS/ASR.
        conditioned = self._condition_echo(pcm_float32)
        if conditioned is None or conditioned.size == 0:
            return
        pcm_float32 = conditioned
        self._push_recent_audio(client_id, pcm_float32)
        if client_id in self._merge_segments and self._chunk_has_voice(pcm_float32):
            self._touch_pending_merge(client_id)

        # 3. Active continuous conversation: VAD directly, no wake word needed.
        if self._conversation_active:
            if self._conversation_mode != "chat" and not self._conversation_enabled():
                await self._end_conversation(reason="dismissed", set_idle=True)
                return
            if self._conversation_client_id != client_id:
                await self._end_conversation(reason="client_changed", set_idle=False)
                return
            deadline = self._conversation_deadline
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                await self._end_conversation(reason="timeout", set_idle=True, play_close_cue=True)
                return
            if self._assistant_playback_active():
                # Never feed our own TTS/cue echo into VAD; only an explicit wake word may barge in.
                if self.kws.is_ready:
                    hit = self.kws.accept_waveform(pcm_float32, self.config.audio.sample_rate)
                    if hit:
                        await self._handle_wake_detected(client_id, hit, barge_in=True)
                return
            if deadline is not None and self._chunk_has_voice(pcm_float32):
                # Speech heard inside the window slides the deadline even before the turn completes.
                window = max(0.0, self._conversation_window_sec())
                if window > 0:
                    self._conversation_deadline = now + window
            segments = self.vad.feed(pcm_float32)
            if segments:
                await self._queue_stream_segments(
                    client_id, segments, via=self._conversation_origin or "conversation"
                )
            return

        woken = self._stream_woken.get(client_id, False)
        if not woken:
            media_like = self.sm.state in ("THINKING", "SPEAKING", "PLAYING_MEDIA") or (
                self._player_status() in ("playing", "speaking")
            )
            if media_like:
                # Barge-in requires the wake word: background chatter must never become a command.
                if self.kws.is_ready:
                    hit = self.kws.accept_waveform(pcm_float32, self.config.audio.sample_rate)
                    if hit:
                        await self._handle_wake_detected(client_id, hit, barge_in=True)
                return
            if self.kws.is_ready:
                hit = self.kws.accept_waveform(pcm_float32, self.config.audio.sample_rate)
                if hit:
                    await self._handle_wake_detected(client_id, hit)
                    return
            await self._try_asr_wake_fallback(client_id, pcm_float32)
            return

        # 4. Woken once: wait up to 10s for the first utterance, then hand off to conversation logic.
        woken_at = self._stream_woken_at.get(client_id, 0.0)
        if woken_at > 0 and (time.monotonic() - woken_at) > _WAKE_WAIT_TIMEOUT_SEC:
            flushed = self.vad.flush()
            self._stream_woken[client_id] = False
            self._stream_woken_at.pop(client_id, None)
            self._clear_wake_overlap(client_id)
            await self._restore_input_duck()
            pending, pending_via, pending_speaker = self._take_pending_merge(client_id, extra=flushed)
            if pending:
                self._begin_stream_turn(
                    client_id,
                    np.concatenate(pending),
                    via=pending_via or "wake",
                    speaker=pending_speaker,
                )
            else:
                if self.sm.state == "LISTENING":
                    await self.sm._set_state("IDLE")
            return

        if self._assistant_playback_active():
            return
        segments = self.vad.feed(self._take_wake_overlap(client_id, pcm_float32))
        if segments:
            await self._queue_stream_segments(client_id, segments, via="wake")

    def _push_recent_audio(self, client_id: str, pcm: np.ndarray) -> None:
        """Keep ~2s of conditioned audio so the wake trigger chunk can be replayed after VAD reset."""
        if pcm is None or pcm.size == 0:
            return
        ring = self._stream_recent_audio.get(client_id)
        if ring is None:
            ring = deque()
            self._stream_recent_audio[client_id] = ring
        ring.append(pcm)
        total = self._stream_recent_audio_samples.get(client_id, 0) + int(pcm.size)
        max_samples = max(1, int(self.config.audio.sample_rate * _STREAM_RECENT_AUDIO_SEC))
        while total > max_samples and ring:
            dropped = ring.popleft()
            total -= int(dropped.size)
        self._stream_recent_audio_samples[client_id] = total

    def _capture_wake_overlap(self, client_id: str) -> np.ndarray | None:
        """Trailing audio of the triggering chunk (KWS reports a hit only after consuming a whole chunk)."""
        ring = self._stream_recent_audio.get(client_id)
        if not ring:
            return None
        max_samples = max(1, int(self.config.audio.sample_rate * _WAKE_OVERLAP_SEC))
        tail: list[np.ndarray] = []
        total = 0
        for chunk in reversed(ring):
            tail.append(chunk)
            total += int(chunk.size)
            if total >= max_samples:
                break
        if not tail:
            return None
        overlap = np.concatenate(list(reversed(tail))) if len(tail) > 1 else tail[0]
        if overlap.size > max_samples:
            overlap = overlap[-max_samples:]
        return np.array(overlap, dtype=np.float32, copy=True)

    def _clear_wake_overlap(self, client_id: str) -> None:
        self._wake_overlap.pop(client_id, None)
        self._wake_overlap_at.pop(client_id, None)

    def _take_wake_overlap(self, client_id: str, pcm: np.ndarray) -> np.ndarray:
        """Prepend the wake overlap only once real follow-up speech arrives, never for a lone wake word."""
        overlap = self._wake_overlap.get(client_id)
        if overlap is None or overlap.size == 0:
            return pcm
        age = time.monotonic() - self._wake_overlap_at.get(client_id, 0.0)
        if age > _WAKE_OVERLAP_MAX_AGE_SEC:
            self._clear_wake_overlap(client_id)
            return pcm
        if not self._chunk_has_voice(pcm):
            return pcm
        self._clear_wake_overlap(client_id)
        return np.concatenate([overlap, pcm])

    def _assistant_playback_active(self) -> bool:
        """True while assistant audio is actually emitting sound; post-cue echo cooldown is excluded."""
        if bool(getattr(self.sm, "is_speaking", False)):
            return True
        if self._player_status() in ("speaking", "playing"):
            return True
        return str(getattr(self.sm, "state", "")) in ("SPEAKING", "PLAYING_MEDIA")

    def _chunk_has_voice(self, pcm: np.ndarray) -> bool:
        if pcm is None or pcm.size < 160:
            return False
        frame_len = max(1, int(self.config.audio.sample_rate * 0.032))
        if pcm.size < frame_len:
            return float(np.sqrt(np.mean(np.square(pcm)))) >= 0.018
        hop = max(1, int(self.config.audio.sample_rate * 0.016))
        for start in range(0, pcm.size - frame_len + 1, hop):
            frame = pcm[start : start + frame_len]
            if float(np.sqrt(np.mean(np.square(frame)))) >= 0.018:
                return True
        return False

    def _touch_pending_merge(self, client_id: str) -> None:
        if client_id not in self._merge_segments or self._merge_gap_sec() <= 0:
            return
        window = (
            self._semantic_incomplete_wait_sec()
            if self._semantic_ready()
            else self._merge_gap_sec()
        )
        if window <= 0:
            return
        now = time.monotonic()
        started = self._merge_started_at.get(client_id, now)
        deadline = min(now + window, started + _MERGE_MAX_SPAN_SEC)
        if deadline > self._merge_deadline.get(client_id, 0.0):
            self._merge_deadline[client_id] = deadline

    def _drop_pending_merge(self, client_id: str, *, reason: str = "") -> None:
        had_pending = client_id in self._merge_segments
        self._merge_segments.pop(client_id, None)
        self._merge_speakers.pop(client_id, None)
        self._merge_started_at.pop(client_id, None)
        self._merge_deadline.pop(client_id, None)
        self._merge_via.pop(client_id, None)
        self._merge_versions.pop(client_id, None)
        self._merge_events.pop(client_id, None)
        task = self._merge_tasks.pop(client_id, None)
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        if had_pending:
            logger.info("[MERGE][%s] dropped pending buffer reason=%s", client_id, reason or "clear")

    def _take_pending_merge(
        self, client_id: str, *, extra: list[np.ndarray] | None = None
    ) -> tuple[list[np.ndarray], str, SegmentSpeaker | None]:
        segments = self._merge_segments.pop(client_id, [])
        speaker = self._merge_speakers.pop(client_id, None)
        if extra:
            segments = [*segments, *[seg for seg in extra if seg is not None and seg.size > 0]]
        self._merge_started_at.pop(client_id, None)
        self._merge_deadline.pop(client_id, None)
        self._merge_versions.pop(client_id, None)
        self._merge_events.pop(client_id, None)
        via = self._merge_via.pop(client_id, "")
        task = self._merge_tasks.pop(client_id, None)
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        return segments, via, speaker

    def _speaker_cfg(self) -> Any:
        return getattr(self.config, "speaker", None)

    def _reset_speaker_state(self, client_id: str, *, clear_cache: bool = True) -> None:
        self._stream_owners.pop(client_id, None)
        if clear_cache:
            self._speaker_caches.pop(client_id, None)
            self._merge_speakers.pop(client_id, None)

    def _attribution_enabled(self) -> bool:
        cfg = self._speaker_cfg()
        if cfg is not None and not bool(getattr(cfg, "segment_attribution_enabled", True)):
            return False
        engine = self._voiceprint_engine
        return engine is not None and bool(getattr(engine, "is_ready", False))

    async def _load_speaker_profiles(self) -> list[dict[str, Any]]:
        repo = getattr(self.sm, "repo", None)
        lister = getattr(repo, "list_speakers", None)
        if not callable(lister):
            return []
        try:
            result = lister()
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            logger.warning(
                "Failed to load speaker profiles for segment attribution", exc_info=True
            )
            return []
        return [item for item in (result or []) if isinstance(item, dict)]

    def _identify_segment_speaker(
        self,
        client_id: str,
        segment: np.ndarray,
        *,
        profiles: list[dict[str, Any]],
        via: str,
    ) -> SegmentSpeaker:
        cache = self._speaker_caches.setdefault(client_id, {})
        engine = self._voiceprint_engine
        pending_speaker = self._merge_speakers.get(client_id)
        previous_key = (
            pending_speaker.speaker_key
            if pending_speaker is not None and pending_speaker.speaker_key
            else None
        )
        if not previous_key:
            recent = self._recent_stream_turn.get(client_id)
            if recent and recent.get("speaker_key"):
                previous_key = str(recent["speaker_key"])
        cfg = self._speaker_cfg()
        change_threshold = float(getattr(cfg, "speaker_change_threshold", 0.70))
        overlap_threshold = float(getattr(cfg, "overlap_low_similarity_threshold", 0.25))
        match_threshold = float(
            getattr(getattr(self.config, "voiceprint", None), "match_threshold", 0.60)
        )
        result = identify_segment(
            segment,
            self.config.audio.sample_rate,
            engine=engine,
            profiles=profiles,
            cache=cache,
            threshold=match_threshold,
            change_threshold=change_threshold,
            overlap_threshold=overlap_threshold,
            previous_key=previous_key,
            min_audio_sec=float(getattr(engine, "min_audio_sec", 0.6) or 0.6),
        )
        seg_sec = float(segment.size) / max(1, int(self.config.audio.sample_rate))
        logger.info(
            "[SPEAKER][SEG] client=%s key=%s id=%s name=%s role=%s known=%s conf=%.3f "
            "overlap=%s low_conf=%s source=%s reason=%s seg_sec=%.2f previous=%s via=%s",
            client_id,
            result.speaker_key or "-",
            result.speaker_id,
            result.name or "-",
            result.role or "-",
            result.is_known,
            result.confidence,
            result.is_overlap,
            result.is_low_confidence,
            result.source or "-",
            result.reason or "-",
            seg_sec,
            previous_key or "-",
            via,
        )
        return result

    def _accept_attributed_part(
        self,
        client_id: str,
        speaker: SegmentSpeaker,
        *,
        via: str,
    ) -> bool:
        cfg = self._speaker_cfg()
        discard_non_owner = (
            bool(getattr(cfg, "discard_non_owner_segments", True)) if cfg is not None else True
        )
        new_key = speaker.speaker_key
        if speaker.is_overlap:
            logger.info(
                "[SPEAKER][SEG] client=%s dropped reason=overlap conf=%.3f source=%s via=%s",
                client_id,
                speaker.confidence,
                speaker.source or "-",
                via,
            )
            return False
        if speaker.is_low_confidence and not new_key and speaker.reason == "no_embedding":
            logger.info(
                "[SPEAKER][SEG] client=%s dropped reason=low_confidence source=%s via=%s",
                client_id,
                speaker.source or "-",
                via,
            )
            return False
        pending = self._merge_segments.get(client_id)
        pending_speaker = self._merge_speakers.get(client_id)
        pending_key = (
            pending_speaker.speaker_key
            if pending_speaker is not None and pending_speaker.speaker_key
            else ""
        )
        if not new_key:
            # Unattributed low-confidence segments (e.g. too_short) may only inherit an
            # existing attributed buffer; they must never start an unattributed buffer.
            if pending is None or not pending_key:
                logger.info(
                    "[SPEAKER][SEG] client=%s dropped reason=unattributed_short source=%s via=%s",
                    client_id,
                    speaker.source or "-",
                    via,
                )
                return False
            return True
        owner_key = self._stream_owners.get(client_id)
        if new_key and owner_key is None:
            self._stream_owners[client_id] = new_key
            owner_key = new_key
            logger.info(
                "[SPEAKER][SEG] owner_claimed client=%s owner=%s name=%s role=%s via=%s",
                client_id,
                new_key,
                speaker.name or "-",
                speaker.role or "-",
                via,
            )
        if pending is not None and pending_key and new_key and pending_key != new_key:
            logger.info(
                "[SPEAKER][SEG] speaker_change client=%s from=%s to=%s via=%s",
                client_id,
                pending_key,
                new_key,
                via,
            )
            self._flush_pending_merge(client_id, reason="speaker_change")
            pending = None
            pending_speaker = None
            pending_key = ""
        if new_key and owner_key and new_key != owner_key and discard_non_owner:
            if pending is not None:
                logger.info(
                    "[SPEAKER][SEG] speaker_change client=%s from=%s to=%s via=%s",
                    client_id,
                    pending_key or "unknown",
                    new_key,
                    via,
                )
                self._flush_pending_merge(client_id, reason="speaker_change")
            logger.info(
                "[SPEAKER][SEG] client=%s dropped reason=non_owner speaker=%s owner=%s via=%s",
                client_id,
                new_key,
                owner_key,
                via,
            )
            return False
        if pending is not None and not pending_key:
            logger.info(
                "[SPEAKER][SEG] unattributed_boundary client=%s to=%s via=%s",
                client_id,
                new_key,
                via,
            )
            self._flush_pending_merge(client_id, reason="unattributed_boundary")
        return True

    def _accumulate_stream_segments(
        self,
        client_id: str,
        segments: list[np.ndarray],
        *,
        via: str,
        speaker: SegmentSpeaker | None = None,
    ) -> None:
        parts = [seg for seg in segments if seg is not None and seg.size > 0]
        if not parts:
            return
        gap = self._merge_gap_sec()
        if gap <= 0:
            merged = np.concatenate(parts) if len(parts) > 1 else parts[0]
            self._begin_stream_turn(client_id, merged, via=via, speaker=speaker)
            return
        now = time.monotonic()
        semantic = self._semantic_ready()
        existing = self._merge_segments.get(client_id)
        if existing:
            current_speaker = self._merge_speakers.get(client_id)
            speaker_key = speaker.speaker_key if speaker is not None else ""
            current_key = (
                current_speaker.speaker_key if current_speaker is not None else ""
            )
            if speaker_key and not current_key:
                logger.info(
                    "[SPEAKER][SEG] unattributed_boundary client=%s to=%s via=%s",
                    client_id,
                    speaker_key,
                    via,
                )
                self._flush_pending_merge(client_id, reason="unattributed_boundary")
                existing = None
            elif speaker_key and current_key and speaker_key != current_key:
                logger.info(
                    "[SPEAKER][SEG] speaker_change client=%s from=%s to=%s via=%s",
                    client_id,
                    current_key,
                    speaker_key,
                    via,
                )
                self._flush_pending_merge(client_id, reason="speaker_change")
                existing = None
        if existing:
            existing.extend(parts)
            logger.info(
                "[MERGE][%s] appended parts=%d seg_sec=%.2f via=%s",
                client_id,
                len(existing),
                sum(int(seg.size) for seg in parts) / float(self.config.audio.sample_rate),
                via,
            )
        else:
            self._merge_segments[client_id] = list(parts)
            if speaker is not None and speaker.speaker_key:
                self._merge_speakers[client_id] = speaker
            else:
                self._merge_speakers.pop(client_id, None)
            self._merge_started_at[client_id] = now
            self._merge_via[client_id] = via
            self._merge_events[client_id] = asyncio.Event()
            logger.info(
                "[MERGE][%s] buffering parts=%d seg_sec=%.2f mode=%s via=%s",
                client_id,
                len(parts),
                sum(int(seg.size) for seg in parts) / float(self.config.audio.sample_rate),
                "semantic" if semantic else f"gap_{int(gap * 1000)}ms",
                via,
            )
        started = self._merge_started_at.get(client_id, now)
        self._merge_versions[client_id] = self._merge_versions.get(client_id, 0) + 1
        if semantic:
            # The watcher evaluates the semantic model immediately and sets the real deadline.
            self._merge_deadline[client_id] = started + _MERGE_MAX_SPAN_SEC
        else:
            self._merge_deadline[client_id] = min(now + gap, started + _MERGE_MAX_SPAN_SEC)
        event = self._merge_events.get(client_id)
        if event is not None:
            event.set()
        task = self._merge_tasks.get(client_id)
        if task is None or task.done():
            self._merge_tasks[client_id] = asyncio.create_task(
                self._merge_watch(client_id), name=f"baimao-merge-{client_id}"
            )

    async def _evaluate_turn_completion(self, client_id: str, version: int) -> float | None:
        segments = self._merge_segments.get(client_id)
        if not segments:
            return None
        audio = np.concatenate(segments) if len(segments) > 1 else segments[0]
        duration = audio.size / float(self.config.audio.sample_rate)
        t0 = time.monotonic()
        try:
            prob = await asyncio.to_thread(self.turn_detector.predict_complete, audio)
        except Exception:
            logger.exception("[MERGE][%s] semantic endpoint failed; falling back to gap timer", client_id)
            self._semantic_failed = True
            return None
        if prob is None:
            self._semantic_failed = True
            return None
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        threshold = self._semantic_threshold()
        stale = self._merge_versions.get(client_id, 0) != version
        logger.info(
            "[MERGE][%s] semantic endpoint prob=%.3f duration=%.2fs parts=%d complete=%s elapsed_ms=%d%s",
            client_id,
            prob,
            duration,
            len(segments),
            prob >= threshold,
            elapsed_ms,
            " stale" if stale else "",
        )
        return float(prob)

    def _flush_pending_merge(self, client_id: str, *, reason: str) -> None:
        started = self._merge_started_at.get(client_id, 0.0)
        segments, via, speaker = self._take_pending_merge(client_id)
        if not segments:
            return
        merged = np.concatenate(segments) if len(segments) > 1 else segments[0]
        duration = merged.size / float(self.config.audio.sample_rate)
        logger.info(
            "[MERGE][%s] flush parts=%d duration=%.2fs held_ms=%d via=%s reason=%s",
            client_id,
            len(segments),
            duration,
            int((time.monotonic() - started) * 1000) if started else 0,
            via or "conversation",
            reason,
        )
        if self._active_stream_client == client_id or self._conversation_client_id == client_id:
            self._begin_stream_turn(client_id, merged, via=via or "conversation", speaker=speaker)

    async def _merge_watch(self, client_id: str) -> None:
        last_version = -1
        try:
            while client_id in self._merge_segments:
                version = self._merge_versions.get(client_id, 0)
                if version != last_version:
                    last_version = version
                    if self._semantic_ready():
                        prob = await self._evaluate_turn_completion(client_id, version)
                        if client_id not in self._merge_segments:
                            return
                        if self._merge_versions.get(client_id, 0) != version:
                            continue
                        now = time.monotonic()
                        started = self._merge_started_at.get(client_id, now)
                        if prob is not None and prob >= self._semantic_threshold():
                            self._flush_pending_merge(
                                client_id, reason=f"semantic_complete p={prob:.2f}"
                            )
                            return
                        wait = self._semantic_incomplete_wait_sec() if prob is not None else self._merge_gap_sec()
                        self._merge_deadline[client_id] = min(now + wait, started + _MERGE_MAX_SPAN_SEC)
                deadline = self._merge_deadline.get(client_id)
                if deadline is None:
                    return
                now = time.monotonic()
                if now >= deadline:
                    self._flush_pending_merge(
                        client_id, reason="semantic_wait_timeout" if self._semantic_ready() else "gap"
                    )
                    return
                event = self._merge_events.get(client_id)
                if event is None:
                    await asyncio.sleep(max(0.0, deadline - now))
                    continue
                event.clear()
                if self._merge_versions.get(client_id, 0) != version:
                    continue
                try:
                    await asyncio.wait_for(event.wait(), timeout=max(0.0, deadline - now))
                except asyncio.TimeoutError:
                    pass
        finally:
            current = asyncio.current_task()
            if self._merge_tasks.get(client_id) is current:
                self._merge_tasks.pop(client_id, None)

    async def _queue_stream_segments(
        self,
        client_id: str,
        segments: list[np.ndarray],
        *,
        via: str,
    ) -> None:
        parts = [seg for seg in segments if seg is not None and seg.size > 0]
        if not parts:
            return
        if not self._attribution_enabled():
            if not self._merge_segments.get(client_id):
                merged = await self._try_merge_recent_thinking_turn(client_id, parts)
                if merged is not None:
                    parts, via = merged
            self._accumulate_stream_segments(client_id, parts, via=via)
            return
        profiles = await self._load_speaker_profiles()
        for part in parts:
            speaker = self._identify_segment_speaker(client_id, part, profiles=profiles, via=via)
            if not self._accept_attributed_part(client_id, speaker, via=via):
                continue
            buffer_speaker = self._merge_speakers.get(client_id)
            effective_speaker = speaker if speaker.speaker_key else buffer_speaker
            run_parts = [part]
            run_via = via
            if not self._merge_segments.get(client_id):
                recent = self._recent_stream_turn.get(client_id) or {}
                recent_key = str(recent.get("speaker_key") or "")
                new_key = effective_speaker.speaker_key if effective_speaker is not None else ""
                if recent_key and new_key and recent_key == new_key:
                    merged = await self._try_merge_recent_thinking_turn(client_id, run_parts)
                    if merged is not None:
                        run_parts, run_via = merged
            self._accumulate_stream_segments(
                client_id,
                run_parts,
                via=run_via,
                speaker=effective_speaker,
            )

    async def _try_merge_recent_thinking_turn(
        self, client_id: str, parts: list[np.ndarray]
    ) -> tuple[list[np.ndarray], str] | None:
        late_sec = self._late_merge_sec()
        if late_sec <= 0:
            return None
        recent = self._recent_stream_turn.get(client_id)
        if not recent:
            return None
        task = recent.get("task")
        if task is None or task.done():
            self._recent_stream_turn.pop(client_id, None)
            return None
        age = time.monotonic() - float(recent.get("started_at") or 0.0)
        if age > late_sec:
            return None
        if getattr(self.sm, "state", "") != "THINKING":
            return None
        if bool(getattr(self.sm, "is_speaking", False)):
            return None
        if bool(getattr(self.sm, "_active_turn_has_tool_calls", False)):
            return None
        previous_segment = recent.get("segment")
        previous_via = str(recent.get("via") or "conversation")
        self._recent_stream_turn.pop(client_id, None)
        logger.info(
            "[MERGE][%s] supplement during thinking age=%.2fs -> restart merged turn",
            client_id,
            age,
        )
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if previous_segment is None or getattr(previous_segment, "size", 0) <= 0:
            return parts, previous_via
        return [previous_segment, *parts], previous_via

    def _begin_stream_turn(
        self,
        client_id: str,
        segment: np.ndarray,
        *,
        via: str,
        speaker: SegmentSpeaker | None = None,
    ) -> None:
        self._stream_woken[client_id] = False
        self._stream_woken_at.pop(client_id, None)
        self._clear_wake_overlap(client_id)
        self._pause_conversation_timer()
        task = asyncio.create_task(
            self._run_stream_utterance(client_id, segment, via=via),
            name=f"baimao-turn-{client_id}",
        )
        self._stream_turn_tasks.setdefault(client_id, set()).add(task)
        self._recent_stream_turn[client_id] = {
            "task": task,
            "segment": segment,
            "via": via,
            "speaker_key": speaker.speaker_key if speaker is not None else "",
            "started_at": time.monotonic(),
        }

    async def _run_stream_utterance(self, client_id: str, segment: np.ndarray, *, via: str) -> None:
        result: dict[str, Any] | None = None
        try:
            await self._duck_media_for_input()
            try:
                result = await self.sm.handle_audio_utterance(
                    segment, sample_rate=self.config.audio.sample_rate, source=client_id
                )
            except asyncio.CancelledError:
                logger.info("[STREAM][%s] utterance turn cancelled", client_id)
                return
            except Exception:
                logger.exception("[STREAM][%s] utterance turn failed", client_id)
                result = None

            if result is None:
                if self._conversation_active:
                    await self._arm_conversation(client_id, via=via, log_event="renewed")
                elif self.sm.state == "LISTENING":
                    await self.sm._set_state("IDLE")
                return
            await self._after_turn_result(client_id, result, via=via, from_stream=True)
        finally:
            recent = self._recent_stream_turn.get(client_id)
            if recent is not None and recent.get("task") is asyncio.current_task():
                self._recent_stream_turn.pop(client_id, None)
            tasks = self._stream_turn_tasks.get(client_id)
            if tasks is not None:
                tasks.discard(asyncio.current_task())
                if not tasks:
                    self._stream_turn_tasks.pop(client_id, None)

    async def _handle_wake_detected(
        self, client_id: str, keyword: str, *, via: str = "kws", barge_in: bool = False
    ) -> None:
        logger.info("[WAKE][%s] DETECTED: %s (via=%s, barge_in=%s)", client_id, keyword, via, barge_in)
        wake_overlap = self._capture_wake_overlap(client_id)
        self._drop_pending_merge(client_id, reason="wake")
        self._reset_speaker_state(client_id, clear_cache=True)
        self._stream_woken[client_id] = True
        self.vad.reset()
        if barge_in:
            # Wake word during a reply or music is an explicit interrupt: silence now, listen clean.
            await self.sm.interrupt_for_barge_in()
        await self.sm._emit("wake_detected", {"keyword": keyword, "source": client_id})
        await self.sm._set_state("LISTENING", f"已唤醒：{keyword}")
        media_busy = self._player_status() in ("playing", "paused", "suspended", "speaking")
        if barge_in:
            await self._restore_input_duck()
        else:
            await self._duck_media_for_input()
        if not media_busy:
            # Suppress the wake chime's echo while still acknowledging wake immediately.
            self.sm.is_speaking = True
            try:
                await self.sm.player.play_cue("wake")
            except Exception as exc:
                logger.warning("Wake cue playback failed: %s", exc)
            finally:
                self.sm.is_speaking = False
                self.sm._echo_unlock_at = time.monotonic() + 0.35
        else:
            self.sm._echo_unlock_at = time.monotonic() + 0.15
        self.vad.reset()
        if wake_overlap is not None and wake_overlap.size > 0:
            self._wake_overlap[client_id] = wake_overlap
            self._wake_overlap_at[client_id] = time.monotonic()
        else:
            self._clear_wake_overlap(client_id)
        if barge_in and self._conversation_active and self._conversation_client_id == client_id:
            await self._arm_conversation(client_id, via="barge_in", log_event="renewed", play_cue=False)
        self._stream_woken_at[client_id] = time.monotonic()

    async def _try_asr_wake_fallback(self, client_id: str, pcm_float32: np.ndarray) -> None:
        """Fallback wake detection for far-field voices the lightweight KWS model misses."""
        if self._conversation_active or self.sm.state not in ("IDLE", "LISTENING", "PLAYING_MEDIA"):
            return
        if client_id in self._stream_asr_busy:
            return
        segments = self.vad.feed(pcm_float32)
        if not segments:
            return
        self._stream_asr_busy.add(client_id)
        try:
            transcript = await self.sm.asr.transcribe(segments[0], self.config.audio.sample_rate)
            matched = transcript_matches_wake_word(transcript, self.config.companion.wake_word)
            logger.info(
                "[WAKE-ASR][%s] transcript=%r matched=%s",
                client_id,
                transcript,
                matched,
            )
            if matched:
                await self._handle_wake_detected(client_id, self.config.companion.wake_word, via="asr")
        except Exception as exc:
            logger.debug("ASR wake fallback failed: %s", exc)
        finally:
            self._stream_asr_busy.discard(client_id)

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
