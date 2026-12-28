"""Interaction state machine with strict interruption, poetic TTS pacing, chimes, and dialogue logs."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

from app.ai.agent_tools import fetch_weather, web_search
from app.ai.asr import SenseVoiceASR, save_pcm_to_wav
from app.ai.fast_router import FastAction, route_fast_path
from app.ai.llm import LMStudioClient
from app.ai.speaker_age import SpeakerProfile, classify_speaker, estimate_median_f0_hz
from app.ai.time_context import format_now_for_prompt
from app.ai.tts.base import TTSEngine
from app.audio.chimes import apply_cosine_fades, generate_cue
from app.audio.player import AudioPlayer, _resample_linear
from app.config import AppConfig
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary
from app.media.pinyin_utils import clean_text
from app.media.sfx import SfxLibrary

logger = logging.getLogger(__name__)

# Single-character breath/echo filler sounds that should be silently ignored by hands-free ASR
_FILLER_NOISE_SET = {"嗯", "啊", "呃", "哦", "唔", "唉", "额", "呵", "哼", "嘿", "喂"}

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class AnimalGameSession:
    active: bool = False
    phase: str = "idle"  # "idle" | "intro" | "playing" | "waiting" | "done"
    selected_animals: list[dict[str, Any]] = field(default_factory=list)
    current_index: int = -1
    recent_ids: list[str] = field(default_factory=list)
    status_text: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "phase": self.phase,
            "total": len(self.selected_animals),
            "current_index": self.current_index,
            "status_text": self.status_text,
            "animals": [
                {
                    "id": a["id"],
                    "name": a["name"],
                    "emoji": a["emoji"],
                    "sound_word": a.get("sound_word", ""),
                }
                for a in self.selected_animals
            ],
        }


class InteractionStateMachine:
    """Coordinates voice/text interactions, single-channel interrupt, echo lock, and moment capture."""

    def __init__(
        self,
        *,
        config: AppConfig,
        repo: Repository,
        library: MediaLibrary,
        fetcher: BilibiliFetcher,
        player: AudioPlayer,
        asr: SenseVoiceASR,
        tts: TTSEngine,
        llm: LMStudioClient,
        sfx: SfxLibrary | None = None,
        on_event: EventCallback | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.library = library
        self.fetcher = fetcher
        self.player = player
        self.asr = asr
        self.tts = tts
        self.llm = llm
        self.sfx = sfx or SfxLibrary(config)
        self.on_event = on_event

        self.state: str = "IDLE"  # IDLE | LISTENING | THINKING | SPEAKING | PLAYING_MEDIA | RECORDING_CLIP
        self.is_speaking: bool = False
        self._echo_unlock_at: float = 0.0
        self._busy_lock = asyncio.Lock()
        self.animal_game = AnimalGameSession()
        self._animal_game_task: asyncio.Task[None] | None = None

        # Manual toddler recording state
        self._recording_chunks: list[np.ndarray] = []
        self._recording_target_track: dict[str, Any] | None = None
        self._recording_target_note: str = ""
        self._recording_started_at: float = 0.0
        self._recording_silence_sec: float = 0.0

        # Wire player callbacks back into this orchestrator
        self.player.on_listen_finished = self._on_listen_finished
        self.player.on_recite_track = self.recite_track_via_tts
        self.player.on_interrupt = self._on_player_interrupt

    def _on_player_interrupt(self) -> None:
        if hasattr(self.tts, "cancel_pending"):
            self.tts.cancel_pending()

    @property
    def is_listening_suppressed(self) -> bool:
        """True while TTS is speaking or within post-speech echo cooldown."""
        if self.is_speaking:
            return True
        return time.monotonic() < self._echo_unlock_at

    async def _set_state(self, new_state: str, detail: str = "") -> None:
        self.state = new_state
        await self._emit("state_changed", {"state": new_state, "detail": detail})

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        if self.on_event:
            try:
                await self.on_event(event, data)
            except Exception as exc:
                logger.debug("StateMachine emit failed: %s", exc)

    async def _on_listen_finished(self, track: dict[str, Any], mode: str, listened_sec: float) -> None:
        res = await self.repo.record_play_log(
            track_id=int(track["id"]),
            mode=mode,
            listened_sec=listened_sec,
            duration_sec=float(track.get("duration_sec") or 0.0),
            min_ratio=self.config.media.effective_listen_ratio,
            min_sec=self.config.media.effective_listen_min_sec,
        )
        if res["completed"]:
            await self._emit("listen_recorded", {"track_id": track["id"], "title": track["title"], **res})

    async def speak(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
        stop_existing_media: bool = False,
    ) -> float:
        """Speak text as one continuous utterance with IS_SPEAKING echo lock and streaming first-audio."""
        clean = text.strip()
        if not clean:
            return 0.0
        if stop_existing_media:
            await self.player.interrupt()

        self.is_speaking = True
        self.player._active_stop.clear()
        await self._set_state("SPEAKING", clean)
        await self._emit("baimao_reply", {"text": clean})
        try:
            stream_fn = getattr(self.tts, "stream_synthesize", None)
            checker = getattr(self.tts, "can_stream", None)
            can_stream = callable(stream_fn)
            if can_stream and callable(checker):
                can_stream = bool(checker(poetic=poetic, speed=speed))
            if can_stream:
                played = await self.player.play_tts_stream(
                    stream_fn(clean, speed=speed, poetic=poetic),
                    stop_existing_media=False,
                    lead_in_ms=380.0,
                    tail_ms=220.0,
                )
                if played > 0.0 or self.player._active_stop.is_set():
                    return played
                logger.warning("Streaming TTS produced no audio; falling back to full synthesis")
            pcm, sr = await self.tts.synthesize(clean, speed=speed, poetic=poetic)
            return await self.player.play_tts_pcm(pcm, sr, stop_existing_media=False)
        finally:
            self.is_speaking = False
            self._echo_unlock_at = time.monotonic() + (self.config.audio.echo_cooldown_ms / 1000.0)
            if self.state == "SPEAKING":
                await self._set_state("IDLE")

    @staticmethod
    def _split_poem_couplets(intro: str, lyrics: str) -> list[str]:
        """Split uncached poem into couplet-level sentences so first line plays in ~4s without chopping commas."""
        if not lyrics:
            return [intro]
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?])", lyrics) if p.strip()]
        if len(parts) <= 1:
            return [f"{intro}{lyrics}"]
        # Attach title+author intro to the first couplet so Stage 1 speaks intro + couplet 1 immediately
        out = [f"{intro}{parts[0]}"]
        out.extend(parts[1:])
        return out

    async def recite_track_via_tts(self, track: dict[str, Any]) -> float:
        """Recite a poem seamlessly: 0ms from disk cache, or pipelined couplet-by-couplet on new voice!

        Holds IS_SPEAKING across the entire sequence so echo/breath never triggers mid-poem,
        plays the warm start chime immediately on cache miss so switching voices never feels stuck,
        and caches the stitched WAV to disk once complete so repeated listens start in 0ms.
        """
        import hashlib
        import wave

        title = (track.get("title") or "").strip()
        author = (track.get("author") or "").strip()
        lyrics = (track.get("lyrics_text") or "").strip()
        imagery = (track.get("imagery_note") or "").strip()

        poem_speed = round(max(0.55, float(self.config.voice_models.poem_speed_ratio)), 3)

        intro = f"{title}，{author}。" if author else f"{title}。"
        verse_text = f"{intro}{lyrics}" if lyrics else intro
        closing_text = f"{title}念完啦，想再听一遍可以说再听一遍。"
        outro_text = f"{imagery}{closing_text}" if imagery else closing_text
        display_text = f"{verse_text}{imagery}" if imagery else verse_text

        cache_dir = self.config.cache_dir / "tts_poems"
        cache_dir.mkdir(parents=True, exist_ok=True)
        voice_key = getattr(self.tts, "speaker", None) or self.tts.detail
        sig_src = f"v4_qwen3|{self.tts.name}|{voice_key}|{poem_speed}|{verse_text}|{outro_text}"
        cache_hash = hashlib.md5(sig_src.encode("utf-8")).hexdigest()[:12]
        cache_wav = cache_dir / f"poem_{track.get('id', 'x')}_{cache_hash}.wav"

        if self.player._media_task is None or self.player._media_task.done():
            self.player._media_stop.clear()
        self.is_speaking = True
        await self._set_state("SPEAKING", f"朗诵：{title}")
        try:
            # 1. Fast path: instant 0ms playback on disk cache hit!
            if cache_wav.exists() and cache_wav.stat().st_size > 1000:
                await self._emit("baimao_reply", {"text": display_text})
                with wave.open(str(cache_wav), "rb") as wf:
                    sr = wf.getframerate()
                    raw = wf.readframes(wf.getnframes())
                    full_pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if self.player._media_stop.is_set():
                    return 0.0
                return await self.player.play_tts_pcm(full_pcm, sr, stop_existing_media=False)

            # 2. Cache miss (e.g. newly switched voice): play start chime immediately & pipeline couplets!
            await self._emit("baimao_reply", {"text": f"正在用当前音色准备《{title}》… {display_text}"})
            couplets = self._split_poem_couplets(intro, lyrics)
            stages: list[tuple[str, float, bool]] = [(c, poem_speed, True) for c in couplets]
            stages.append((outro_text, 1.0, False))

            # Kick off Stage 0 synthesis right away while playing the warm poem_start chime
            next_task: asyncio.Task[tuple[np.ndarray, int]] | None = asyncio.create_task(
                self.tts.synthesize(stages[0][0], speed=stages[0][1], poetic=stages[0][2])
            )
            start_cue_24k, cue_sr = generate_cue("poem_start", sample_rate=24000)
            total_dur = 0.0
            sr = 24000
            verse_pcms: list[np.ndarray] = []
            outro_pcm = np.zeros(0, dtype=np.float32)
            completed_all = True

            try:
                if not self.player._media_stop.is_set():
                    cue_with_gap = np.concatenate(
                        [start_cue_24k, np.zeros(int(cue_sr * 0.18), dtype=np.float32)]
                    )
                    total_dur += await self.player.play_tts_pcm(
                        cue_with_gap,
                        cue_sr,
                        stop_existing_media=False,
                        lead_in_ms=380.0,
                        tail_ms=0.0,
                    )

                for idx, (_, _, is_poetic) in enumerate(stages):
                    assert next_task is not None
                    pcm, seg_sr = await next_task
                    next_task = None
                    if self.player._media_stop.is_set() or pcm.size == 0:
                        completed_all = False
                        break
                    if idx == 0:
                        sr = seg_sr
                        await self._emit("baimao_reply", {"text": display_text})
                    elif seg_sr != sr:
                        pcm = _resample_linear(pcm, seg_sr, sr)

                    is_last_stage = idx == len(stages) - 1
                    if not is_last_stage:
                        n_text, n_spd, n_poetic = stages[idx + 1]
                        next_task = asyncio.create_task(
                            self.tts.synthesize(n_text, speed=n_spd, poetic=n_poetic)
                        )

                    if is_poetic:
                        verse_pcms.append(pcm)
                        # Natural breath between couplets; play end_cue right after the final verse couplet
                        is_last_verse = idx == len(stages) - 2
                        if is_last_verse:
                            end_cue, ec_sr = generate_cue("poem_end", sample_rate=sr)
                            if ec_sr != sr:
                                end_cue = _resample_linear(end_cue, ec_sr, sr)
                            play_seg = np.concatenate(
                                [
                                    pcm,
                                    np.zeros(int(sr * 0.45), dtype=np.float32),
                                    end_cue,
                                    np.zeros(int(sr * 0.25), dtype=np.float32),
                                ]
                            )
                        else:
                            play_seg = np.concatenate([pcm, np.zeros(int(sr * 0.22), dtype=np.float32)])
                        total_dur += await self.player.play_tts_pcm(
                            play_seg, sr, stop_existing_media=False, lead_in_ms=0.0, tail_ms=0.0
                        )
                    else:
                        outro_pcm = pcm
                        total_dur += await self.player.play_tts_pcm(
                            pcm, sr, stop_existing_media=False, lead_in_ms=0.0, tail_ms=220.0
                        )

                    if self.player._media_stop.is_set():
                        completed_all = False
                        break
            finally:
                if next_task is not None and not next_task.done():
                    next_task.cancel()

            # Persist full stitched WAV to disk cache only when un-interrupted so next play is 0ms!
            if completed_all and verse_pcms and not self.player._media_stop.is_set():
                start_cue, sc_sr = generate_cue("poem_start", sample_rate=sr)
                end_cue, ec_sr = generate_cue("poem_end", sample_rate=sr)
                if sc_sr != sr:
                    start_cue = _resample_linear(start_cue, sc_sr, sr)
                    end_cue = _resample_linear(end_cue, ec_sr, sr)
                interleaved_verses: list[np.ndarray] = []
                for v_i, v_pcm in enumerate(verse_pcms):
                    interleaved_verses.append(v_pcm)
                    if v_i < len(verse_pcms) - 1:
                        interleaved_verses.append(np.zeros(int(sr * 0.22), dtype=np.float32))
                segments = [
                    start_cue,
                    np.zeros(int(sr * 0.20), dtype=np.float32),
                    *interleaved_verses,
                    np.zeros(int(sr * 0.45), dtype=np.float32),
                    end_cue,
                ]
                if outro_pcm.size > 0:
                    segments.extend([np.zeros(int(sr * 0.25), dtype=np.float32), outro_pcm])
                full_pcm = apply_cosine_fades(
                    np.concatenate(segments), sr, fade_in_ms=20.0, fade_out_ms=240.0
                )
                if full_pcm.size > sr and float(np.max(np.abs(full_pcm))) > 0.005:
                    pcm_i16 = (np.clip(full_pcm, -1.0, 1.0) * 32767.0).astype(np.int16)
                    with wave.open(str(cache_wav), "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(sr)
                        wf.writeframes(pcm_i16.tobytes())

            return total_dur
        finally:
            self.is_speaking = False
            self._echo_unlock_at = time.monotonic() + max(0.50, self.config.audio.echo_cooldown_ms / 1000.0)
            if self.state == "SPEAKING":
                await self._set_state("IDLE")

    # ------------------------------------------------------------------
    # Manual Toddler Recording Mode
    # ------------------------------------------------------------------

    async def start_recording_mode(
        self,
        *,
        track_id: int | None = None,
        target_track: dict[str, Any] | None = None,
        note: str = "",
        announce: bool = True,
    ) -> dict[str, Any]:
        await self.player.interrupt()
        if target_track is None and track_id is not None:
            target_track = await self.repo.get_track(track_id)
        self._recording_chunks.clear()
        self._recording_target_track = target_track
        self._recording_target_note = note
        self._recording_started_at = time.monotonic()
        self._recording_silence_sec = 0.0
        if announce:
            label = f"{target_track['title']}" if target_track else (note or "宝宝的声音")
            await self.speak(f"好的，开始录制{label}，请开始吧。")
            await self.player.play_cue("rec_start")
        await self._set_state("RECORDING_CLIP", target_track["title"] if target_track else note)
        return {
            "recording": True,
            "track_id": target_track["id"] if target_track else None,
            "track_title": target_track["title"] if target_track else "",
        }

    def append_recording_pcm(self, pcm_float32: np.ndarray, sample_rate: int = 16000) -> bool:
        """Append incoming mic samples during RECORDING_CLIP. Returns True if auto-stop silence reached."""
        if self.state != "RECORDING_CLIP" or pcm_float32.size == 0:
            return False
        self._recording_chunks.append(pcm_float32.copy())
        rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
        chunk_sec = pcm_float32.size / float(sample_rate)
        if rms < 0.012:
            self._recording_silence_sec += chunk_sec
        else:
            self._recording_silence_sec = 0.0
        total_sec = time.monotonic() - self._recording_started_at
        return (total_sec >= 2.0 and self._recording_silence_sec >= 4.5) or total_sec >= 90.0

    async def stop_recording_mode(self, *, announce: bool = True) -> dict[str, Any] | None:
        if self.state != "RECORDING_CLIP":
            return None
        chunks = list(self._recording_chunks)
        target = self._recording_target_track
        note = self._recording_target_note
        self._recording_chunks.clear()
        self._recording_target_track = None
        self._recording_target_note = ""
        await self._set_state("IDLE")

        clip_path: str | None = None
        duration = 0.0
        transcript = ""
        sr = self.config.audio.sample_rate
        if chunks:
            full_pcm = np.concatenate(chunks)
            saved_path, duration = save_pcm_to_wav(
                full_pcm, sr, self.config.recordings_dir, prefix="manual"
            )
            clip_path = str(saved_path)
            if self.asr.is_ready:
                transcript = await self.asr.transcribe(full_pcm, sr)
            if target is None and transcript:
                matched = await self.library.match_spontaneous_utterance(transcript)
                if matched:
                    target = matched.track

        moment = await self.repo.create_moment(
            moment_type="manual_recording",
            transcript=transcript or note or (target["title"] if target else "宝宝录音"),
            track_id=int(target["id"]) if target else None,
            audio_clip_path=clip_path,
            duration_sec=duration,
            note=note,
        )
        await self._emit("moment_captured", moment)
        if announce:
            await self.player.play_cue("rec_stop")
            await self.speak("录好啦，已经保存下来了。")
        return moment

    # ------------------------------------------------------------------
    # Animal Sound Effects & Simple Guess-the-Animal Sequence (2-3 sounds, 5s gap)
    # ------------------------------------------------------------------

    def get_animal_game_state(self) -> dict[str, Any]:
        return self.animal_game.to_public_dict()

    async def _emit_animal_game(self) -> None:
        await self._emit("animal_game_state", self.animal_game.to_public_dict())

    async def _cancel_animal_game_task(self) -> None:
        task = self._animal_game_task
        self._animal_game_task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self.animal_game.active:
            self.animal_game.active = False
            self.animal_game.phase = "idle"
            self.animal_game.status_text = ""
            await self._emit_animal_game()

    async def play_animal_sfx(self, animal: dict[str, Any], *, announce: bool = True) -> dict[str, Any]:
        """Play a smooth 6-8s local animal sound clip once (never loops, never abrupt)."""
        await self._cancel_animal_game_task()
        await self._set_state("THINKING", f"收到：{animal['name']}")
        await self.player.interrupt()
        if not animal.get("available") or not animal.get("audio_path"):
            await self.speak(f"本地还没有下载{animal['name']}的原声文件哦。")
            return {"ok": False, "animal": animal["id"], "reason": "file_missing"}

        await self.player.play_cue("poem_start")
        if announce:
            await self.speak(f"听听{animal['name']}的声音。")
        await self._set_state("PLAYING_MEDIA", f"{animal['emoji']} {animal['name']}")
        played_sec = await self.player.play_sfx_file(Path(animal["audio_path"]), stop_existing=False)
        await self._set_state("IDLE")
        return {"ok": True, "animal": animal["id"], "name": animal["name"], "played_sec": round(played_sec, 2)}

    async def start_animal_game(
        self,
        *,
        count: int | None = None,
        gap_sec: float = 5.0,
    ) -> dict[str, Any]:
        """Randomly play 2-3 animal sounds with a 5-second pause between them, then stop cleanly."""
        await self._cancel_animal_game_task()
        await self._set_state("THINKING", "已收到猜动物请求")
        await self.player.interrupt()

        available = self.sfx.list_animals(only_available=True)
        if not available:
            await self.speak("本地还没有准备好动物原声文件，请先下载动物音效包哦。")
            return {"ok": False, "reason": "no_animal_sfx"}

        n_pick = max(1, min(len(available), count if count in (2, 3) else random.choice([2, 3])))
        recent = set(self.animal_game.recent_ids[-4:])
        fresh_pool = [a for a in available if a["id"] not in recent]
        if len(fresh_pool) >= n_pick:
            picked = random.sample(fresh_pool, n_pick)
        else:
            picked = random.sample(available, n_pick)

        self.animal_game.active = True
        self.animal_game.phase = "intro"
        self.animal_game.selected_animals = picked
        self.animal_game.current_index = 0
        self.animal_game.recent_ids = (self.animal_game.recent_ids + [a["id"] for a in picked])[-6:]
        self.animal_game.status_text = f"准备播放 {n_pick} 种动物声音，中间间隔 {int(round(gap_sec))} 秒..."
        await self._emit_animal_game()

        self._animal_game_task = asyncio.create_task(self._run_animal_sequence(picked, gap_sec=gap_sec))
        return {"ok": True, "game": self.animal_game.to_public_dict()}

    async def _run_animal_sequence(self, picked: list[dict[str, Any]], *, gap_sec: float = 5.0) -> None:
        ordinals = ["第一个", "第二个", "第三个"]
        total = len(picked)
        try:
            await self.player.play_cue("poem_start")
            await self.speak(f"来听声音猜动物吧，一共播放{total}种动物的声音，仔细听第一个。")

            for idx, animal in enumerate(picked):
                self.animal_game.current_index = idx
                self.animal_game.phase = "playing"
                self.animal_game.status_text = f"正在播放第 {idx + 1} / {total} 种动物声音..."
                await self._emit_animal_game()
                await self._set_state("PLAYING_MEDIA", f"猜动物 {idx + 1}/{total}")

                await self.player.play_sfx_file(Path(animal["audio_path"]), stop_existing=False)

                if idx < total - 1:
                    self.animal_game.phase = "waiting"
                    self.animal_game.status_text = f"第 {idx + 1} 种播完啦，留出 {int(round(gap_sec))} 秒猜一猜..."
                    await self._emit_animal_game()
                    await self._set_state("IDLE")
                    await asyncio.sleep(gap_sec)
                    await self.player.play_cue("poem_start")
                    label = ordinals[idx + 1] if idx + 1 < len(ordinals) else f"第{idx + 2}个"
                    await self.speak(f"接下来听{label}动物的声音。")

            # Brief calm pause after the last animal, then gently announce the answers and stop!
            await asyncio.sleep(min(3.0, gap_sec))
            await self.player.play_cue("poem_end")
            names_str = "、".join(a["name"] for a in picked)
            self.animal_game.active = False
            self.animal_game.phase = "done"
            self.animal_game.status_text = f"播放完成！刚才依次是：{names_str}"
            await self._emit_animal_game()
            await self.speak(f"猜动物声音结束啦，刚才依次是{names_str}，都猜出来了吗？")
            await self._set_state("IDLE")
        except asyncio.CancelledError:
            await self.player.interrupt()
            raise
        finally:
            if self.animal_game.active:
                self.animal_game.active = False
                if self.animal_game.phase != "done":
                    self.animal_game.phase = "idle"
                await self._emit_animal_game()

    async def stop_animal_game(self) -> dict[str, Any]:
        await self._cancel_animal_game_task()
        await self.player.interrupt()
        await self._set_state("IDLE")
        return {"ok": True, "game": self.animal_game.to_public_dict()}

    # ------------------------------------------------------------------
    # Unified Utterance / Command Handling
    # ------------------------------------------------------------------

    async def handle_audio_utterance(
        self,
        pcm_float32: np.ndarray,
        *,
        sample_rate: int = 16000,
        source: str = "ptt",
    ) -> dict[str, Any]:
        """Interrupt previous audio, transcribe utterance, and route via Fast-Path -> LLM."""
        if pcm_float32.size < int(sample_rate * 0.15):
            await self._set_state("IDLE")
            return {"status": "ignored_too_short"}
        rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
        peak = float(np.max(np.abs(pcm_float32)))
        if rms < 0.0025 and peak < 0.015:
            logger.info(
                "[ASR][%s] ignored silent audio rms=%.4f peak=%.4f", source, rms, peak
            )
            await self._set_state("IDLE")
            return {"status": "ignored_silence"}

        # Stop any active game sequence or speech/media immediately BEFORE waiting for _busy_lock
        await self._set_state("THINKING", "已收到，正在听...")
        await self._cancel_animal_game_task()
        await self.player.interrupt()

        async with self._busy_lock:
            t0 = time.monotonic()
            transcript = await self.asr.transcribe(pcm_float32, sample_rate)
            logger.info("[ASR][%s] transcript=%r (%.0fms)", source, transcript, (time.monotonic() - t0) * 1000)
            cleaned_tr = clean_text(transcript)
            if not cleaned_tr or cleaned_tr in _FILLER_NOISE_SET:
                logger.info("[ASR][%s] ignored empty/filler transcript=%r", source, transcript)
                await self._set_state("IDLE")
                return {"status": "ignored_filler"}
            if len(cleaned_tr) == 1:
                _, voiced_frames = estimate_median_f0_hz(pcm_float32, sample_rate)
                if voiced_frames < 3:
                    logger.info(
                        "[ASR][%s] ignored unvoiced single-char transcript=%r voiced_frames=%d",
                        source,
                        transcript,
                        voiced_frames,
                    )
                    await self._set_state("IDLE")
                    return {"status": "ignored_filler"}
            await self._emit("asr_transcript", {"text": transcript, "source": source})
            return await self._dispatch_transcript(
                transcript, raw_pcm=pcm_float32, sample_rate=sample_rate, source=source, started_at=t0
            )

    async def handle_text_command(self, text: str) -> dict[str, Any]:
        """Interrupt previous audio and handle a text command directly."""
        clean = text.strip()
        if not clean:
            return {"status": "empty"}
        await self._set_state("THINKING", "已收到，正在听...")
        await self._cancel_animal_game_task()
        await self.player.interrupt()
        async with self._busy_lock:
            t0 = time.monotonic()
            logger.info("[TEXT] transcript=%r", clean)
            await self._emit("asr_transcript", {"text": clean, "source": "text"})
            return await self._dispatch_transcript(
                clean, raw_pcm=None, sample_rate=self.config.audio.sample_rate, source="text", started_at=t0
            )

    async def _dispatch_transcript(
        self,
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        source: str,
        started_at: float,
    ) -> dict[str, Any]:
        tracks = await self.repo.list_tracks(include_blacklisted=False)
        speaker: SpeakerProfile = classify_speaker(raw_pcm, sample_rate, transcript)
        logger.info(
            "[SPEAKER] kind=%s f0=%sHz frames=%d reason=%s",
            speaker.kind,
            speaker.median_f0_hz,
            speaker.voiced_frames,
            speaker.reason,
        )

        fast = route_fast_path(
            transcript,
            tracks,
            role_name=self.config.companion.role_name,
            is_recording=(self.state == "RECORDING_CLIP"),
            animal_game_active=self.animal_game.active,
            match_animal_fn=self.sfx.match_animal,
            speaker_kind=speaker.kind,
        )
        if fast is not None:
            res = await self._execute_fast_action(fast, transcript, raw_pcm=raw_pcm, sample_rate=sample_rate)
            res.setdefault("conversation_continue", self._should_continue_conversation(res))
            latency_ms = int((time.monotonic() - started_at) * 1000)
            logger.info("[ROUTE=fast] action=%s speaker=%s latency=%dms", fast.kind, speaker.kind, latency_ms)
            await self.repo.log_dialogue(
                source=f"{source}:{speaker.kind}",
                speaker_kind=speaker.kind,
                transcript=transcript,
                route=f"fast:{fast.kind}",
                reply_text=str(res.get("reply") or res.get("title") or res.get("action") or ""),
                latency_ms=latency_ms,
                meta={"action": fast.kind},
            )
            return res

        # Pass acoustic speaker identity to Qwen4-35B-A3b for accurate adult/toddler tone & ASR typo correction
        if speaker.is_adult:
            f0_note = f"，声学基频约{speaker.median_f0_hz:.0f}Hz" if speaker.median_f0_hz else ""
            speaker_hint = f"声学说话人识别：成年人（{speaker.reason}{f0_note}），请以正常成年人口语自然回应"
        elif speaker.is_toddler:
            speaker_hint = f"声学说话人识别：约2岁幼儿（基频约{speaker.median_f0_hz:.0f}Hz），请用温柔简短童语回应"
        else:
            speaker_hint = "声学说话人识别：未知（默认按正常自然口语回应，除非明显是2岁幼儿叠词）"

        history: list[dict[str, Any]] = []
        if self.config.llm.history_turns > 0:
            history = await self.repo.list_dialogue_history(
                speaker_kind=speaker.kind,
                limit_turns=self.config.llm.history_turns,
                max_age_hours=self.config.llm.history_max_age_hours,
            )

        async def _tool_executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
            return await self._execute_llm_tool(
                name,
                args,
                transcript=transcript,
                raw_pcm=raw_pcm,
                sample_rate=sample_rate,
                speaker=speaker,
            )

        llm_resp = await self.llm.chat_with_tools(
            transcript,
            speaker_hint=speaker_hint,
            speaker_kind=speaker.kind,
            history=history,
            tool_executor=_tool_executor,
        )
        latency_ms = int((time.monotonic() - started_at) * 1000)
        tool_calls_log = [
            {
                "name": c.name,
                "arguments": c.arguments,
                "result": c.result,
                "round": c.round_index,
                "elapsed_ms": c.elapsed_ms,
            }
            for c in llm_resp.tool_calls
        ]
        logger.info(
            "[ROUTE=llm] speaker=%s model=%s fallback=%s rounds=%s history=%d tools=%s reply=%r latency=%dms",
            speaker.kind,
            llm_resp.model_id,
            llm_resp.used_fallback,
            llm_resp.tool_rounds,
            llm_resp.history_turns,
            [c.name for c in llm_resp.tool_calls],
            llm_resp.reply_text,
            latency_ms,
        )

        if llm_resp.reply_text:
            await self.speak(llm_resp.reply_text)
        elif not llm_resp.tool_calls:
            await self._set_state("IDLE")

        await self.repo.log_dialogue(
            source=f"{source}:{speaker.kind}",
            speaker_kind=speaker.kind,
            transcript=transcript,
            route="llm",
            reply_text=llm_resp.reply_text,
            tool_calls=tool_calls_log,
            latency_ms=latency_ms,
            model_id=llm_resp.model_id,
            used_fallback=llm_resp.used_fallback,
            error=llm_resp.error,
            meta={
                "history_turns": llm_resp.history_turns,
                "tool_rounds": llm_resp.tool_rounds,
                "source": source,
            },
        )
        tool_results = [
            {"tool": c.name, "arguments": c.arguments, "result": c.result}
            for c in llm_resp.tool_calls
        ]
        llm_result = {
            "route": "llm",
            "speaker": speaker.kind,
            "transcript": transcript,
            "reply": llm_resp.reply_text,
            "used_fallback": llm_resp.used_fallback,
            "tools": tool_results,
        }
        llm_result["conversation_continue"] = self._should_continue_conversation(llm_result)
        return llm_result

    def _should_continue_conversation(self, result: dict[str, Any]) -> bool:
        """Return True when a completed turn should re-enter continuous listening."""
        if result.get("dismissed"):
            return False
        action = str(result.get("action") or "")
        if action in {
            "start_animal_game",
            "animal_game_stop",
            "play_animal_sfx",
            "stop_recording",
            "start_recording",
            "play_weekly",
            "play_track",
            "search_online",
            "toddler_utterance",
            "conversation_dismiss",
        }:
            return False
        if self.state in ("PLAYING_MEDIA", "RECORDING_CLIP"):
            return False
        if self.player.snapshot.status == "playing":
            return False
        tools = result.get("tools") or []
        for tool in tools:
            name = str(tool.get("tool") or "")
            if name in {
                "play_weekly_playlist",
                "play_track",
                "start_recording_mode",
                "start_animal_game",
                "play_animal_sfx",
            }:
                return False
        if result.get("route") == "llm":
            return bool(result.get("reply"))
        return True

    async def _execute_fast_action(
        self,
        action: FastAction,
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        kind = action.kind
        params = action.params

        if kind == "conversation_dismiss":
            if self.config.companion.continuous_conversation_enabled:
                self.config.companion.continuous_conversation_enabled = False
                if self.repo is not None:
                    try:
                        await self.repo.set_settings({"continuous_conversation_enabled": False})
                    except Exception:
                        logger.exception("Failed to persist continuous conversation off")
                await self._emit(
                    "settings_updated",
                    {"settings": {"continuous_conversation_enabled": False}},
                )
            reply = random.choice([None, "是！", "喵呜～"])
            if reply:
                await self.speak(reply)
            else:
                await self._set_state("IDLE", "白猫已退下，等待唤醒")
            return {
                "route": "fast",
                "action": kind,
                "reply": reply or "",
                "dismissed": True,
                "conversation_continue": False,
                "continuous_conversation_enabled": False,
            }

        if kind == "start_animal_game":
            res = await self.start_animal_game()
            return {"route": "fast", "action": kind, **res}

        if kind == "animal_game_stop":
            res = await self.stop_animal_game()
            return {"route": "fast", "action": kind, **res}

        if kind == "play_animal_sfx":
            animal = params["animal"]
            res = await self.play_animal_sfx(animal, announce=True)
            return {"route": "fast", "action": kind, **res}

        if kind == "stop_recording":
            moment = await self.stop_recording_mode(announce=True)
            return {"route": "fast", "action": kind, "moment": moment}

        if kind == "start_recording":
            res = await self.start_recording_mode(
                target_track=params.get("matched_track"),
                note=params.get("target_query", ""),
                announce=True,
            )
            return {"route": "fast", "action": kind, **res}

        if kind == "datetime":
            reply = str(params.get("reply") or "")
            if reply:
                await self.speak(reply)
            return {"route": "fast", "action": kind, "reply": reply}

        if kind == "playback_control":
            act = params["action"]
            await self._apply_playback_control(act)
            await self._set_state("PLAYING_MEDIA" if self.player.snapshot.status == "playing" else "IDLE")
            return {"route": "fast", "action": f"playback:{act}"}

        if kind == "play_weekly":
            weekly = await self.repo.get_weekly_playlist()
            if not weekly:
                await self.speak("本周主听清单还是空的，请先在磨耳朵页面添加几首古诗或儿歌吧。")
                return {"route": "fast", "action": kind, "count": 0}
            await self.speak(f"好的，开始播放本周磨耳朵清单，第一首是{weekly[0]['title']}。")
            await self.player.play_queue(weekly, start_index=0)
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": kind, "count": len(weekly)}

        if kind == "play_track":
            track = params["track"]
            prefer = params.get("prefer_mode", "auto")
            await self.player.play_single(track, prefer_mode=prefer)
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": kind, "track_id": track["id"], "title": track["title"]}

        if kind == "search_online":
            query = params["query"]
            category = params.get("category", "song")
            return await self._search_and_play_online(query, category=category)

        if kind == "toddler_utterance":
            track = params["track"]
            moment = await self._capture_auto_utterance(track, transcript, raw_pcm=raw_pcm, sample_rate=sample_rate)
            child = self.config.companion.child_name
            praise = f"哇，{child}会念{track['title']}啦，真棒！"
            await self.speak(praise)
            await self.player.play_single(track, prefer_mode="auto")
            await self._set_state("PLAYING_MEDIA")
            return {
                "route": "fast",
                "action": kind,
                "track_id": track["id"],
                "title": track["title"],
                "reply": praise,
                "moment": moment,
            }

        await self._set_state("IDLE")
        return {"route": "fast", "action": kind}

    async def _capture_auto_utterance(
        self,
        track: dict[str, Any],
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        clip_path: str | None = None
        duration = 0.0
        if raw_pcm is not None and raw_pcm.size > 0 and self.config.companion.auto_save_utterance_clips:
            saved_path, duration = save_pcm_to_wav(
                raw_pcm, sample_rate, self.config.recordings_dir, prefix=f"utter_{track['id']}"
            )
            clip_path = str(saved_path)

        moment = await self.repo.create_moment(
            moment_type="auto_utterance",
            transcript=transcript,
            track_id=int(track["id"]),
            audio_clip_path=clip_path,
            duration_sec=duration,
            note=f"自动识别宝宝开口：{track['title']}",
        )
        await self._emit("moment_captured", moment)
        return moment

    async def _search_and_play_online(self, query: str, *, category: str = "song") -> dict[str, Any]:
        if not self.config.media.enable_bilibili_search:
            await self.speak(f"本地曲库还没有{query}，可以先上传进来哦。")
            return {"route": "fast", "action": "search_disabled", "query": query}

        await self.speak(f"马上帮你找{query}，请稍等两秒钟。")
        try:
            track = await self.fetcher.search_and_cache(query, category=category)
            if track is None:
                await self.speak(f"没有找到适合播放的{query}，我们换一首试试吧。")
                return {"route": "fast", "action": "search_not_found", "query": query}
            await self.player.play_single(track, prefer_mode="audio")
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": "search_cached_and_played", "track": track}
        except Exception as exc:
            logger.warning("Online fetch failed for '%s': %s", query, exc)
            await self.speak(f"网络有点卡顿，待会儿再帮你找{query}吧。")
            return {"route": "fast", "action": "search_error", "error": str(exc)}

    async def _apply_playback_control(self, action: str) -> None:
        if action == "pause":
            await self.player.pause()
        elif action == "resume":
            await self.player.resume()
        elif action == "stop":
            await self.player.interrupt()
        elif action == "next":
            await self.player.next_track()
        elif action == "prev":
            await self.player.prev_track()
        elif action == "replay":
            await self.player.replay_current()
        elif action == "repeat_one":
            self.player.set_repeat_mode("repeat_one")
            await self.speak("已开启单曲循环。")
        elif action == "list_loop":
            self.player.set_repeat_mode("list_loop")
            await self.speak("已开启列表循环。")
        elif action == "repeat_off":
            self.player.set_repeat_mode("off")
            await self.speak("已关闭循环播放。")
        elif action == "volume_up":
            self.player.adjust_volume(+0.10)
        elif action == "volume_down":
            self.player.adjust_volume(-0.10)

    async def _execute_llm_tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        transcript: str,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        speaker: SpeakerProfile | None = None,
    ) -> dict[str, Any]:
        if name == "playback_control":
            act = str(args.get("action") or "pause")
            await self._apply_playback_control(act)
            return {"ok": True, "action": act}

        if name == "play_weekly_playlist":
            weekly = await self.repo.get_weekly_playlist()
            if weekly:
                await self.player.play_queue(weekly, start_index=0)
                return {"ok": True, "count": len(weekly)}
            return {"ok": False, "reason": "empty_weekly"}

        if name == "play_track":
            query = str(args.get("query") or "").strip()
            prefer = str(args.get("prefer_mode") or "auto")
            category = str(args.get("category") or "song")
            force_online = bool(args.get("force_online", False))
            if not force_online and query:
                matched = await self.library.find_best_match(query, min_score=0.82)
                if matched:
                    await self.player.play_single(matched.track, prefer_mode=prefer)
                    return {"ok": True, "source": "local", "title": matched.track["title"]}
            return await self._search_and_play_online(query, category=category)

        if name == "record_toddler_utterance":
            if speaker and speaker.is_adult:
                return {"ok": False, "reason": "ignored_adult_speaker"}
            title = str(args.get("title") or "").strip()
            matched = await self.library.find_best_match(title, min_score=0.72) if title else None
            if matched:
                moment = await self._capture_auto_utterance(
                    matched.track,
                    str(args.get("transcript") or transcript),
                    raw_pcm=raw_pcm,
                    sample_rate=sample_rate,
                )
                return {"ok": True, "moment_id": moment["id"], "title": matched.track["title"]}
            return {"ok": False, "reason": "track_not_found"}

        if name == "start_recording_mode":
            title = str(args.get("target_title") or "").strip()
            matched = await self.library.find_best_match(title, min_score=0.60) if title else None
            return await self.start_recording_mode(
                target_track=matched.track if matched else None,
                note=title,
                announce=False,
            )

        if name == "play_animal_sfx":
            animal_q = str(args.get("animal") or "").strip()
            matched_animal = self.sfx.match_animal(animal_q)
            if matched_animal:
                return await self.play_animal_sfx(matched_animal, announce=False)
            return {"ok": False, "reason": "animal_not_found"}

        if name == "start_animal_game":
            return await self.start_animal_game()

        if name == "get_weather":
            city = str(args.get("city") or "").strip()
            days = args.get("days", 1)
            return await fetch_weather(
                city,
                default_city=self.config.llm.default_city,
                days=days,
                timeout=self.config.llm.search_timeout_sec,
            )

        if name == "web_search":
            if not self.config.llm.web_search_enabled:
                return {"ok": False, "error": "web_search_disabled"}
            return await web_search(
                str(args.get("query") or ""),
                max_results=args.get("max_results", 4),
                provider=self.config.llm.search_provider,
                tavily_api_key=self.config.llm.tavily_api_key,
                timeout=self.config.llm.search_timeout_sec,
            )

        if name == "get_local_status":
            snap = self.player.snapshot
            track = snap.current_track or {}
            weekly = await self.repo.get_weekly_playlist()
            stats = await self.repo.get_stats_summary(days=1)
            return {
                "ok": True,
                "now": format_now_for_prompt(),
                "playback": {
                    "status": snap.status,
                    "mode": snap.mode,
                    "current_title": str(track.get("title") or ""),
                    "current_category": str(track.get("category") or ""),
                    "queue_length": len(snap.queue),
                    "repeat_mode": snap.repeat_mode,
                    "volume": round(self.player.volume, 2),
                },
                "weekly_playlist": {
                    "count": len(weekly),
                    "titles": [str(t.get("title") or "") for t in weekly[:30]],
                },
                "today": {
                    "effective_plays": int(stats.get("recent_effective_plays") or 0),
                    "listened_minutes": float(stats.get("recent_listened_minutes") or 0.0),
                    "toddler_moments": int(stats.get("recent_moments") or 0),
                },
            }

        return {"ok": False, "reason": f"unknown_tool:{name}"}
